import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy import text

from rankwise.cli import main
from rankwise.config import Settings
from rankwise.db.models import EvalSet
from rankwise.db.session import create_engine
from rankwise.evaluation.golden import GoldenQuery, GoldenSetError
from rankwise.evaluation.sets import import_golden
from tests.support.evaluation import GOLDEN, Lab

GOLDEN_YAML = """
name: small
description: One query
queries:
  - id: kw-backoff
    query: backoff
    category: keyword
    relevant_chunk_keys: ["a.py#retry"]
"""


@pytest.fixture
async def lab(database_url: str) -> AsyncIterator[Lab]:
    engine = create_engine(database_url)
    yield await Lab.create(Settings(database_url=database_url), engine)
    await engine.dispose()


async def test_the_same_set_is_stored_once_and_a_changed_one_as_a_new_version(lab: Lab) -> None:
    experiment_id = await lab.submit()
    corrected = replace(GOLDEN.queries[0], relevant_chunk_keys=("a.py#retry",))

    async with lab.sessions.begin() as session:
        again = await import_golden(session, GOLDEN, lab.source_id)
    async with lab.sessions.begin() as session:
        changed = replace(GOLDEN, queries=(corrected, *GOLDEN.queries[1:]))
        other = await import_golden(session, changed, lab.source_id)

    assert (again.id, again.created) == (lab.eval_set_id, False)
    assert other.created
    async with lab.sessions() as session:
        assert (await session.get_one(EvalSet, lab.eval_set_id)).superseded
        assert not (await session.get_one(EvalSet, other.id)).superseded
    # The experiment still refers to the labels that it was created with.
    assert (await lab.experiment(experiment_id)).eval_set_id == lab.eval_set_id


@pytest.mark.parametrize("query", ["x" * 501, "&&"])
async def test_a_query_that_cannot_be_searched_for_is_refused(lab: Lab, query: str) -> None:
    golden = replace(GOLDEN, queries=(GoldenQuery("kw-bad", query, "keyword", ("a",)),))

    async with lab.sessions() as session:
        with pytest.raises(GoldenSetError, match="'kw-bad' cannot be searched for"):
            await import_golden(session, golden, lab.source_id)


def _execute(url: str, statement: str) -> list[tuple[object, ...]]:
    engine = create_sync_engine(url)
    try:
        with engine.begin() as connection:
            result = connection.execute(text(statement))
            return [tuple(row) for row in result] if result.returns_rows else []
    finally:
        engine.dispose()


def _add_source(url: str, identity: str) -> uuid.UUID:
    source_id = uuid.uuid4()
    _execute(
        url,
        "INSERT INTO source (id, kind, uri, identity, name) "  # noqa: S608 - fixed test values
        f"VALUES ('{source_id}', 'repo', 'u', '{identity}', 'repo')",
    )
    return source_id


def test_load_golden(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("RANKWISE_DATABASE_URL", database_url)
    source_id = _add_source(database_url, "one")
    file = tmp_path / "set.yaml"
    file.write_text(GOLDEN_YAML, encoding="utf-8")

    main(["load-golden", str(file), "--source", "repo"])
    for selector in (str(source_id), "u", "one"):
        main(["load-golden", str(file), "--source", selector])

    first, *repeated = capsys.readouterr().out.splitlines()
    assert first.startswith("small: 1 queries, loaded as evaluation set ")
    assert first.endswith(f"for source {source_id} (u)")
    assert repeated == [first.replace("loaded", "unchanged")] * 3


def test_load_golden_explains_what_is_wrong(
    database_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RANKWISE_DATABASE_URL", database_url)
    file = tmp_path / "set.yaml"
    command = ["load-golden", str(file), "--source", "repo"]
    with pytest.raises(SystemExit, match=r"set\.yaml"):
        main(command)

    file.write_text("name: x", encoding="utf-8")
    with pytest.raises(SystemExit, match="missing field"):
        main(command)

    file.write_text(GOLDEN_YAML, encoding="utf-8")
    with pytest.raises(SystemExit, match="no source named 'repo'"):
        main(command)

    _add_source(database_url, "one")
    _add_source(database_url, "two")
    with pytest.raises(SystemExit, match=r"more than one source is named"):
        main(command)
    with pytest.raises(SystemExit, match=r"more than one source has address"):
        main([*command[:-1], "u"])


def test_load_golden_uses_the_bundled_address_despite_a_name_collision(
    database_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("RANKWISE_DATABASE_URL", database_url)
    _execute(
        database_url,
        "INSERT INTO source (id, kind, uri, identity, name) VALUES "
        "('dc0ebb10-3eb3-4d4e-ad4e-2acac7c12981', 'repo', 'https://example.com/resilience', "
        "'https://example.com/resilience', 'resilience')",
    )
    file = tmp_path / "set.yaml"
    file.write_text(GOLDEN_YAML, encoding="utf-8")
    command = ["load-golden", str(file), "--source"]

    with pytest.raises(SystemExit, match=r"the bundled source 'bundled:resilience' is missing"):
        main([*command, "resilience"])
    assert _execute(database_url, "SELECT source_id FROM eval_set") == []

    main(["seed-demo"])
    with pytest.raises(SystemExit, match=r"more than one source is named 'resilience'"):
        main([*command, "resilience"])
    main([*command, "bundled:resilience"])

    assert capsys.readouterr().out.splitlines()[-1].endswith("(bundled:resilience)")
    assert _execute(
        database_url,
        "SELECT source.uri FROM eval_set JOIN source ON source.id = eval_set.source_id",
    ) == [("bundled:resilience",), ("bundled:resilience",)]


def test_seeding_twice_adds_nothing(
    database_url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RANKWISE_DATABASE_URL", database_url)
    main(["seed-demo"])
    first = capsys.readouterr().out
    # Whatever became of the experiment, it is not repeated.
    _execute(database_url, "UPDATE experiment SET status = 'failed'")
    main(["seed-demo"])

    assert capsys.readouterr().out == first
    assert _execute(
        database_url,
        "SELECT (SELECT count(*) FROM source), (SELECT count(*) FROM eval_set), "
        "(SELECT count(*) FROM eval_query), (SELECT count(*) FROM experiment)",
    ) == [(1, 1, 53, 1)]
