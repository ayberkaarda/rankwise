"""Curated queries against the real embedding model. The first result must be the right one."""

import pytest

from rankwise.config import Settings
from rankwise.db.session import create_engine
from rankwise.embedding.onnx import OnnxEmbedder
from rankwise.search.models import SearchConfig
from rankwise.search.service import search
from tests.support.corpus import Passage, add_source

PASSAGES = [
    Passage(
        "retry.go#WithJitter",
        "func WithJitter(d time.Duration, next Backoff) Backoff {\n"
        "\treturn func() time.Duration { return next() + rand(d) }\n}",
        "retry.go: adds random jitter to a backoff",
    ),
    Passage(
        "breaker.py#CircuitBreaker.open",
        "def open(self):\n    self.state = State.OPEN\n    self.opened_at = now()",
        "breaker.py: class CircuitBreaker, stop calling a failing service",
    ),
    Passage(
        "limiter.ts#TokenBucket.take",
        "take(n: number): boolean {\n  this.refill();\n  return this.tokens >= n;\n}",
        "limiter.ts: class TokenBucket, rate limiting of requests",
    ),
    Passage(
        "README.md#installation#1",
        "## Installation\n\nAdd the package to your project with pip.",
        "README.md: Installation",
    ),
]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("WithJitter", "retry.go#WithJitter"),
        ("randomise the wait between attempts", "retry.go#WithJitter"),
        ("stop calling a failing service", "breaker.py#CircuitBreaker.open"),
        ("limit how many requests a client may send", "limiter.ts#TokenBucket.take"),
        ("how do I install the package", "README.md#installation#1"),
    ],
)
async def test_expected_first_result(database_url: str, query: str, expected: str) -> None:
    embedder = OnnxEmbedder(Settings().embedding_model_dir)
    engine = create_engine(database_url)
    try:
        await add_source(engine, PASSAGES, embedder=embedder)

        response = await search(engine, embedder, query, SearchConfig())
    finally:
        await engine.dispose()

    assert response.results[0].chunk_key == expected
