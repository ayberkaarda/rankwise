"""Locate matched terms in a chunk's text, using PostgreSQL's own parser and dictionaries.

`ts_headline` is not used because it also marks the single words of a phrase that did not match.
`ts_debug` would show the same tokens as the query here, but takes about seven times as long.
"""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable, Sequence

from sqlalchemy import (
    ARRAY,
    Select,
    SQLColumnExpression,
    Text,
    and_,
    case,
    cast,
    column,
    func,
    select,
    table,
    true,
)

from rankwise.search.query import ENGLISH, Term

# Token types that the parser returns as a whole and then once more in parts:
# url, numhword, asciihword and hword.
_COMPOUNDS = (5, 15, 16, 17)
# PostgreSQL does not index longer words, and does not count them in positions either.
_MAX_WORD_BYTES = 2047

_dictionary_map = table(
    "pg_ts_config_map", column("mapcfg"), column("maptokentype"), column("mapdict")
)

# The position of a word as in a tsvector, its character offset and length, and its lexeme.
type Word = tuple[int, int, int, str]


def words_statement(
    text: SQLColumnExpression[str], lexemes: Sequence[str]
) -> Select[int, int, int, str]:
    """Select the words of `text` that were indexed as one of the lexemes.

    The configuration `english` has exactly one dictionary per token type, so no choice between
    dictionaries is needed.
    """
    token = (
        func.ts_parse("default", text)
        .table_valued("tokid", "token", with_ordinality="number", name="token")
        .render_derived()
    )
    indexed = and_(
        _dictionary_map.c.mapcfg == ENGLISH,
        _dictionary_map.c.maptokentype == token.c.tokid,
        func.octet_length(token.c.token) <= _MAX_WORD_BYTES,
    )
    length = func.length(token.c.token)
    step = case((token.c.tokid.in_(_COMPOUNDS), 0), else_=length)
    word = (
        select(
            func.ts_lexize(_dictionary_map.c.mapdict, token.c.token).label("lexemes"),
            func.count(_dictionary_map.c.mapdict).over(order_by=token.c.number).label("position"),
            (func.sum(step).over(order_by=token.c.number) - step).label("start"),
            length.label("length"),
        )
        .select_from(token.outerjoin(_dictionary_map, indexed))
        .subquery("word")
    )
    found = func.unnest(word.c.lexemes).table_valued("lexeme", name="found").render_derived()
    return (
        select(word.c.position, word.c.start, word.c.length, found.c.lexeme)
        .select_from(word.join(found, true()))
        .where(found.c.lexeme == func.any(cast(lexemes, ARRAY(Text))))
    )


def find_spans(text: str, words: Iterable[Word], terms: Iterable[Term]) -> list[tuple[int, int]]:
    """Return the merged ranges of all occurrences of the terms, in UTF-16 code units."""
    ranges: dict[int, tuple[int, int]] = {}
    positions: dict[str, set[int]] = defaultdict(set)
    for position, start, length, lexeme in words:
        ranges[position] = (start, start + length)
        positions[lexeme].add(position)
    spans: list[tuple[int, int]] = []
    for term in terms:
        occurrences = [
            {position - distance for position in positions[lexeme]}
            for distance, lexeme in term.lexemes
        ]
        for first in set.intersection(*occurrences):
            found = [ranges[first + distance] for distance, _ in term.lexemes]
            spans.append((min(start for start, _ in found), max(end for _, end in found)))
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
    if not spans or max(text) <= "\uffff":
        return spans
    wide = [index for index, character in enumerate(text) if ord(character) > 0xFFFF]
    return [
        (start + bisect_left(wide, start), end + bisect_left(wide, end)) for start, end in spans
    ]
