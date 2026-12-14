"""One hostile file must cost a bounded amount of time and must not stop the files after it."""

import io
import time
from collections.abc import Iterator

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.formats import ChunkingOptions
from rankwise.ingest.isolation import IsolatedChunker

OPTIONS = ChunkingOptions(max_chars=1800, overlap=200, max_pdf_pages=500)
TIMEOUT_SECONDS = 2


@pytest.fixture
def chunker() -> Iterator[IsolatedChunker]:
    with IsolatedChunker(OPTIONS, TIMEOUT_SECONDS) as chunker:
        # The first file also waits for the process to start.
        assert len(chunker.chunk("warm.py", b"def f(): ...")) == 1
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

    with pytest.raises(UnusableFileError, match="too long"):
        chunker.chunk("a.pdf", data)

    assert time.monotonic() - started < TIMEOUT_SECONDS + 5
    assert len(chunker.chunk("next.py", b"def f(): ...")) == 1


def test_a_dead_process_is_replaced(chunker: IsolatedChunker) -> None:
    process = chunker._process
    assert process is not None
    process.kill()
    process.join()

    with pytest.raises(UnusableFileError, match="could not be processed"):
        chunker.chunk("a.py", b"def f(): ...")

    assert len(chunker.chunk("next.py", b"def f(): ...")) == 1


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
        chunks = chunker.chunk(path, data)
    except UnusableFileError:
        chunks = []

    assert time.monotonic() - started < TIMEOUT_SECONDS + 5
    # Little input must not turn into gigabytes of output either.
    assert sum(len(chunk.text) for chunk in chunks) <= 5 * len(data)
    assert len(chunker.chunk("next.py", b"def f(): ...")) == 1
