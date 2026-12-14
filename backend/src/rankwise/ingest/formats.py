"""Choose how to chunk a file from its name, and turn its bytes into chunks."""

import io
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from rankwise.ingest.chunk import ChunkDraft
from rankwise.ingest.code import CodeSyntaxError, Dialect, chunk_code
from rankwise.ingest.errors import UnusableFileError
from rankwise.ingest.prose import chunk_markdown, chunk_plain_text

_CODE: dict[str, Dialect] = {
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".go": "go",
    ".java": "java",
}
_MARKDOWN = frozenset({".md", ".markdown"})
_PLAIN_TEXT = frozenset({".txt"})
_PDF = frozenset({".pdf"})

# Chunks are whole lines, so a minified file would repeat its one line for every symbol on it.
# Ordinary code grows by less than a factor of two, where a type repeats the types inside it.
_MAX_GROWTH = 4
_FREE_GROWTH = 20_000

DOCUMENT_SUFFIXES = _MARKDOWN | _PLAIN_TEXT | _PDF
REPOSITORY_SUFFIXES = _CODE.keys() | _MARKDOWN | _PLAIN_TEXT


@dataclass(frozen=True, slots=True)
class ChunkingOptions:
    max_chars: int = 1800
    overlap: int = 200
    max_pdf_pages: int = 500
    # What a single file may produce.
    max_chunks: int = 50_000
    max_output_bytes: int = 100 * 1024 * 1024


def suffix_of(path: str) -> str:
    return PurePosixPath(path).suffix.lower()


def decode_text(data: bytes) -> str:
    """Decode UTF-8 with LF line ends, as both chunkers expect it."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise UnusableFileError("The file is not valid UTF-8 text") from None
    if "\0" in text:
        raise UnusableFileError("The file is binary, not text")
    return text.replace("\r\n", "\n")


def chunk_file(path: str, data: bytes, options: ChunkingOptions) -> Iterator[ChunkDraft]:
    """Chunk one file, or raise `UnusableFileError`, possibly after some chunks."""
    size = 0
    for count, chunk in enumerate(_chunks(path, data, options), start=1):
        size += sum(len(part.encode()) for part in (chunk.key, chunk.text, chunk.context_header))
        if count > options.max_chunks or size > options.max_output_bytes:
            raise UnusableFileError("The file produces too many chunks")
        yield chunk


def _chunks(path: str, data: bytes, options: ChunkingOptions) -> Iterable[ChunkDraft]:
    suffix = suffix_of(path)
    if dialect := _CODE.get(suffix):
        return _limit_growth(chunk_code(path, decode_text(data), dialect), len(data))
    if suffix in _MARKDOWN:
        chunk_prose = chunk_markdown
        text = decode_text(data)
    elif suffix in _PLAIN_TEXT:
        chunk_prose = chunk_plain_text
        text = decode_text(data)
    elif suffix in _PDF:
        chunk_prose = chunk_plain_text
        text = extract_pdf_text(data, options.max_pdf_pages)
    else:
        raise UnusableFileError("The file type is not supported")
    return chunk_prose(path, text, max_chars=options.max_chars, overlap=options.overlap)


def _limit_growth(chunks: Iterable[ChunkDraft], file_size: int) -> Iterator[ChunkDraft]:
    remaining = _MAX_GROWTH * file_size + _FREE_GROWTH
    try:
        for chunk in chunks:
            remaining -= len(chunk.text)
            if remaining < 0:
                raise UnusableFileError("The file repeats too much text, it may be minified")
            yield chunk
    except CodeSyntaxError:
        raise UnusableFileError("The file has syntax errors") from None


def extract_pdf_text(data: bytes, max_pages: int) -> str:
    """Return the text layer of a PDF, with a blank line between pages."""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise UnusableFileError("The PDF is encrypted")
        if len(reader.pages) > max_pages:
            raise UnusableFileError(f"The PDF has more than {max_pages} pages")
        pages = [page.extract_text() for page in reader.pages]
    except UnusableFileError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        # pypdf reports damaged files with its own errors and, deep inside, with built-in ones.
        raise UnusableFileError("The PDF is damaged and cannot be read") from None
    text = "\n\n".join(pages)
    # Broken font tables produce NUL and lone surrogates, which PostgreSQL cannot store.
    return text.replace("\0", "").encode("utf-8", "replace").decode()
