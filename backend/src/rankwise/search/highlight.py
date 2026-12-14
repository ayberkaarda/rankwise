"""Locate matched terms in a chunk's text, using PostgreSQL's own parser and dictionaries.

`ts_headline` is not used because it also marks the single words of a phrase that did not match.
"""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, true
from sqlalchemy.ext.asyncio import AsyncConnection

from rankwise.db.models import Chunk
from rankwise.search.query import ENGLISH, Term

# The parser returns these tokens as a whole and then once more in parts.
_COMPOUNDS = frozenset({"asciihword", "hword", "numhword", "url"})


@dataclass(frozen=True, slots=True)
class Token:
    alias: str
    text: str
    # Null for a token that is not indexed, empty for a stop word.
    lexemes: list[str] | None


async def fetch_tokens(
    connection: AsyncConnection, chunk_ids: Sequence[int]
) -> dict[int, list[Token]]:
    """Return every token of each chunk's text, in order and including white space."""
    columns = ("alias", "description", "token", "dictionaries", "dictionary", "lexemes")
    debug = (
        func.ts_debug(ENGLISH, Chunk.text)
        .table_valued(*columns, with_ordinality="position", name="debug")
        .render_derived()
    )
    rows = await connection.execute(
        select(Chunk.id, debug.c.alias, debug.c.token, debug.c.lexemes)
        .join(debug, true())
        .where(Chunk.id.in_(chunk_ids))
        .order_by(Chunk.id, debug.c.position)
    )
    tokens: dict[int, list[Token]] = defaultdict(list)
    for chunk_id, alias, text, lexemes in rows:
        tokens[chunk_id].append(Token(alias, text, lexemes))
    return tokens


def index_words(tokens: Iterable[Token]) -> tuple[dict[int, tuple[int, int]], dict[str, list[int]]]:
    """Return the character range of every word position and the positions of every lexeme.

    Positions count like those in a tsvector: stop words have one, unindexed tokens do not.
    """
    ranges: dict[int, tuple[int, int]] = {}
    positions: dict[str, list[int]] = defaultdict(list)
    cursor = 0
    for token in tokens:
        if token.lexemes is not None:
            position = len(ranges) + 1
            ranges[position] = (cursor, cursor + len(token.text))
            for lexeme in token.lexemes:
                positions[lexeme].append(position)
        if token.alias not in _COMPOUNDS:
            cursor += len(token.text)
    return ranges, positions


def find_spans(text: str, tokens: Iterable[Token], terms: Iterable[Term]) -> list[tuple[int, int]]:
    """Return the merged ranges of all occurrences of the terms, in UTF-16 code units."""
    ranges, positions = index_words(tokens)
    spans: list[tuple[int, int]] = []
    for term in terms:
        occurrences = [
            {position - distance for position in positions.get(lexeme, ())}
            for distance, lexeme in term.lexemes
        ]
        for first in set.intersection(*occurrences):
            words = [ranges[first + distance] for distance, _ in term.lexemes]
            spans.append((min(start for start, _ in words), max(end for _, end in words)))
    return _to_utf16(text, _merge(spans))


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _to_utf16(text: str, spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Characters outside the basic multilingual plane take two UTF-16 code units."""
    wide = [index for index, character in enumerate(text) if ord(character) > 0xFFFF]
    return [
        (start + bisect_left(wide, start), end + bisect_left(wide, end)) for start, end in spans
    ]
