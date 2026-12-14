from collections.abc import Sequence
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

type FloatArray = NDArray[np.float32]


class Embedder(Protocol):
    """Turns text into L2-normalised vectors of `EMBEDDING_DIMENSIONS` components.

    Both methods block on the CPU: call them from a worker thread in async code.
    """

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        """Return one row per text, shape (n, dimensions)."""
        ...

    def embed_query(self, text: str) -> FloatArray:
        """Return one vector, shape (dimensions,)."""
        ...
