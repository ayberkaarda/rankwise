import numpy as np

from rankwise.embedding.artifacts import EMBEDDING_DIMENSIONS
from rankwise.embedding.base import Embedder


def check_inference(embedder: Embedder) -> None:
    """Embed a fixed query and raise ValueError unless the result is a usable unit vector."""
    vector = embedder.embed_query("retry with backoff")
    if vector.shape != (EMBEDDING_DIMENSIONS,):
        raise ValueError(f"unexpected embedding shape {vector.shape}")
    if not np.isfinite(vector).all():
        raise ValueError("embedding has components that are not finite")
    norm = float(np.linalg.norm(vector))
    if abs(norm - 1) > 1e-3:
        raise ValueError(f"embedding is not normalised, its length is {norm}")
