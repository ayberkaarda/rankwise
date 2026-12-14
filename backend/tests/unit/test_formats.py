import pytest

from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.formats import ChunkingOptions, chunk_file
from tests.support.pdf import make_pdf

OPTIONS = ChunkingOptions(max_chars=1800, overlap=200, max_pdf_pages=2)


def test_pdf_text_is_chunked() -> None:
    chunks = chunk_file("a.pdf", make_pdf(["retry with backoff", "second page"]), OPTIONS)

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
        chunk_file(path, data, OPTIONS)
