"""Compare the query and token handling with what PostgreSQL itself does, on generated input."""

from collections.abc import Iterator

import psycopg
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import make_url

from rankwise.search.highlight import Token, find_spans, index_words
from rankwise.search.query import MAX_QUERY_CHARS, compose, make_term, split_query

# Pieces with a meaning for the websearch syntax or for the text search parser.
_PIECES = st.sampled_from(
    [
        *("retry", "Backoff", "the", "or", "OR", "non-blocking", "foo_bar", "a.b/c", "x@y.com"),
        *("http://h.io/p?q=1&r=2", "v1.2", "-5", "3.1e4", "<b>", "&amp;", "don't"),
        *("naïve", "ß", "\U0001f680"),
        *' ""--\'\\:*()&|!<>,;_/.=\t\n',
    ]
)
_INPUT = st.lists(_PIECES, max_size=14).map(" ".join) | st.lists(_PIECES, max_size=14).map("".join)


@pytest.fixture(scope="module")
def connection(server_url: str) -> Iterator[psycopg.Connection]:
    url = make_url(server_url).set(drivername="postgresql")
    with psycopg.connect(url.render_as_string(hide_password=False), autocommit=True) as connection:
        yield connection


def _value(connection: psycopg.Connection, query: str, *parameters: object) -> str:
    row = connection.execute(query.encode(), parameters).fetchone()
    assert row is not None
    return str(row[0])


def _phrase(connection: psycopg.Connection, text: str) -> str:
    return _value(connection, "SELECT phraseto_tsquery('english', %s)", text)


@settings(max_examples=300, deadline=None)
@given(query=_INPUT)
def test_operands_are_those_of_websearch_to_tsquery(
    connection: psycopg.Connection, query: str
) -> None:
    alternatives = []
    for group in split_query(query):
        terms = [(operand, _phrase(connection, operand.text)) for operand in group]
        required = [f"{'!' * operand.excluded}({term})" for operand, term in terms if term]
        if required:
            alternatives.append(" & ".join(required))

    composed = _value(connection, "SELECT %s::tsquery", " | ".join(alternatives))

    expected = _value(connection, "SELECT websearch_to_tsquery('english', %s)", query)
    assert composed == _value(connection, "SELECT %s::tsquery", expected.replace("!!", ""))


@settings(max_examples=300, deadline=None)
@given(query=_INPUT)
def test_composed_queries_are_always_valid(connection: psycopg.Connection, query: str) -> None:
    alternatives = split_query(query)
    terms = {
        operand.text: make_term(operand.text, _phrase(connection, operand.text))
        for group in alternatives
        for operand in group
    }

    keyword = compose(alternatives, terms)

    for tsquery in (keyword.match, keyword.rank, keyword.allowed):
        if tsquery is not None:
            assert _value(connection, "SELECT %s::tsquery", tsquery)


@pytest.mark.parametrize("character", ["a", "\u0800", "\U00020000", "\u0130", "\u023a"])
def test_longest_possible_word_is_accepted(connection: psycopg.Connection, character: str) -> None:
    assert _phrase(connection, character * MAX_QUERY_CHARS)


def _tokens(connection: psycopg.Connection, text: str) -> list[Token]:
    rows = connection.execute("SELECT alias, token, lexemes FROM ts_debug('english', %s)", [text])
    return [Token(*row) for row in rows]


@settings(max_examples=300, deadline=None)
@given(text=_INPUT)
def test_word_positions_are_those_of_the_index(connection: psycopg.Connection, text: str) -> None:
    tokens = _tokens(connection, text)

    ranges, positions = index_words(tokens)

    words = [token.text for token in tokens if token.lexemes is not None]
    assert [text[start:end] for start, end in ranges.values()] == words
    indexed = connection.execute(
        "SELECT lexeme, positions FROM unnest(to_tsvector('english', %s))", [text]
    )
    assert positions == dict(indexed.fetchall())


@pytest.mark.parametrize(
    ("query", "text", "highlighted"),
    [
        pytest.param("retries", "Retry, retrying; pretrial", ["Retry", "retrying"], id="stemming"),
        pytest.param(
            "retry", "\U0001f680 retry \U0001f680\U0001f680 retry", ["retry"] * 2, id="emoji"
        ),
        pytest.param(
            '"retry policy"',
            "retry a policy, policy, Retry\npolicies",
            ["Retry\npolicies"],
            id="only whole phrases",
        ),
        pytest.param(
            '"state of the art"', "state of the art, state art", ["state of the art"], id="gap"
        ),
        pytest.param("wait_random", "x = wait_random(1)", ["wait_random"], id="identifier"),
        pytest.param("non-blocking", "a non-blocking call", ["non-blocking"], id="hyphen"),
        pytest.param(
            "blocking", "a non-blocking call", ["blocking"], id="part of a hyphenated word"
        ),
        pytest.param('"a-b c" "b c d"', "a-b c d", ["a-b c d"], id="overlap"),
        pytest.param("example.com", "see http://example.com/a", ["example.com"], id="host"),
        pytest.param("jitter", "é <b>jitter</b> &amp; jitter", ["jitter"] * 2, id="markup"),
    ],
)
def test_spans(
    connection: psycopg.Connection, query: str, text: str, highlighted: list[str]
) -> None:
    operands = [operand for group in split_query(query) for operand in group]
    terms = [make_term(operand.text, _phrase(connection, operand.text)) for operand in operands]

    spans = find_spans(text, _tokens(connection, text), [term for term in terms if term])

    utf16 = text.encode("utf-16-le")
    assert [utf16[2 * start : 2 * end].decode("utf-16-le") for start, end in spans] == highlighted
