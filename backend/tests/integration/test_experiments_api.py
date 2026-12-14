import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

from rankwise.api.app import create_app
from rankwise.config import Settings
from rankwise.db.models import EvalQuery, Experiment, ExperimentQueryResult, ExperimentStatus
from rankwise.db.session import create_engine
from rankwise.evaluation.aggregate import QueryMeasurement, VariantMeasurements, aggregate
from rankwise.evaluation.sets import import_golden
from rankwise.evaluation.variants import DEFAULT_VARIANTS
from tests.support.api import AUTHORIZED
from tests.support.evaluation import GOLDEN, Lab
from tests.support.hash_embedder import HashEmbedder

RRF: dict[str, Any] = {
    "label": "RRF",
    "mode": "hybrid",
    "fusion": "rrf",
    "alpha": None,
    "rrf_k": 60,
    "candidates": 50,
    "ef_search": 100,
}
KEYWORD = RRF | {
    "label": "Keyword",
    "mode": "keyword",
    "fusion": None,
    "rrf_k": None,
    "ef_search": None,
}


@pytest.fixture
async def lab(database_url: str) -> AsyncIterator[Lab]:
    engine = create_engine(database_url)
    settings = Settings(database_url=database_url, max_unfinished_experiments=2)
    yield await Lab.create(settings, engine)
    await engine.dispose()


@pytest.fixture
async def client(lab: Lab) -> AsyncIterator[AsyncClient]:
    app = create_app(lab.settings, embedder=HashEmbedder())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app), base_url="http://localhost", headers=AUTHORIZED
        ) as client,
    ):
        yield client


def _body(lab: Lab, **changes: Any) -> dict[str, Any]:
    return {"name": "modes", "eval_set_id": str(lab.eval_set_id), "variants": [RRF]} | changes


async def test_eval_sets(client: AsyncClient, lab: Lab) -> None:
    summary = {
        "id": str(lab.eval_set_id),
        "name": "small",
        "description": "Six chunks",
        "query_count": 4,
    }
    assert (await client.get("/api/eval-sets")).json() == {"items": [summary]}

    detail = (await client.get(f"/api/eval-sets/{lab.eval_set_id}")).json()
    assert detail["queries"][1] == {
        "id": "kw-backoff",
        "query": "backoff",
        "category": "keyword",
        "relevant_chunk_keys": ["a.py#jitter", "a.py#retry"],
    }
    assert (detail["source_id"], detail["source_name"]) == (str(lab.source_id), "repo")
    assert {key: detail[key] for key in summary} == summary
    assert (await client.get(f"/api/eval-sets/{uuid.uuid4()}")).status_code == 404


async def test_experiment_from_submission_to_result(client: AsyncClient, lab: Lab) -> None:
    body = _body(lab, variants=[KEYWORD, RRF])
    response = await client.post("/api/experiments", json=body)
    assert (response.status_code, response.json()["status"]) == (202, "queued")
    url = f"/api/experiments/{response.json()['id']}"

    queued = (await client.get(url)).json()
    assert queued["progress"] == {"done": 0, "total": 0}
    assert queued["eval_set"] == {
        "id": str(lab.eval_set_id),
        "name": "small",
        "query_count": 4,
        "source_id": str(lab.source_id),
        "source_name": "repo",
    }
    assert (queued["per_query"], queued["by_category"], queued["provenance"]) == ([], [], None)
    assert queued["variants"][0] == {
        "label": "Keyword",
        "config": {key: value for key, value in KEYWORD.items() if key != "label"},
        "metrics": None,
        "latency_ms": None,
        "comparison": None,
    }

    await lab.work()

    done = (await client.get(url)).json()
    assert (done["status"], done["error"]) == ("done", None)
    assert done["progress"] == {"done": 48, "total": 48}
    assert [query["query_id"] for query in done["per_query"]] == [q.id for q in GOLDEN.queries]
    assert done["per_query"][3]["by_variant"]["Keyword"] == {
        "ndcg@10": 0,
        "recall@10": 0,
        "mrr@10": 0,
        "first_relevant_rank": None,
    }
    assert done["provenance"]["source"]["chunk_count"] == 6

    (listed,) = (await client.get("/api/experiments")).json()["items"]
    assert listed["variant_labels"] == ["Keyword", "RRF"]
    best = max(done["variants"], key=lambda variant: variant["metrics"]["ndcg@10"])
    assert listed["best"] == {"label": best["label"], "ndcg@10": best["metrics"]["ndcg@10"]}
    assert listed["eval_set_name"] == "small"


async def test_served_numbers_are_the_aggregate_of_the_stored_scores(
    client: AsyncClient, lab: Lab
) -> None:
    experiment_id = await lab.submit()
    await lab.work()
    served = (await client.get(f"/api/experiments/{experiment_id}")).json()

    async with lab.sessions() as session:
        rows = (await session.scalars(select(ExperimentQueryResult))).all()
        queries = {query.id: query for query in await session.scalars(select(EvalQuery))}
    expected = aggregate(
        [
            VariantMeasurements(
                variant.label,
                variant.mode.value,
                [
                    QueryMeasurement(
                        query_id=queries[row.eval_query_id].key,
                        category=queries[row.eval_query_id].category,
                        recall_at_5=row.recall_at_5,
                        recall_at_10=row.recall_at_10,
                        mrr_at_10=row.mrr_at_10,
                        ndcg_at_10=row.ndcg_at_10,
                        latencies_ms=tuple(row.latencies_ms),
                    )
                    for row in rows
                    if row.variant_label == variant.label
                ],
            )
            for variant in DEFAULT_VARIANTS
        ]
    )

    assert [
        (view["label"], view["metrics"], view["latency_ms"], view["comparison"])
        for view in served["variants"]
    ] == [(v.label, v.metrics, v.latency_ms, v.comparison) for v in expected.variants]
    assert served["by_category"] == [
        {"category": c.category, "query_count": c.query_count, "by_variant": c.by_variant}
        for c in expected.by_category
    ]


async def test_a_failed_experiment_shows_its_error_only(client: AsyncClient, lab: Lab) -> None:
    await lab.change_source(fingerprint=None)
    experiment_id = await lab.submit()
    await lab.work()

    view = (await client.get(f"/api/experiments/{experiment_id}")).json()
    assert view["status"] == "failed"
    assert "is not completely ingested" in view["error"]
    assert view["variants"][0]["metrics"] is None
    assert view["per_query"] == []
    assert (await client.get("/api/experiments")).json()["items"][0]["best"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"name": " "},
        {"name": "a\0b"},
        {"variants": []},
        {"variants": [RRF, RRF]},
        {"variants": [RRF, RRF | {"label": " RRF "}]},
        {"variants": [RRF | {"label": str(i)} for i in range(13)]},
        {"variants": [RRF | {"ef_search": 49}]},
        {"variants": [RRF | {"candidates": 5}]},
        {"surprise": 1},
    ],
)
async def test_invalid_experiments_are_refused(
    client: AsyncClient, lab: Lab, changes: dict[str, Any]
) -> None:
    response = await client.post("/api/experiments", json=_body(lab, **changes))

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert (await client.get("/api/experiments")).json() == {"items": []}


async def test_unknown_ids(client: AsyncClient, lab: Lab) -> None:
    body = _body(lab, eval_set_id=str(uuid.uuid4()))
    assert (await client.post("/api/experiments", json=body)).status_code == 404
    assert (await client.get(f"/api/experiments/{uuid.uuid4()}")).status_code == 404


async def test_an_old_version_of_a_set_takes_no_new_experiments(
    client: AsyncClient, lab: Lab
) -> None:
    async with lab.sessions.begin() as session:
        newer = await import_golden(session, replace(GOLDEN, description="new"), lab.source_id)

    response = await client.post("/api/experiments", json=_body(lab))

    assert response.status_code == 409
    items = (await client.get("/api/eval-sets")).json()["items"]
    assert [item["id"] for item in items] == [str(newer.id)]
    assert (await client.get(f"/api/eval-sets/{lab.eval_set_id}")).status_code == 200


async def test_the_queue_is_limited(client: AsyncClient, lab: Lab) -> None:
    statuses = [
        (await client.post("/api/experiments", json=_body(lab))).status_code for _ in range(3)
    ]
    assert statuses == [202, 202, 429]

    await lab.work()

    assert (await client.post("/api/experiments", json=_body(lab))).status_code == 202


async def test_a_large_body_is_refused(client: AsyncClient, lab: Lab) -> None:
    response = await client.post("/api/experiments", json=_body(lab, name="x" * 70_000))

    assert response.status_code == 413


async def test_a_single_query_has_no_interval(lab: Lab, client: AsyncClient) -> None:
    golden = replace(GOLDEN, name="single", queries=GOLDEN.queries[3:])
    async with lab.sessions.begin() as session:
        imported = await import_golden(session, golden, lab.source_id)
    body = _body(lab, eval_set_id=str(imported.id), variants=[KEYWORD, RRF])
    experiment_id = (await client.post("/api/experiments", json=body)).json()["id"]
    await lab.work()

    view = (await client.get(f"/api/experiments/{experiment_id}")).json()

    assert view["status"] == "done"
    delta = view["variants"][1]["metrics"]["ndcg@10"]
    assert view["variants"][1]["comparison"] == {
        "baseline": "Keyword",
        "metric": "ndcg@10",
        "delta": delta,
        "ci_low": None,
        "ci_high": None,
    }


async def test_the_list_names_the_best_variant_of_finished_experiments_only(
    lab: Lab, client: AsyncClient
) -> None:
    """Status and scores are read one after the other, and a run may end in between."""
    experiment_id = await lab.submit()
    await lab.work()
    async with lab.sessions.begin() as session:
        await session.execute(
            update(Experiment)
            .where(Experiment.id == experiment_id)
            .values(status=ExperimentStatus.RUNNING)
        )

    (listed,) = (await client.get("/api/experiments")).json()["items"]

    assert (listed["status"], listed["best"]) == ("running", None)
