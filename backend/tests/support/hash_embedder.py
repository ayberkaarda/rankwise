import hashlib
from collections.abc import Sequence

import numpy as np

from rankwise.embedding import FloatArray
from rankwise.embedding.artifacts import EMBEDDING_DIMENSIONS


class HashEmbedder:
    """Deterministic embedder for tests: the same text always gets the same unit vector.

    Texts sharing words get similar vectors, so nearest-neighbour queries are predictable.
    """

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        rows = np.zeros((len(texts), EMBEDDING_DIMENSIONS), dtype=np.float32)
        for row, text in zip(rows, texts, strict=True):
            for word in text.lower().split() or [""]:
                seed = int.from_bytes(hashlib.sha256(word.encode()).digest()[:8])
                row += np.random.default_rng(seed).standard_normal(EMBEDDING_DIMENSIONS)
            row /= np.linalg.norm(row)
        return rows

    def embed_query(self, text: str) -> FloatArray:
        vector: FloatArray = self.embed_documents([text])[0]
        return vector
