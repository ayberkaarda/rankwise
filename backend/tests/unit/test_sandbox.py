"""The parser process must be able to parse, and to do nothing else."""

import io
import platform
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.errors import DependencyError

from rankwise.ingest import sandbox
from rankwise.ingest.demo import read_corpus
from rankwise.ingest.errors import InterruptedFileError, UnusableFileError
from rankwise.ingest.formats import ChunkingOptions, chunk_file
from rankwise.ingest.isolation import IsolatedChunker
from tests.support.pdf import make_pdf

DEMO_CORPUS = Path(__file__).parents[3] / "demo" / "corpus"

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="the sandbox exists on Linux only")


def _run_restricted(code: str) -> subprocess.CompletedProcess[str]:
    program = f"""
import ctypes, os, signal, socket, subprocess, sys, threading
from pathlib import Path
from rankwise.ingest.sandbox import restrict_process
opened = open("/etc/hostname")
libc = ctypes.CDLL(None, use_errno=True)
restrict_process()
{code}
"""
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", program], capture_output=True, text=True, timeout=60, check=False
    )


@linux_only
@pytest.mark.parametrize(
    "code",
    [
        "socket.socket()",
        "socket.socket(socket.AF_UNIX)",
        "socket.socketpair()",
        "open('/etc/passwd')",
        "open('/tmp/new', 'w')",
        "os.listdir('/')",
        "os.stat('/etc/passwd')",
        "os.unlink('/tmp/any')",
        "os.kill(os.getppid(), 0)",
        "os.fork()",
        "os.execv('/bin/true', ['true'])",
        "os.pipe()",
        "os.memfd_create('x')",
        "os.pidfd_open(os.getppid())",
        "os.setpriority(os.PRIO_PROCESS, os.getppid(), 19)",
    ],
)
def test_forbidden_calls_fail(code: str) -> None:
    result = _run_restricted(code)

    assert result.returncode == 1
    assert "PermissionError: [Errno 1]" in result.stderr


@linux_only
@pytest.mark.parametrize(
    ("name", "x86_64", "aarch64"),
    [
        ("ptrace", 101, 117),
        ("process_vm_readv", 310, 270),
        ("io_uring_setup", 425, 425),
        ("bpf", 321, 280),
        ("openat2", 437, 437),
        ("prctl", 157, 167),
        ("seccomp", 317, 277),
        ("clone3", 435, 435),
        ("perf_event_open", 298, 241),
        ("connect", 42, 203),
        # The same table of calls for 32-bit pointers, which a list of forbidden calls would miss.
        ("x32 socket", 0x40000000 | 41, 0x40000000 | 198),
    ],
)
def test_raw_system_calls_fail(name: str, x86_64: int, aarch64: int) -> None:
    number = {"x86_64": x86_64, "aarch64": aarch64}[platform.machine()]

    result = _run_restricted(f"print(libc.syscall({number}, 0, 0, 0, 0, 0), ctypes.get_errno())")

    assert result.stdout.split() == ["-1", "1"], name


@linux_only
def test_threads_started_before_are_restricted_too() -> None:
    program = """
import socket, threading
from rankwise.ingest.sandbox import restrict_process
go = threading.Event()
def later():
    go.wait()
    try:
        socket.socket()
    except PermissionError:
        print("refused")
thread = threading.Thread(target=later)
thread.start()
restrict_process()
go.set()
thread.join()
"""
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", program], capture_output=True, text=True, timeout=60, check=True
    )

    assert result.stdout == "refused\n"


@linux_only
def test_allowed_calls_work() -> None:
    result = _run_restricted(
        "import time; time.sleep(0.01); data = bytearray(50_000_000); del data\n"
        "print(bool(opened.read()), len(os.urandom(8)), time.time() > 0)"
    )

    assert result.stdout == "True 8 True\n"


def test_an_unknown_architecture_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parsing without the filter would go unnoticed."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "riscv64")

    with pytest.raises(sandbox.SandboxError, match="riscv64"):
        sandbox.restrict_process()


def test_a_process_without_a_sandbox_chunks_nothing(caplog: pytest.LogCaptureFixture) -> None:
    code = """
from rankwise.ingest import parser_process
from rankwise.ingest.sandbox import SandboxError
def fail():
    raise SandboxError("no list of system calls")
parser_process.restrict_process = fail
parser_process.main()
"""
    with (
        IsolatedChunker(ChunkingOptions(), 10, [sys.executable, "-I", "-c", code]) as chunker,
        pytest.raises(InterruptedFileError),
    ):
        chunker.chunk("a.py", b"def f(): ...")

    assert "refused to start: no list of system calls" in caplog.text


def _pdfs() -> Iterator[bytes]:
    plain = make_pdf(["retry with backoff"])
    yield plain
    for algorithm in ("RC4-128", "AES-256"):
        writer = PdfWriter()
        writer.append(PdfReader(io.BytesIO(plain)))
        try:
            writer.encrypt("secret", algorithm=algorithm)
        except Exception:  # noqa: S112 - AES needs a package that is not installed
            continue
        output = io.BytesIO()
        writer.write(output)
        yield output.getvalue()
    for encoding in ("Identity-H", "UniGB-UCS2-H", "90ms-RKSJ-H", "GBK-EUC-H", "ETen-B5-H"):
        yield plain.replace(b"/Helvetica", f"/Helvetica /Encoding /{encoding}".encode())
        # A font of type 0 is decoded with the codec of its encoding.
        yield plain.replace(
            b"/Type1 /BaseFont /Helvetica", f"/Type0 /BaseFont /X /Encoding /{encoding}".encode()
        )
    for name in ("LZW", "ASCII85", "ASCIIHex", "RunLength", "CCITTFax", "DCT", "JPX", "JBIG2"):
        yield plain.replace(b"<< /Length", f"<< /Filter /{name}Decode /Length".encode())


def test_the_sandbox_changes_no_result() -> None:
    files = [(file.path, file.content) for file in read_corpus(DEMO_CORPUS)[1]]
    files += [(f"{number}.pdf", data) for number, data in enumerate(_pdfs())]
    files += [("a.md", b"\xff"), ("a.py", b"def (:"), ("a.txt", "ağaç 🌳\n".encode())]

    with IsolatedChunker(ChunkingOptions(), 60) as chunker:
        for path, data in files:
            expected: object
            found: object
            try:
                expected = list(chunk_file(path, data, ChunkingOptions()))
            except UnusableFileError as error:
                expected = str(error)
            except DependencyError:
                # For JBIG2, pypdf would like to start another program.
                expected = "The file could not be processed"
            try:
                found = chunker.chunk(path, data).chunks
            except UnusableFileError as error:
                found = str(error)
            assert found == expected, path


@linux_only
def test_the_real_parser_process_is_restricted() -> None:
    with IsolatedChunker(ChunkingOptions(), 10) as chunker:
        chunker.chunk("a.py", b"def f(): ...")
        assert chunker._child is not None
        pid = chunker._child._process.pid
        status = Path(f"/proc/{pid}/status").read_text()
        own = Path("/proc/self/status").read_text()

    def filters(text: str) -> int:
        return int(text.partition("Seccomp_filters:")[2].split()[0])

    assert filters(status) == filters(own) + 1
    assert "NoNewPrivs:\t1" in status
