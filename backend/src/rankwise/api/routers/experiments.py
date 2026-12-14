import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime
from http import HTTPStatus
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from rankwise.api.requests import Session, SmallBodyRoute
from rankwise.db.models import (
    EvalQuery,
    EvalSet,
    Experiment,
    ExperimentComparison,
    ExperimentQueryResult,
    ExperimentResult,
    ExperimentStatus,
    Metric,
    Source,
)
from rankwise.evaluation.metrics import mean
from rankwise.evaluation.queue import (
    EvalSetNotFoundError,
    EvalSetSupersededError,
    submit_experiment,
)
from rankwise.evaluation.variants import (
    MAX_VARIANTS,
    Title,
    Variant,
    VariantConfig,
    check_unique_labels,
)
from rankwise.ingest.queue import QueueFullError

router = APIRouter(prefix="/experiments", tags=["evaluation"], route_class=SmallBodyRoute)

_RETRY_AFTER_SECONDS = 60


class NewExperiment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Title
    eval_set_id: uuid.UUID
    variants: Annotated[
        list[Variant],
        Field(min_length=1, max_length=MAX_VARIANTS),
        AfterValidator(check_unique_labels),
    ]


class SubmittedExperiment(BaseModel):
    id: uuid.UUID
    status: ExperimentStatus


class Best(BaseModel):
    label: str
    ndcg_at_10: float = Field(serialization_alias="ndcg@10")


class ExperimentSummary(BaseModel):
    id: uuid.UUID
    name: str
    status: ExperimentStatus
    created_at: datetime
    eval_set_name: str
    variant_labels: list[str]
    best: Best | None


class ExperimentList(BaseModel):
    items: list[ExperimentSummary]


class ExperimentEvalSet(BaseModel):
    id: uuid.UUID
    name: str
    query_count: int
    source_id: uuid.UUID
    source_name: str


class Progress(BaseModel):
    """Searches, counting the quality pass and every timing pass."""

    done: int
    total: int


class Metrics(BaseModel):
    recall_at_5: float = Field(serialization_alias="recall@5")
    recall_at_10: float = Field(serialization_alias="recall@10")
    mrr_at_10: float = Field(serialization_alias="mrr@10")
    ndcg_at_10: float = Field(serialization_alias="ndcg@10")


class Latency(BaseModel):
    p50: float
    p95: float


class Comparison(BaseModel):
    """Mean difference to the best single mode with its paired bootstrap 95% interval.

    The intervals are per comparison. They are not adjusted for comparing several variants. With a
    single query there is no interval, and the difference does not show which variant is better.
    """

    baseline: str
    metric: Literal["ndcg@10"] = "ndcg@10"
    delta: float
    ci_low: float | None
    ci_high: float | None


class VariantView(BaseModel):
    label: str
    config: VariantConfig
    metrics: Metrics | None
    latency_ms: Latency | None
    comparison: Comparison | None


class QueryScores(BaseModel):
    ndcg_at_10: float = Field(serialization_alias="ndcg@10")
    recall_at_10: float = Field(serialization_alias="recall@10")
    mrr_at_10: float = Field(serialization_alias="mrr@10")
    first_relevant_rank: int | None


class QueryView(BaseModel):
    query_id: str
    query: str
    category: str
    by_variant: dict[str, QueryScores]


class CategoryScores(BaseModel):
    ndcg_at_10: float = Field(serialization_alias="ndcg@10")


class CategoryView(BaseModel):
    category: str
    query_count: int
    by_variant: dict[str, CategoryScores]


class ExperimentView(BaseModel):
    """Until the status is `done`, the measurements are null and the two lists empty."""

    id: uuid.UUID
    name: str
    status: ExperimentStatus
    error: str | None
    created_at: datetime
    eval_set: ExperimentEvalSet
    progress: Progress
    variants: list[VariantView]
    per_query: list[QueryView]
    by_category: list[CategoryView]
    provenance: Annotated[
        dict[str, Any] | None,
        Field(description="Source, model, settings, code and machine behind the numbers"),
    ]


@router.post("", status_code=HTTPStatus.ACCEPTED)
async def create_experiment(
    body: NewExperiment, request: Request, session: Session
) -> SubmittedExperiment:
    """Queue an experiment.

    A setting that the mode does not use is ignored, and one that is missing gets its default.
    Answers 429 while too many experiments are unfinished.
    """
    try:
        experiment_id = await submit_experiment(
            session,
            name=body.name,
            eval_set_id=body.eval_set_id,
            variants=body.variants,
            max_unfinished=request.app.state.settings.max_unfinished_experiments,
        )
    except EvalSetNotFoundError:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Evaluation set not found") from None
    except EvalSetSupersededError:
        raise HTTPException(
            HTTPStatus.CONFLICT, "A newer version of this evaluation set was loaded. Use that one"
        ) from None
    except QueueFullError:
        raise HTTPException(
            HTTPStatus.TOO_MANY_REQUESTS,
            "Too many experiments are waiting to run. Try again later",
            headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
        ) from None
    await session.commit()
    return SubmittedExperiment(id=experiment_id, status=ExperimentStatus.QUEUED)


@router.get("")
async def list_experiments(session: Session) -> ExperimentList:
    """List all experiments, newest first."""
    rows = (
        await session.execute(
            select(Experiment, EvalSet.name)
            .join(EvalSet, EvalSet.id == Experiment.eval_set_id)
            .order_by(Experiment.created_at.desc(), Experiment.id)
        )
    ).all()
    scores: dict[uuid.UUID, list[tuple[str, float]]] = defaultdict(list)
    for experiment_id, label, value in await session.execute(
        select(
            ExperimentResult.experiment_id, ExperimentResult.variant_label, ExperimentResult.value
        ).where(ExperimentResult.metric == Metric.NDCG)
    ):
        scores[experiment_id].append((label, value))
    return ExperimentList(
        items=[
            ExperimentSummary(
                id=experiment.id,
                name=experiment.name,
                status=experiment.status,
                created_at=experiment.created_at,
                eval_set_name=eval_set_name,
                variant_labels=[variant.label for variant in _variants(experiment)],
                # The scores were read later, so a run may have ended since the status was read.
                best=_best(scores[experiment.id])
                if experiment.status is ExperimentStatus.DONE
                else None,
            )
            for experiment, eval_set_name in rows
        ]
    )


def _best(scores: list[tuple[str, float]]) -> Best | None:
    if not scores:
        return None
    label, value = min(scores, key=lambda score: (-score[1], score[0]))
    return Best(label=label, ndcg_at_10=value)


def _variants(experiment: Experiment) -> list[Variant]:
    return [Variant.model_validate(variant) for variant in experiment.config["variants"]]


@router.get("/{experiment_id}")
async def get_experiment(experiment_id: uuid.UUID, session: Session) -> ExperimentView:
    query_count = (
        select(func.count())
        .where(EvalQuery.eval_set_id == EvalSet.id)
        .correlate(EvalSet)
        .scalar_subquery()
    )
    row = (
        await session.execute(
            select(Experiment, EvalSet, Source.name, query_count)
            .join(EvalSet, EvalSet.id == Experiment.eval_set_id)
            .join(Source, Source.id == EvalSet.source_id)
            .where(Experiment.id == experiment_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(HTTPStatus.NOT_FOUND, "Experiment not found")
    experiment, eval_set, source_name, count = row
    variants = _variants(experiment)
    # The status was read first, and results appear together with it. An experiment that ends in
    # between still shows as running, so it must not show results yet.
    done = experiment.status is ExperimentStatus.DONE
    queries = await _per_query(session, experiment_id, variants) if done else []
    return ExperimentView(
        id=experiment.id,
        name=experiment.name,
        status=experiment.status,
        error=experiment.error,
        created_at=experiment.created_at,
        eval_set=ExperimentEvalSet(
            id=eval_set.id,
            name=eval_set.name,
            query_count=count,
            source_id=eval_set.source_id,
            source_name=source_name,
        ),
        progress=Progress(done=experiment.progress_done, total=experiment.progress_total),
        variants=await _variant_views(session, experiment_id, variants, done=done),
        per_query=queries,
        by_category=_by_category(queries),
        provenance=experiment.provenance,
    )


async def _variant_views(
    session: AsyncSession, experiment_id: uuid.UUID, variants: Sequence[Variant], *, done: bool
) -> list[VariantView]:
    values: dict[tuple[str, Metric, int | None], float] = {}
    comparisons: dict[str, ExperimentComparison] = {}
    if done:
        results = await session.scalars(
            select(ExperimentResult).where(ExperimentResult.experiment_id == experiment_id)
        )
        values = {(row.variant_label, row.metric, row.k): row.value for row in results}
        stored = await session.scalars(
            select(ExperimentComparison).where(ExperimentComparison.experiment_id == experiment_id)
        )
        comparisons = {row.variant_label: row for row in stored}
    return [
        VariantView(
            label=variant.label,
            config=variant.config(),
            metrics=Metrics(
                recall_at_5=values[variant.label, Metric.RECALL, 5],
                recall_at_10=values[variant.label, Metric.RECALL, 10],
                mrr_at_10=values[variant.label, Metric.MRR, 10],
                ndcg_at_10=values[variant.label, Metric.NDCG, 10],
            )
            if done
            else None,
            latency_ms=Latency(
                p50=values[variant.label, Metric.LATENCY_P50_MS, None],
                p95=values[variant.label, Metric.LATENCY_P95_MS, None],
            )
            if done
            else None,
            comparison=_comparison(comparisons.get(variant.label)),
        )
        for variant in variants
    ]


def _comparison(stored: ExperimentComparison | None) -> Comparison | None:
    if stored is None:
        return None
    return Comparison(
        baseline=stored.baseline_label,
        delta=stored.delta,
        ci_low=stored.ci_low,
        ci_high=stored.ci_high,
    )


async def _per_query(
    session: AsyncSession, experiment_id: uuid.UUID, variants: Sequence[Variant]
) -> list[QueryView]:
    rows = await session.execute(
        select(EvalQuery, ExperimentQueryResult)
        .join(ExperimentQueryResult, ExperimentQueryResult.eval_query_id == EvalQuery.id)
        .where(ExperimentQueryResult.experiment_id == experiment_id)
        .order_by(EvalQuery.position)
    )
    views: dict[uuid.UUID, QueryView] = {}
    for query, result in rows:
        view = views.setdefault(
            query.id,
            QueryView(
                query_id=query.key, query=query.query, category=query.category, by_variant={}
            ),
        )
        view.by_variant[result.variant_label] = QueryScores(
            ndcg_at_10=result.ndcg_at_10,
            recall_at_10=result.recall_at_10,
            mrr_at_10=result.mrr_at_10,
            first_relevant_rank=result.first_relevant_rank,
        )
    for view in views.values():
        view.by_variant = {variant.label: view.by_variant[variant.label] for variant in variants}
    return list(views.values())


def _by_category(queries: Iterable[QueryView]) -> list[CategoryView]:
    categories: dict[str, list[QueryView]] = defaultdict(list)
    for query in queries:
        categories[query.category].append(query)
    return [
        CategoryView(
            category=category,
            query_count=len(members),
            by_variant={
                label: CategoryScores(
                    ndcg_at_10=mean(query.by_variant[label].ndcg_at_10 for query in members)
                )
                for label in members[0].by_variant
            },
        )
        for category, members in sorted(categories.items())
    ]
