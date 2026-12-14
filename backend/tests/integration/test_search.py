import asyncio
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine as create_sync_engine
from sqlalchemy import event, insert, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.db.models import Chunk, SourceStatus
from rankwise.db.session import create_engine
from rankwise.embedding import FloatArray
from rankwise.search import service
from rankwise.search.connection import search_connection
from rankwise.search.fusion import FusedHit, rrf_fuse
from rankwise.search.models import FusionMethod, SearchConfig, SearchMode
from rankwise.search.service import search
from tests.support.api import AUTHORIZED
from tests.support.corpus import Passage, add_source
from tests.support.hash_embedder import HashEmbedder

# Settings of the current session that differ from those of a new one.
_CHANGED_SETTINGS = text(
    "SELECT name, setting FROM pg_settings WHERE setting <> reset_val AND name IN "
    "('hnsw.ef_search', 'hnsw.iterative_scan', 'plan_cache_mode', 'statement_timeout')"
)

RETRY = Passage("a.py#retry", "def retry(): sleep with exponential backoff", "a.py retry")
POLICY = Passage("b.py#policy", "the retry policy of a client", "b.py policy")
JITTER = Passage("c.py#jitter", "exponential jitter before backoff", "c.py jitter")
PARSE = Passage("d.py#parse", "parse a yaml file", "d.py parse")
PASSAGES = [RETRY, POLICY, JITTER, PARSE]


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def app(database_url: str) -> AsyncIterator[FastAPI]:
    app = create_app(Settings(database_url=database_url), embedder=HashEmbedder())
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(
        transport=ASGITransport(app), base_url="http://localhost", headers=AUTHORIZED
    ) as client:
        yield client


async def _get(client: AsyncClient, q: str, **parameters: Any) -> dict[str, Any]:
    response = await client.get("/api/search", params={"q": q, **parameters})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _keys(body: dict[str, Any]) -> list[str]:
    return [result["chunk_key"] for result in body["results"]]


def _config(mode: str, **values: Any) -> SearchConfig:
    return SearchConfig(mode=SearchMode(mode), **values)


# Response contract


async def test_hybrid_response_has_the_documented_shape(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    source = await add_source(engine, [RETRY], name="demo")

    body = await _get(client, "retries", k=1)

    timings = body.pop("timings_ms")
    assert set(timings) == {"embed", "keyword", "vector", "fuse", "explain", "total"}
    assert all(value > 0 for value in timings.values())
    (explain,) = [result.pop("explain") for result in body["results"]]
    assert body == {
        "query": "retries",
        "mode": "hybrid",
        "fusion": "rrf",
        "k": 1,
        "alpha": 0.5,
        "rrf_k": 60,
        "candidates": 50,
        "results": [
            {
                "rank": 1,
                "chunk_key": "a.py#retry",
                "source_id": str(source.id),
                "source_name": "demo",
                "path": "a.py",
                "lang": "python",
                "symbol": "retry",
                "kind": "function",
                "start_line": 1,
                "end_line": 1,
                "text": RETRY.text,
                "context_header": RETRY.header,
                "score": pytest.approx(2 / 61),
            }
        ],
    }
    assert explain["keyword"].keys() == {"rank", "score", "contribution"}
    assert explain["vector"].keys() == {"rank", "similarity", "contribution"}
    assert explain["fused_score"] == pytest.approx(2 / 61)
    assert explain["matched_terms"] == ["retries"]
    assert explain["matched_spans"] == [[4, 9]]


@pytest.mark.parametrize(
    ("mode", "score_name", "other", "stages"),
    [
        ("keyword", "score", "vector", {"keyword"}),
        ("vector", "similarity", "keyword", {"embed", "vector"}),
    ],
)
async def test_single_mode_reports_the_raw_score_of_its_side(
    engine: AsyncEngine,
    client: AsyncClient,
    mode: str,
    score_name: str,
    other: str,
    stages: set[str],
) -> None:
    await add_source(engine, PASSAGES)

    body = await _get(client, "exponential backoff", mode=mode)

    assert (body["fusion"], body["alpha"]) == (None, None)
    ran = {stage for stage, value in body["timings_ms"].items() if value is not None}
    assert ran == stages | {"explain", "total"}
    scores = [result["score"] for result in body["results"]]
    assert scores == sorted(scores, reverse=True)
    for rank, result in enumerate(body["results"], start=1):
        side = result["explain"][mode]
        assert (result["rank"], side["rank"]) == (rank, rank)
        assert side[score_name] == result["score"]
        assert side["contribution"] is None
        assert result["explain"][other] is None
        assert result["explain"]["fused_score"] is None


# Retrieval


async def test_keyword_mode_does_not_need_every_word(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    await add_source(engine, PASSAGES)

    body = await _get(client, "how do I retry with exponential kubernetes", mode="keyword")

    assert _keys(body) == ["a.py#retry", "b.py#policy", "c.py#jitter"]


async def test_vector_mode_orders_by_similarity(engine: AsyncEngine, client: AsyncClient) -> None:
    await add_source(engine, PASSAGES)

    body = await _get(client, "parse yaml", mode="vector")

    assert _keys(body)[0] == "d.py#parse"
    assert len(body["results"]) == len(PASSAGES)


@pytest.mark.parametrize("fusion", list(FusionMethod))
async def test_contributions_add_up_and_one_sided_hits_keep_their_side(
    engine: AsyncEngine, fusion: FusionMethod
) -> None:
    await add_source(engine, PASSAGES)

    # Two candidates per side. The vector side reads the words as they are, so only the keyword
    # side finds "retry" here.
    response = await search(
        engine,
        HashEmbedder(),
        "retries yaml parse",
        _config("hybrid", fusion=fusion, alpha=0.7, candidates=2),
        limit=4,
    )

    sides = set()
    for result in response.results:
        keyword, vector = result.explain.keyword, result.explain.vector
        sides.add((keyword is not None, vector is not None))
        contributions = [side.contribution for side in (keyword, vector) if side is not None]
        assert None not in contributions
        assert sum(filter(None, contributions)) == pytest.approx(result.explain.fused_score)
        assert result.score == result.explain.fused_score
    assert sides == {(True, True), (True, False), (False, True)}
    assert response.results[0].chunk_key == "d.py#parse"
    scores = [result.score for result in response.results]
    assert scores == sorted(scores, reverse=True)


async def test_weighted_fusion_follows_alpha(engine: AsyncEngine, client: AsyncClient) -> None:
    await add_source(engine, PASSAGES)
    query = "retries yaml file"

    by_alpha = {
        alpha: await _get(client, query, fusion="weighted", alpha=alpha) for alpha in (0.0, 1.0)
    }

    keyword = _keys(await _get(client, query, mode="keyword"))
    vector = _keys(await _get(client, query, mode="vector"))
    assert _keys(by_alpha[0.0])[0] == keyword[0]
    assert _keys(by_alpha[1.0])[0] == vector[0]
    assert by_alpha[0.0]["alpha"] == 0.0


@pytest.mark.parametrize("mode", list(SearchMode))
@pytest.mark.parametrize("status", list(SourceStatus))
async def test_stored_chunks_are_searched_whatever_the_latest_ingestion_does(
    engine: AsyncEngine, client: AsyncClient, mode: SearchMode, status: SourceStatus
) -> None:
    source = await add_source(engine, [RETRY], status=status)

    for parameters in ({}, {"source": source.id}):
        body = await _get(client, "retry", mode=mode, **parameters)
        assert _keys(body) == [RETRY.key]


@pytest.mark.parametrize("mode", list(SearchMode))
async def test_source_filter(engine: AsyncEngine, client: AsyncClient, mode: SearchMode) -> None:
    await add_source(engine, PASSAGES, name="first")
    second = await add_source(engine, [RETRY], name="second")

    body = await _get(client, "retry", mode=mode, source=second.id)

    assert [result["source_name"] for result in body["results"]] == ["second"]
    assert (await _get(client, "retry", mode=mode, source=uuid.uuid4()))["results"] == []


@pytest.mark.parametrize("mode", list(SearchMode))
async def test_ties_break_by_chunk_key_then_source(engine: AsyncEngine, mode: SearchMode) -> None:
    # Byte order, which a linguistic database collation would not follow.
    passages = [Passage(key, "retry") for key in ("b", "a", "_", "B", "a~2")]
    sources = [await add_source(engine, passages, name=name) for name in ("x", "y")]
    source_ids = sorted(source.id for source in sources)
    expected = [(key, source_id) for key in ("B", "_", "a", "a~2", "b") for source_id in source_ids]

    for candidates in (10, 3):
        config = SearchConfig(mode=mode, candidates=candidates)
        response = await search(engine, HashEmbedder(), "retry", config)

        found = [(result.chunk_key, result.source_id) for result in response.results]
        assert found == expected[:candidates]


# Query syntax


@pytest.mark.parametrize(
    ("query", "keys"),
    [
        pytest.param('"exponential backoff"', {"a.py#retry"}, id="phrase"),
        pytest.param('"exponential backoffs" client', {"a.py#retry"}, id="phrase is required"),
        pytest.param('"backoff exponential"', set(), id="phrase order"),
        pytest.param("backoff -jitter", {"a.py#retry"}, id="exclusion"),
        pytest.param('retry -"retry policy"', {"a.py#retry"}, id="excluded phrase"),
        pytest.param('"retry policy" OR yaml', {"b.py#policy", "d.py#parse"}, id="alternatives"),
        pytest.param("yaml OR backoff -jitter", {"a.py#retry", "d.py#parse"}, id="local exclusion"),
        pytest.param('"the of" yaml', {"d.py#parse"}, id="phrase of stop words"),
        pytest.param("yaml -the", {"d.py#parse"}, id="excluded stop word"),
        pytest.param("the of and", set(), id="only stop words"),
        pytest.param("-jitter", set(), id="only an exclusion"),
        pytest.param("OR", set(), id="only an operator"),
    ],
)
async def test_keyword_syntax(
    engine: AsyncEngine, client: AsyncClient, query: str, keys: set[str]
) -> None:
    await add_source(engine, PASSAGES)

    assert set(_keys(await _get(client, query, mode="keyword"))) == keys


async def test_phrase_does_not_match_across_header_and_text(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    await add_source(
        engine,
        [
            Passage("across", "backoff value", "class Exponential"),
            Passage("in-header", "other", "exponential backoff"),
            Passage("in-text", "exponential backoff", "other"),
            Passage("identifier-across", "random value", "wait"),
        ],
    )

    body = await _get(client, '"exponential backoff"', mode="keyword")
    assert _keys(body) == ["in-header", "in-text"]
    assert _keys(await _get(client, "wait_random", mode="keyword")) == []
    body = await _get(client, 'value -"exponential backoff"', mode="keyword")
    assert _keys(body) == ["across", "identifier-across"]


@pytest.mark.parametrize("mode", ["vector", "hybrid"])
async def test_excluded_words_do_not_come_back_through_the_vector_side(
    engine: AsyncEngine, client: AsyncClient, mode: str
) -> None:
    await add_source(engine, PASSAGES)

    body = await _get(client, "exponential backoff -jitter", mode=mode)

    assert len(body["results"]) == 3
    assert "c.py#jitter" not in _keys(body)


@pytest.mark.parametrize("mode", ["vector", "hybrid"])
@pytest.mark.parametrize(
    ("query", "keys"),
    [
        pytest.param('"exponential backoff" client', {"a.py#retry"}, id="phrase"),
        pytest.param('"retry policy" OR "yaml file"', {"b.py#policy", "d.py#parse"}, id="either"),
        pytest.param(
            '"exponential backoff" OR -backoff',
            {"a.py#retry", "b.py#policy", "d.py#parse"},
            id="phrase or without a word",
        ),
        pytest.param(
            '"retry policy" -client OR yaml', {p.key for p in PASSAGES}, id="plain branch"
        ),
        pytest.param('"the of" yaml', {p.key for p in PASSAGES}, id="phrase of stop words"),
    ],
)
async def test_requirements_also_hold_for_vector_hits(
    engine: AsyncEngine, client: AsyncClient, mode: str, query: str, keys: set[str]
) -> None:
    await add_source(engine, PASSAGES)

    assert set(_keys(await _get(client, query, mode=mode))) == keys


async def test_hybrid_falls_back_to_vectors_when_there_are_only_stop_words(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    await add_source(engine, PASSAGES)

    body = await _get(client, "the of a")

    assert len(body["results"]) == len(PASSAGES)
    assert all(result["explain"]["keyword"] is None for result in body["results"])
    # Parsing the query found nothing to search for, so the stage did not run.
    assert body["timings_ms"]["keyword"] is None


async def test_nothing_is_explained_without_hits(client: AsyncClient) -> None:
    timings = (await _get(client, "retry"))["timings_ms"]

    assert timings["explain"] is None
    assert timings["keyword"] > 0


@pytest.mark.parametrize(
    "query",
    [
        "'; DROP TABLE chunk; -- retry",
        "retry' | 'x",
        "retry:* & !(yaml | 'b':A",
        "retry \\' \\\\ '' ' \\",
        "retry <-> <2> ) ( :B",
        "retry %s %(q)s $1 :q {0} /* */",
        "retry ' || (SELECT version()) || '",
        '"""retry" "',
    ],
)
async def test_hostile_input_is_only_text(
    engine: AsyncEngine, client: AsyncClient, query: str
) -> None:
    await add_source(engine, PASSAGES)

    for mode in SearchMode:
        body = await _get(client, query, mode=mode)
        assert body["query"] == query
        assert "a.py#retry" in _keys(body)


@pytest.mark.parametrize(
    "parameters",
    [
        {},
        {"q": ""},
        {"q": " \t"},
        {"q": "-"},
        {"q": '""'},
        {"q": "!! && (|)"},
        {"q": "x" * 501},
        {"q": "retry\0"},
        {"q": "retry", "k": 0},
        {"q": "retry", "k": 51},
        {"q": "retry", "alpha": "nan"},
        {"q": "retry", "alpha": 1.01},
        {"q": "retry", "mode": "fuzzy"},
        {"q": "retry", "fusion": "max"},
        {"q": "retry", "source": "repo"},
    ],
)
async def test_invalid_request(client: AsyncClient, parameters: dict[str, Any]) -> None:
    response = await client.get("/api/search", params=parameters)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_longest_query(engine: AsyncEngine, client: AsyncClient) -> None:
    await add_source(engine, PASSAGES)
    query = " ".join(f"w{n}" for n in range(200))[:493] + ' "retry'

    assert len(query) == 500
    assert set(_keys(await _get(client, query, mode="keyword"))) == {"a.py#retry", "b.py#policy"}


# Matched terms and spans


async def test_spans_are_utf16_offsets_of_the_words_that_matched(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    text = "\U0001f680 Retries \U0001f9d1‍\U0001f680 é: retry_policy, not a policy"
    await add_source(engine, [Passage("emoji", text)])

    body = await _get(client, 'retrying "retry policies" missing')

    explain = body["results"][0]["explain"]
    assert explain["matched_terms"] == ["retrying", "retry policies"]
    units = text.encode("utf-16-le")
    marked = [units[2 * a : 2 * b].decode("utf-16-le") for a, b in explain["matched_spans"]]
    assert marked == ["Retries", "retry_policy"]
    assert explain["matched_spans"][0] == [3, 10]


async def test_term_found_only_in_the_header_has_no_span(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    await add_source(engine, [Passage("key", "pass", "class Backoff")])

    explain = (await _get(client, "backoff", mode="keyword"))["results"][0]["explain"]

    assert (explain["matched_terms"], explain["matched_spans"]) == (["backoff"], [])


async def test_word_too_long_for_the_index_does_not_shift_spans(
    engine: AsyncEngine, client: AsyncClient
) -> None:
    # PostgreSQL indexes "policy" right after "retry" because it skips the word between them.
    await add_source(engine, [Passage("key", f"a retry {'x' * 2048} policy")])

    explain = (await _get(client, '"retry policy"', mode="keyword"))["results"][0]["explain"]

    assert explain["matched_terms"] == ["retry policy"]
    assert explain["matched_spans"] == [[2, 2 + len(f"retry {'x' * 2048} policy")]]


async def test_vector_hit_outside_the_keyword_candidates_still_names_its_terms(
    engine: AsyncEngine,
) -> None:
    await add_source(engine, [Passage("a", "retry retry retry"), Passage("b", "now retry")])

    response = await search(
        engine, HashEmbedder(), "now a retry", _config("hybrid", candidates=1), limit=2
    )

    by_key = {result.chunk_key: result.explain for result in response.results}
    assert by_key["a"].keyword is not None
    assert by_key["b"].keyword is None
    assert by_key["b"].matched_terms == ["retry"]
    assert by_key["b"].matched_spans == [(4, 9)]


# Failure and concurrency


async def test_only_keyword_mode_works_without_the_model(
    engine: AsyncEngine, app: FastAPI, client: AsyncClient
) -> None:
    await add_source(engine, PASSAGES)
    app.state.embedder = None

    assert _keys(await _get(client, "yaml", mode="keyword")) == ["d.py#parse"]
    for mode in ("vector", "hybrid"):
        response = await client.get("/api/search", params={"q": "yaml", "mode": mode})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "service_unavailable"


async def test_keyword_search_runs_while_the_query_is_embedded(engine: AsyncEngine) -> None:
    await add_source(engine, PASSAGES)
    keyword_done = threading.Event()

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _watch(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if "ts_rank_cd" in statement:
            keyword_done.set()

    class WaitingEmbedder(HashEmbedder):
        def embed_query(self, text: str) -> FloatArray:
            assert keyword_done.wait(timeout=10)
            return super().embed_query(text)

    response = await search(engine, WaitingEmbedder(), "retry", _config("hybrid"))

    assert response.results


async def test_single_connection_neither_deadlocks_nor_keeps_settings(database_url: str) -> None:
    engine = create_async_engine(database_url, pool_size=1, max_overflow=0, pool_timeout=5)
    try:
        await add_source(engine, PASSAGES)
        config = _config("hybrid", ef_search=77)

        async with search_connection(engine, config, 1.5) as connection:
            during = {row.name: row.setting for row in await connection.execute(_CHANGED_SETTINGS)}
        await search(engine, HashEmbedder(), "retry", config)
        async with engine.connect() as connection:
            after = (await connection.execute(_CHANGED_SETTINGS)).all()

        assert during["hnsw.ef_search"] == "77"
        assert during["statement_timeout"] == "1500"
        assert after == []
    finally:
        await engine.dispose()


def _reingest(database_url: str, old: Passage, new_text: str) -> None:
    """Replace a chunk as an ingestion does: a new row with the same key, in one transaction."""
    sync_engine = create_sync_engine(database_url)
    with sync_engine.begin() as connection:
        source_id = connection.scalar(
            text("DELETE FROM chunk WHERE chunk_key = :key RETURNING source_id"), {"key": old.key}
        )
        connection.execute(
            insert(Chunk).values(
                source_id=source_id,
                chunk_strategy="default",
                chunk_key=old.key,
                path="a.py",
                kind="function",
                start_line=1,
                end_line=1,
                text=new_text,
                embedding=HashEmbedder().embed_query(new_text),
            )
        )
        connection.execute(
            text("UPDATE source SET ingested_at = now() WHERE id = :id"), {"id": source_id}
        )
    sync_engine.dispose()


@pytest.mark.parametrize("new_text", ["yaml at last", "nothing of interest"])
async def test_reingestion_is_noticed_when_the_keyword_side_found_nothing(
    engine: AsyncEngine, database_url: str, new_text: str
) -> None:
    """No chunk is missing and none has two ids, so the rows alone do not give it away."""
    await add_source(engine, [RETRY])
    keyword_done = threading.Event()

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _watch(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if "ts_rank_cd" in statement:
            keyword_done.set()

    class ReingestingEmbedder(HashEmbedder):
        def embed_query(self, query: str) -> FloatArray:
            assert keyword_done.wait(timeout=10)
            _reingest(database_url, RETRY, new_text)
            return super().embed_query(query)

    response = await search(engine, ReingestingEmbedder(), "yaml", _config("hybrid"))

    (result,) = response.results
    assert result.text == new_text
    assert (result.explain.keyword is not None) == ("yaml" in new_text)
    assert result.explain.matched_terms == (["yaml"] if "yaml" in new_text else [])


async def test_reingestion_is_noticed_when_neither_side_found_anything(
    engine: AsyncEngine, database_url: str
) -> None:
    await add_source(engine, [RETRY])
    keyword_done = threading.Event()

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _watch(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        # The query holds for the new text only, and both sides have just read the old one. The
        # vector side looks again when it has too few candidates.
        if "<=>" in statement and not keyword_done.is_set():
            keyword_done.set()
            _reingest(database_url, RETRY, "some yaml here")

    response = await search(engine, HashEmbedder(), '"some yaml"', _config("hybrid"))

    (result,) = response.results
    assert result.text == "some yaml here"
    assert result.explain.keyword is not None


async def test_reingestion_between_the_sides_is_not_mixed(
    engine: AsyncEngine, database_url: str
) -> None:
    await add_source(engine, PASSAGES)
    keyword_done = threading.Event()

    @event.listens_for(engine.sync_engine, "after_cursor_execute")
    def _watch(_connection: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if "ts_rank_cd" in statement:
            keyword_done.set()

    class ReingestingEmbedder(HashEmbedder):
        def embed_query(self, query: str) -> FloatArray:
            assert keyword_done.wait(timeout=10)
            _reingest(database_url, RETRY, "load some yaml")
            return super().embed_query(query)

    response = await search(engine, ReingestingEmbedder(), "exponential", _config("hybrid"))

    by_key = {result.chunk_key: result for result in response.results}
    assert by_key[RETRY.key].text == "load some yaml"
    assert by_key[RETRY.key].explain.keyword is None
    assert by_key[JITTER.key].explain.keyword is not None
    assert by_key[JITTER.key].explain.matched_terms == ["exponential"]


@pytest.mark.parametrize("mode", list(SearchMode))
async def test_reingestion_before_the_explanation_is_not_mixed(
    engine: AsyncEngine, database_url: str, monkeypatch: pytest.MonkeyPatch, mode: SearchMode
) -> None:
    await add_source(engine, PASSAGES)
    reingested = False

    def fuse_and_reingest(*sides: Any, **options: Any) -> list[FusedHit]:
        nonlocal reingested
        hits = rrf_fuse(*sides, **options)
        if not reingested:
            reingested = True
            _reingest(database_url, RETRY, "no retry here, only yaml")
        return hits

    monkeypatch.setattr(service, "rrf_fuse", fuse_and_reingest)
    response = await search(engine, HashEmbedder(), "retry yaml", SearchConfig(mode=mode))

    by_key = {result.chunk_key: result for result in response.results}
    assert [result.rank for result in response.results] == list(range(1, len(by_key) + 1))
    assert by_key[RETRY.key].text == "no retry here, only yaml"
    assert by_key[RETRY.key].explain.matched_terms == ["retry", "yaml"]


# Work budget


@contextmanager
def _locked_chunks(database_url: str) -> Iterator[None]:
    """Make every statement that reads chunks wait."""
    sync_engine = create_sync_engine(database_url)
    with sync_engine.begin() as connection:
        connection.execute(text("LOCK TABLE chunk IN ACCESS EXCLUSIVE MODE"))
        yield
    sync_engine.dispose()


async def _running_statements(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        count: int = await connection.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND state LIKE 'active%' AND query LIKE '%chunk%' AND pid <> pg_backend_pid()"
            )
        )
        return count


@pytest.mark.parametrize("mode", list(SearchMode))
async def test_slow_statement_is_a_search_timeout(
    engine: AsyncEngine, app: FastAPI, client: AsyncClient, database_url: str, mode: SearchMode
) -> None:
    await add_source(engine, PASSAGES)
    app.state.settings.search_timeout_seconds = 0.3

    with _locked_chunks(database_url):
        async with asyncio.timeout(5):
            response = await client.get("/api/search", params={"q": "retry", "mode": mode})
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "search_timeout"
        assert await _running_statements(engine) == 0

    assert (await _get(client, "retry", mode=mode))["results"]


async def test_slow_inference_is_a_search_timeout(app: FastAPI, client: AsyncClient) -> None:
    release = threading.Event()

    class StuckEmbedder(HashEmbedder):
        def embed_query(self, query: str) -> FloatArray:
            release.wait(timeout=5)
            return super().embed_query(query)

    app.state.embedder = StuckEmbedder()
    app.state.settings.search_timeout_seconds = 0.3
    try:
        response = await client.get("/api/search", params={"q": "retry"})
    finally:
        release.set()

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "search_timeout"


async def test_concurrent_inferences_are_bounded(engine: AsyncEngine) -> None:
    lock = threading.Lock()
    running = 0
    most = 0

    class CountingEmbedder(HashEmbedder):
        def embed_query(self, query: str) -> FloatArray:
            nonlocal running, most
            with lock:
                running += 1
                most = max(most, running)
            time.sleep(0.05)
            with lock:
                running -= 1
            return super().embed_query(query)

    await asyncio.gather(
        *(search(engine, CountingEmbedder(), "retry", _config("vector")) for _ in range(8))
    )

    assert most == 2


async def test_cancelled_search_returns_clean_connections(database_url: str) -> None:
    engine = create_async_engine(database_url, pool_size=2, max_overflow=0, pool_timeout=5)
    try:
        await add_source(engine, PASSAGES)
        waiting = create_engine(database_url)
        with _locked_chunks(database_url):
            task = asyncio.create_task(search(engine, HashEmbedder(), "retry", _config("hybrid")))
            async with asyncio.timeout(5):
                # Nothing signals that a statement waits for a lock, so ask PostgreSQL.
                while await _running_statements(waiting) < 2:  # noqa: ASYNC110
                    await asyncio.sleep(0.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await _running_statements(waiting) == 0
        await waiting.dispose()

        pool = engine.pool
        assert isinstance(pool, AsyncAdaptedQueuePool)
        assert pool.checkedout() == 0
        async with engine.connect() as first, engine.connect() as second:
            for connection in (first, second):
                assert (await connection.execute(_CHANGED_SETTINGS)).all() == []
        assert (await search(engine, HashEmbedder(), "retry", _config("hybrid"))).results
    finally:
        await engine.dispose()
