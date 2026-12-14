"""One hostile file must cost a bounded amount of time and must not stop the files after it."""

import importlib
import io
import os
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rankwise.ingest.errors import InterruptedFileError, UnusableFileError
from rankwise.ingest.formats import ChunkingOptions
from rankwise.ingest.isolation import IsolatedChunker

OPTIONS = ChunkingOptions(max_chars=1800, overlap=200, max_pdf_pages=500)
TIMEOUT_SECONDS = 2


@pytest.fixture
def chunker() -> Iterator[IsolatedChunker]:
    with IsolatedChunker(OPTIONS, TIMEOUT_SECONDS) as chunker:
        # The first file also waits for the process to start.
        assert len(chunker.chunk("warm.py", b"def f(): ...").chunks) == 1
        yield chunker


def _slow_pdf() -> bytes:
    """A small file whose pages share one long content, which is read again for every page."""
    writer = PdfWriter()
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 9 Tf (a) Tj ET " * 100_000)
    content = writer._add_object(stream.flate_encode())
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    fonts = DictionaryObject({NameObject("/F1"): font})
    for _ in range(100):
        page = writer.add_blank_page(100, 100)
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
        page[NameObject("/Contents")] = content
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def test_errors_cross_the_process_boundary(chunker: IsolatedChunker) -> None:
    with pytest.raises(UnusableFileError, match="syntax errors"):
        chunker.chunk("a.py", b"def (:")


def test_a_file_that_takes_too_long_is_stopped(chunker: IsolatedChunker) -> None:
    data = _slow_pdf()
    started = time.monotonic()

    with pytest.raises(InterruptedFileError, match="too long"):
        chunker.chunk("a.pdf", data)

    assert time.monotonic() - started < TIMEOUT_SECONDS + 5
    assert len(chunker.chunk("next.py", b"def f(): ...").chunks) == 1


def test_a_dead_process_is_replaced(chunker: IsolatedChunker) -> None:
    assert chunker._child is not None
    chunker._child.kill()
    chunker._child._process.wait()

    with pytest.raises(InterruptedFileError, match="could not be processed"):
        chunker.chunk("a.py", b"def f(): ...")

    assert len(chunker.chunk("next.py", b"def f(): ...").chunks) == 1


def test_closing_from_another_thread_interrupts_a_file(chunker: IsolatedChunker) -> None:
    timer = threading.Timer(0.5, chunker.close)
    timer.start()

    with pytest.raises(InterruptedFileError):
        chunker.chunk("a.pdf", _slow_pdf())

    timer.join()


def test_oversized_symbols_are_counted(chunker: IsolatedChunker) -> None:
    source = b"def f():\n" + b"    call()\n" * 10_000 + b"def g(): ...\n"

    result = chunker.chunk("a.py", source)

    assert [chunk.symbol for chunk in result.chunks] == ["g"]
    assert result.oversized == 1


@pytest.mark.parametrize(
    ("path", "data"),
    [
        pytest.param("a.py", b"(" * 500_000, id="unclosed parentheses"),
        pytest.param("a.py", b"x = " + b"[" * 250_000 + b"]" * 250_000, id="nested lists"),
        pytest.param("a.py", b"x = a" + b".b" * 250_000, id="long attribute chain"),
        pytest.param("a.java", b"class A { " * 50_000 + b"}" * 50_000, id="nested classes"),
        pytest.param("a.ts", b"namespace a { " * 35_000 + b"}" * 35_000, id="nested namespaces"),
        pytest.param(
            "a.ts", b"".join(b"function f%d(){}" % i for i in range(25_000)), id="one huge line"
        ),
        pytest.param("a.go", b"package a\n" + b"// c\n" * 100_000 + b"func f() {}", id="comments"),
        pytest.param("a.txt", b"x" * 500_000, id="one long word"),
    ],
)
def test_hostile_files_end_within_the_limit(
    chunker: IsolatedChunker, path: str, data: bytes
) -> None:
    started = time.monotonic()
    try:
        chunks = chunker.chunk(path, data).chunks
    except (UnusableFileError, InterruptedFileError):
        chunks = []

    assert time.monotonic() - started < TIMEOUT_SECONDS + 5
    # Little input must not turn into gigabytes of output either.
    assert sum(len(chunk.text) for chunk in chunks) <= 5 * len(data)
    assert len(chunker.chunk("next.py", b"def f(): ...").chunks) == 1


def test_the_process_cannot_see_the_credentials_of_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RANKWISE_DATABASE_URL", "postgresql://secret")
    code = """
        import os
        names = " ".join(sorted(os.environ))
        send(type="chunk", key="a#x", lang=None, symbol=None, kind="section",
             start_line=1, end_line=1, text=names, context_header="")
        send(type="done")
    """

    with _taken_over(code) as chunker:
        (chunk,) = chunker.chunk("a", b"").chunks

    assert "LC_ALL" in chunk.text
    assert "RANKWISE" not in chunk.text


@pytest.mark.skipif(sys.platform != "linux", reason="resource limits are set on Linux only")
def test_the_process_is_limited_by_the_system(chunker: IsolatedChunker) -> None:
    resource: Any = importlib.import_module("resource")
    assert chunker._child is not None
    pid = chunker._child._process.pid

    assert b"RANKWISE" not in Path(f"/proc/{pid}/environ").read_bytes()
    assert resource.prlimit(pid, resource.RLIMIT_AS)[1] <= 1024**3
    assert resource.prlimit(pid, resource.RLIMIT_NPROC) == (0, 0)
    assert resource.prlimit(pid, resource.RLIMIT_FSIZE) == (0, 0)


def _taken_over(code: str) -> IsolatedChunker:
    """A chunker whose process runs other code, as after a successful attack on a parser."""
    program = """
import json, struct, sys, time
out = sys.stdout.buffer
def frame(data):
    out.write(struct.pack(">I", len(data)) + data); out.flush()
def send(**message):
    frame(json.dumps(message).encode())
def chunk(**changes):
    send(**({"type": "chunk", "key": "a#x", "lang": None, "symbol": None, "kind": "section",
             "start_line": 1, "end_line": 1, "text": "t", "context_header": "h"} | changes))
send(type="ready")
for _ in range(2):
    sys.stdin.buffer.read(struct.unpack(">I", sys.stdin.buffer.read(4))[0])
"""
    options = ChunkingOptions(max_chunks=3, max_output_bytes=10_000)
    command = [sys.executable, "-I", "-c", program + textwrap.dedent(code)]
    return IsolatedChunker(options, TIMEOUT_SECONDS, command)


def test_the_control_for_a_process_that_was_taken_over() -> None:
    with _taken_over('chunk(); chunk(); send(type="done")') as chunker:
        result = chunker.chunk("a", b"x")

    assert [(chunk.key, chunk.path, chunk.text) for chunk in result.chunks] == [
        ("a#x", "a", "t")
    ] * 2


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("import pickle; frame(pickle.dumps(print))", id="pickle"),
        pytest.param("frame(b'[]')", id="no object"),
        pytest.param(
            "out.write(b'\\xff\\xff\\xff\\xff'); out.flush(); time.sleep(60)", id="huge frame"
        ),
        pytest.param("chunk(key='other#x')", id="key of another file"),
        pytest.param("chunk(kind='table')", id="unknown kind"),
        pytest.param("chunk(start_line=0)", id="no such line"),
        pytest.param("chunk(start_line=3, end_line=2)", id="lines in the wrong order"),
        pytest.param("chunk(start_line='1')", id="line is text"),
        pytest.param("chunk(text='a\\0b')", id="null character"),
        pytest.param("chunk(text='\\ud800')", id="surrogate"),
        pytest.param("chunk(extra=1)", id="unknown field"),
        pytest.param("send(type='ready')", id="second greeting"),
        pytest.param("send(type='rejected', message='a\\nforged log line')", id="line break"),
        pytest.param("[chunk() for _ in range(100)]", id="too many chunks"),
        pytest.param("chunk(text='x' * 9000); chunk(text='x' * 9000)", id="too many bytes"),
    ],
)
def test_a_process_that_breaks_the_protocol_is_stopped(code: str) -> None:
    started = time.monotonic()

    with (
        _taken_over(code) as chunker,
        pytest.raises(UnusableFileError, match="could not be processed"),
    ):
        chunker.chunk("a", b"x")

    assert chunker._child is None
    assert time.monotonic() - started < TIMEOUT_SECONDS + 5


@pytest.mark.parametrize(
    "code",
    [
        pytest.param("time.sleep(60)", id="no reply"),
        pytest.param("chunk(); time.sleep(60)", id="after a chunk"),
        pytest.param("out.write(b'\\0\\0\\1\\0abc'); out.flush(); time.sleep(60)", id="in a frame"),
        pytest.param(
            "out.write(b'\\0\\0\\x20\\0'); [(out.write(b'x'), out.flush(), time.sleep(0.1)) "
            "for _ in range(600)]",
            id="one byte at a time",
        ),
    ],
)
def test_the_deadline_covers_the_whole_reply(code: str) -> None:
    with _taken_over(code) as chunker:
        started = time.monotonic()
        with pytest.raises(InterruptedFileError, match="too long"):
            chunker.chunk("a", b"x")

    assert time.monotonic() - started < TIMEOUT_SECONDS + 3


def test_the_deadline_covers_sending_the_file() -> None:
    """The process does not read, so a file larger than the pipe blocks the sender."""
    command = [
        sys.executable,
        "-I",
        "-c",
        'import sys, time; m = b\'{"type": "ready"}\'; '
        "sys.stdout.buffer.write(len(m).to_bytes(4) + m); sys.stdout.flush(); time.sleep(60)",
    ]
    with IsolatedChunker(OPTIONS, TIMEOUT_SECONDS, command) as chunker:
        started = time.monotonic()
        with pytest.raises(InterruptedFileError, match="too long"):
            chunker.chunk("a", os.urandom(5_000_000))

    assert time.monotonic() - started < TIMEOUT_SECONDS + 3


def test_a_process_that_does_not_start() -> None:
    with (
        IsolatedChunker(OPTIONS, TIMEOUT_SECONDS, [sys.executable, "-c", "pass"]) as chunker,
        pytest.raises(InterruptedFileError),
    ):
        chunker.chunk("a", b"x")


@pytest.mark.skipif(sys.platform != "linux", reason="resource limits are set on Linux only")
def test_a_file_that_needs_too_much_memory_gets_a_verdict() -> None:
    """Only a verdict saves the file from being tried again."""
    with (
        IsolatedChunker(OPTIONS, 60) as chunker,
        pytest.raises(UnusableFileError, match="too complex"),
    ):
        chunker.chunk("a.md", b"# h\n" * 4_900_000)

    assert chunker._child is None
