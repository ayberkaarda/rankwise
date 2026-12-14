"""Runs the real model. Fetch it once with `python -m rankwise.embedding.artifacts`."""

import numpy as np
import pytest

from rankwise.config import Settings
from rankwise.embedding import FloatArray
from rankwise.embedding.onnx import OnnxEmbedder


@pytest.fixture(scope="module")
def embedder() -> OnnxEmbedder:
    return OnnxEmbedder(Settings().embedding_model_dir)


def test_documents_are_unit_vectors(embedder: OnnxEmbedder) -> None:
    vectors = embedder.embed_documents(["short", "a longer text " * 400])

    assert vectors.shape == (2, 384)
    assert vectors.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)


def test_no_documents(embedder: OnnxEmbedder) -> None:
    assert embedder.embed_documents([]).shape == (0, 384)


def test_vectors_do_not_depend_on_batching(embedder: OnnxEmbedder) -> None:
    texts = [f"text number {n} " * (n % 7 + 1) for n in range(40)]

    together = embedder.embed_documents(texts)
    alone = np.concatenate([embedder.embed_documents([text]) for text in texts])

    np.testing.assert_allclose(together, alone, atol=1e-4)


def test_query_is_closest_to_the_document_that_answers_it(embedder: OnnxEmbedder) -> None:
    documents = embedder.embed_documents(
        [
            "Parse a YAML configuration file into a dictionary.",
            "Wait exponentially longer between attempts, with random jitter.",
            "Render the navigation bar with React.",
        ]
    )

    query = embedder.embed_query("retry with backoff")

    assert query.shape == (384,)
    assert int(np.argmax(documents @ query)) == 1


def test_only_queries_carry_the_instruction(embedder: OnnxEmbedder) -> None:
    text = "retry with backoff"
    prefix = "Represent this sentence for searching relevant passages: "

    query = embedder.embed_query(text)

    np.testing.assert_allclose(query, embedder.embed_documents([prefix + text])[0], atol=1e-5)
    assert not np.allclose(query, embedder.embed_documents([text])[0], atol=1e-2)


def test_batches_are_limited_by_tokens_and_keep_their_order(
    embedder: OnnxEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runtime never gives back the memory of its largest batch."""
    texts = ["backoff " * length for length in (600, 1, 600, 40, 600, 5, 600, 600, 600, 2, 80)]
    expected = np.stack([embedder.embed_documents([text])[0] for text in texts])
    cells: list[int] = []
    run = embedder._session.run

    class Spy:
        def run(self, names: list[str], feed: dict[str, FloatArray]) -> object:
            cells.append(feed["input_ids"].size)
            return run(names, feed)

    monkeypatch.setattr(embedder, "_session", Spy())

    vectors = embedder.embed_documents(texts)

    assert max(cells) <= 2048
    np.testing.assert_allclose(vectors, expected, atol=1e-4)
