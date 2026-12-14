from collections import Counter
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from rankwise.evaluation.golden import (
    MAX_FILE_BYTES,
    MAX_QUERIES,
    MAX_TEXT_LENGTH,
    GoldenQuery,
    GoldenSet,
    GoldenSetError,
    load_golden,
)

_HEADER = "name: example\ndescription: A small set\nqueries:\n"
_QUERY = (
    '  - id: id-one\n    query: "Find one"\n    category: identifier\n'
    '    relevant_chunk_keys: ["code.py#One", "code.py#one"]\n'
)


def test_load_golden_returns_frozen_records() -> None:
    golden = load_golden(_HEADER + _QUERY)

    assert golden == GoldenSet(
        "example",
        "A small set",
        (GoldenQuery("id-one", "Find one", "identifier", ("code.py#One", "code.py#one")),),
    )
    with pytest.raises(FrozenInstanceError, match="cannot assign"):
        setattr(golden, "name", "changed")  # noqa: B010
    with pytest.raises(FrozenInstanceError, match="cannot assign"):
        setattr(golden.queries[0], "query", "changed")  # noqa: B010


def test_loads_all_queries_in_the_real_golden_set() -> None:
    fixture = Path(__file__).resolve().parents[3] / "demo" / "golden" / "resilience.yaml"
    golden = load_golden(fixture.read_text(encoding="utf-8"))

    assert golden.name == "resilience"
    assert len(golden.queries) == 53
    assert golden.queries[0].id == "id-with-jitter"
    assert Counter(query.category for query in golden.queries) == {
        "identifier": 10,
        "keyword": 10,
        "paraphrase": 13,
        "mixed": 10,
        "docs": 10,
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "expected a mapping"),
        ("[name, description, queries]", "expected a mapping"),
        (_HEADER, "queries must be a list"),
        (_HEADER + "  []", "queries must not be empty"),
        (_HEADER + "  - false", "query #1: expected a mapping"),
        (_HEADER.replace("name: example", "name: 12") + _QUERY, "name must be a string"),
        (_HEADER.replace("description: A small set\n", "") + _QUERY, "missing.*description"),
        ("extra: yes\n" + _HEADER + _QUERY, "unknown field 'extra'"),
        ("name: duplicated\n" + _HEADER + _QUERY, "duplicate field 'name'"),
        ("? [name]\n: repeated\n" + _HEADER + _QUERY, "field name must be a string"),
    ],
)
def test_rejects_invalid_set_structure(text: str, message: str) -> None:
    with pytest.raises(GoldenSetError, match=message):
        load_golden(text)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('    query: "Find one"\n', "", "missing.*query"),
        ("    category: identifier", "    extra: identifier", "unknown field 'extra'"),
        ("    category: identifier", "    category: []", "category must be a string"),
        ("    category: identifier", "    category: unrelated", "unknown category 'unrelated'"),
        ("    category: identifier", "    category: id\n    category: docs", "duplicate field"),
        ('"Find one"', "2024-01-01", "query must be a string"),
        ('"Find one"', "'  '", "query must not be blank"),
        ('["code.py#One", "code.py#one"]', "{}", "relevant_chunk_keys must be a list"),
        ('["code.py#One", "code.py#one"]', "[]", "relevant_chunk_keys must not be empty"),
        ('"code.py#one"', "true", "relevant_chunk_keys item #2 must be a string"),
        ('"code.py#one"', "''", "relevant_chunk_keys item #2 must not be blank"),
        ('"code.py#one"', '"code.py#One"', "duplicate relevant_chunk_keys entry 'code.py#One'"),
        ('"Find one"', "x" * (MAX_TEXT_LENGTH + 1), "query exceeds the limit"),
    ],
)
def test_query_errors_name_the_query(old: str, new: str, message: str) -> None:
    with pytest.raises(GoldenSetError, match=rf"query 'id-one'.*{message}"):
        load_golden(_HEADER + _QUERY.replace(old, new))


@pytest.mark.parametrize(
    ("new_id", "message"),
    [
        ("null", "must be a string"),
        ("''", "must not be blank"),
        ("'ID_One'", "must be kebab-case"),
    ],
)
def test_query_errors_handle_invalid_ids(new_id: str, message: str) -> None:
    with pytest.raises(GoldenSetError, match=rf"query .*id {message}"):
        load_golden(_HEADER + _QUERY.replace("id-one", new_id))


def test_duplicate_id_names_the_repeated_query() -> None:
    text = _HEADER + _QUERY + _QUERY.replace("Find one", "Find two")
    with pytest.raises(GoldenSetError, match=r"query #2.*id-one.*duplicate id"):
        load_golden(text)


def test_duplicate_text_names_both_queries() -> None:
    text = _HEADER + _QUERY + _QUERY.replace("id-one", "id-two").replace("Find one", " find ONE ")
    with pytest.raises(GoldenSetError, match=r"query 'id-two'.*duplicate query.*'id-one'"):
        load_golden(text)


def test_file_size_limit_counts_utf8_bytes() -> None:
    body = _HEADER + _QUERY
    padding = "é" * ((MAX_FILE_BYTES - len(body)) // 2)
    assert load_golden(body + "#" + padding[:-1]).name == "example"
    with pytest.raises(GoldenSetError, match="file size limit"):
        load_golden(body + "# " + padding)


def test_query_count_limit() -> None:
    queries = [
        _QUERY.replace("id-one", f"id-{index}").replace("Find one", f"Find {index}")
        for index in range(MAX_QUERIES + 1)
    ]
    assert len(load_golden(_HEADER + "".join(queries[:-1])).queries) == MAX_QUERIES
    with pytest.raises(GoldenSetError, match=rf"limit of {MAX_QUERIES} queries"):
        load_golden(_HEADER + "".join(queries))


@pytest.mark.parametrize(
    "document",
    [
        "queries: &cycle [*cycle]",
        "seed: &seed [x, x]\nrepeat: &repeat [*seed, *seed]\nbomb: [*repeat, *repeat]",
        "---\n*missing",
    ],
)
def test_rejects_aliases_before_expansion(document: str) -> None:
    with pytest.raises(GoldenSetError, match="YAML alias"):
        load_golden(document)


def test_rejects_deeply_nested_yaml() -> None:
    with pytest.raises(GoldenSetError, match="nesting is too deep"):
        load_golden("[" * 1_000 + "x" + "]" * 1_000)


def test_rejects_python_object_tags() -> None:
    text = _HEADER.replace("example", '!!python/object/apply:builtins.str ["x"]') + _QUERY
    with pytest.raises(GoldenSetError, match="name must be a string"):
        load_golden(text)


@pytest.mark.parametrize("suffix", ["[\n", "---\nname: extra document\n"])
def test_rejects_malformed_or_multiple_documents(suffix: str) -> None:
    with pytest.raises(GoldenSetError, match="invalid YAML"):
        load_golden(_HEADER + _QUERY + suffix)


@pytest.mark.parametrize("escape", [r"\0", r"\ud800"])
def test_rejects_characters_that_the_database_cannot_store(escape: str) -> None:
    text = _HEADER.replace("name: example", f'name: "a{escape}b"') + _QUERY
    assert escape in text
    with pytest.raises(GoldenSetError, match="cannot be stored"):
        load_golden(text)
