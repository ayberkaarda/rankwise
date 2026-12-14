"""The chunk shape shared by the prose and code chunkers."""

from dataclasses import dataclass
from typing import Literal

ChunkKind = Literal["function", "class", "method", "section", "paragraph"]


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    """One chunk before embedding. Lines are 1-based and inclusive."""

    key: str
    path: str
    lang: str | None
    symbol: str | None
    kind: ChunkKind
    start_line: int
    end_line: int
    text: str
    context_header: str
