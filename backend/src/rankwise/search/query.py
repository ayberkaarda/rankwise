"""Turn a search box query into PostgreSQL tsqueries.

The syntax is that of `websearch_to_tsquery`: `"a phrase"`, `-excluded` and `OR`. The difference is
that plain terms are alternatives, so that one missing word does not empty a natural-language query:

- A chunk must contain every quoted phrase. Next to a phrase, plain terms only improve the rank.
- Without a quoted phrase, a chunk must contain at least one plain term.
- A chunk must not contain an excluded term.
- `OR` separates alternatives that each follow the rules above. One of them has to hold.

Phrases and exclusions are requirements, so vector candidates must meet them too. Plain terms are
not: finding chunks without them is the purpose of the vector side. For alternatives this means:

- `"a phrase" OR -word` admits vector candidates with the phrase and those without the word.
- An alternative of plain terms only admits every vector candidate, and so does a query that
  contains such an alternative. `yaml OR retry -jitter` can return a chunk about jitter, because
  whether a chunk is similar enough to `yaml` is not a condition that can be tested.
- An alternative of exclusions only admits vector candidates as above, but no keyword candidates. It
  names nothing to rank by and would match nearly every chunk. This is a deliberate difference from
  `websearch_to_tsquery`.

User input reaches PostgreSQL only as bound text for `phraseto_tsquery`. The queries composed here
consist of operators and of lexemes that PostgreSQL itself parsed and quoted.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import ARRAY, ColumnElement, Text, cast, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncConnection

# Must be the configuration of the generated column chunk.tsv.
ENGLISH: ColumnElement[str] = literal_column("'english'::regconfig")

# PostgreSQL rejects words over 2046 bytes, which 500 characters of at most 4 bytes cannot reach.
MAX_QUERY_CHARS = 500

# The operator needs something after it, and must not be the start of a longer word.
_OR = re.compile(r"or(?![-\w]).\s*\S", re.IGNORECASE | re.DOTALL)
_PHRASE = re.compile(r'"([^"]*)"?')
# A colon ends a word but may start one; this is how websearch_to_tsquery splits `a:b`.
_WORD = re.compile(r'[^\s"!&|()<][^\s"!&|()<:]*')

# One lexeme or phrase operator in PostgreSQL's text form of a tsquery.
_TSQUERY_TOKEN = re.compile(r"'((?:[^'\\]|''|\\\\)*)'|<(-|\d+)>")


def validate_query(query: str) -> str:
    """Return the query without surrounding white space, or raise ValueError."""
    query = query.strip()
    if len(query) > MAX_QUERY_CHARS:
        raise ValueError(f"the query must not be longer than {MAX_QUERY_CHARS} characters")
    if "\0" in query:
        raise ValueError("the query must not contain NUL characters")
    if not any(character.isalnum() for character in query):
        raise ValueError("the query must contain at least one letter or digit")
    return query


@dataclass(frozen=True, slots=True)
class Operand:
    """A word or quoted phrase as the user typed it."""

    text: str
    quoted: bool = False
    excluded: bool = False


def split_query(query: str) -> list[list[Operand]]:
    """Split a query like `websearch_to_tsquery` does, into alternatives of operands."""
    alternatives: list[list[Operand]] = [[]]
    position = 0
    excluded = False
    after_operand = False
    while position < len(query):
        character = query[position]
        if character.isspace():
            position += 1
        elif after_operand and _OR.match(query, position):
            alternatives.append([])
            position += 2
            after_operand = False
        elif character == "-":
            excluded = not excluded
            position += 1
            after_operand = False
        elif match := _PHRASE.match(query, position) or _WORD.match(query, position):
            quoted = character == '"'
            text = match[1] if quoted else match[0]
            alternatives[-1].append(Operand(text, quoted, excluded))
            position = match.end()
            excluded = False
            after_operand = True
        else:
            # An operator of tsquery, which has no meaning in this syntax.
            position += 1
    return alternatives


@dataclass(frozen=True, slots=True)
class Term:
    """An operand as PostgreSQL understands it."""

    text: str
    # Consecutive lexemes with their distance from the first one.
    lexemes: tuple[tuple[int, str], ...]
    tsquery: str


@dataclass(frozen=True, slots=True)
class KeywordQuery:
    """`match` selects chunks and `rank` scores them. Both are null when nothing can match."""

    match: str | None
    rank: str | None
    # The phrases and exclusions, which vector candidates must satisfy. Null if there are none.
    required: str | None
    # The distinct terms that a result may contain, in query order.
    terms: tuple[Term, ...]


async def parse_query(connection: AsyncConnection, query: str) -> KeywordQuery:
    alternatives = split_query(query)
    texts = list(dict.fromkeys(operand.text for group in alternatives for operand in group))
    operand = (
        func.unnest(cast(texts, ARRAY(Text))).table_valued("text", name="operand").render_derived()
    )
    rows = await connection.execute(
        select(operand.c.text, cast(func.phraseto_tsquery(ENGLISH, operand.c.text), Text))
    )
    terms = {text: make_term(text, tsquery) for text, tsquery in rows}
    return compose(alternatives, terms)


def make_term(text: str, tsquery: str) -> Term | None:
    """Interpret the text form of a `phraseto_tsquery` result. Return None if it has no lexemes."""
    lexemes: list[tuple[int, str]] = []
    offset = 0
    for match in _TSQUERY_TOKEN.finditer(tsquery):
        lexeme, distance = match.groups()
        if distance is None:
            lexemes.append((offset, lexeme.replace("''", "'").replace("\\\\", "\\")))
        else:
            offset += 1 if distance == "-" else int(distance)
    if not lexemes:
        return None
    if len(lexemes) > 1:
        # chunk.tsv is the header (weight A) followed by the text (weight B). Asking for one weight
        # keeps a phrase from matching across the boundary.
        tsquery = _any(
            _TSQUERY_TOKEN.sub(lambda m, w=weight: m[0] + w if m[2] is None else m[0], tsquery)  # type: ignore[misc]
            for weight in (":A", ":B")
        )
    return Term(text, tuple(lexemes), tsquery)


def compose(
    alternatives: Sequence[Sequence[Operand]], terms: dict[str, Term | None]
) -> KeywordQuery:
    matches: list[str] = []
    requirements: list[str] = []
    unconstrained = False
    wanted: dict[str, Term] = {}
    for group in alternatives:
        # Like PostgreSQL, ignore operands that are only stop words or punctuation.
        known = [(operand, term) for operand in group if (term := terms[operand.text])]
        if not known:
            continue
        exclusions = [f"!({term.tsquery})" for operand, term in known if operand.excluded]
        included = [(operand, term) for operand, term in known if not operand.excluded]
        phrases = [term.tsquery for operand, term in included if operand.quoted]
        if phrases or exclusions:
            requirements.append(_all([*phrases, *exclusions]))
        else:
            unconstrained = True
        if not included:
            continue
        base = _all(phrases) if phrases else _any(term.tsquery for _, term in included)
        matches.append(_all([base, *exclusions]))
        for _, term in included:
            wanted.setdefault(term.tsquery, term)
    return KeywordQuery(
        match=_any(matches) if matches else None,
        rank=_any(wanted) if wanted else None,
        required=_any(requirements) if requirements and not unconstrained else None,
        terms=tuple(wanted.values()),
    )


def _all(tsqueries: Iterable[str]) -> str:
    return " & ".join(f"({tsquery})" for tsquery in dict.fromkeys(tsqueries))


def _any(tsqueries: Iterable[str]) -> str:
    return " | ".join(f"({tsquery})" for tsquery in dict.fromkeys(tsqueries))
