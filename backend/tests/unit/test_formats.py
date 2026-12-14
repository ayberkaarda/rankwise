from dataclasses import replace

import pytest

from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.formats import ChunkingOptions, chunk_file
from tests.support.pdf import make_pdf

OPTIONS = ChunkingOptions(max_chars=1800, overlap=200, max_pdf_pages=2)


def test_pdf_text_is_chunked() -> None:
    chunks = list(chunk_file("a.pdf", make_pdf(["retry with backoff", "second page"]), OPTIONS))

    assert [chunk.key for chunk in chunks] == ["a.pdf#document#1"]
    assert "retry with backoff" in chunks[0].text
    assert "second page" in chunks[0].text


def test_line_ends_and_byte_order_mark_are_normalised() -> None:
    (chunk,) = chunk_file("a.py", b"\xef\xbb\xbfdef f():\r\n    pass\r\n", OPTIONS)

    assert chunk.text == "def f():\n    pass"


@pytest.mark.parametrize(
    ("path", "data", "message"),
    [
        ("a.pdf", make_pdf(["one", "two", "three"]), "more than 2 pages"),
        ("a.pdf", b"%PDF-1.7 nonsense", "damaged"),
        ("a.md", b"\xff\xfe\x00", "not valid UTF-8"),
        ("a.txt", b"a\0b", "binary"),
        ("a.py", b"def (:", "syntax errors"),
        ("a.exe", b"MZ", "not supported"),
    ],
)
def test_unusable_files(path: str, data: bytes, message: str) -> None:
    with pytest.raises(UnusableFileError, match=message):
        list(chunk_file(path, data, OPTIONS))


@pytest.mark.parametrize(
    ("path", "data", "options"),
    [
        ("a.py", b"def f(): ...\n" * 11, replace(OPTIONS, max_chunks=10)),
        ("a.md", b"# h\n" * 11, replace(OPTIONS, max_chunks=10)),
        ("a.py", b"def f(): ...\n" * 11, replace(OPTIONS, max_output_bytes=200)),
        # The heading is repeated in the context of every chunk of its section.
        (
            "a.md",
            b"# " + b"h" * 10_000 + b"\n\n" + b"word\n\n" * 50_000,
            replace(OPTIONS, max_output_bytes=1_000_000),
        ),
    ],
)
def test_output_is_limited(path: str, data: bytes, options: ChunkingOptions) -> None:
    with pytest.raises(UnusableFileError, match="too many chunks"):
        list(chunk_file(path, data, options))


def test_code_is_chunked_only_as_far_as_the_limit() -> None:
    chunks = chunk_file("a.py", b"def f(): ...\n" * 100, replace(OPTIONS, max_chunks=3))

    assert [next(chunks).start_line for _ in range(3)] == [1, 2, 3]
    with pytest.raises(UnusableFileError):
        next(chunks)
