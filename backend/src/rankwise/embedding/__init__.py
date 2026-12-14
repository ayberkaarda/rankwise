"""Local text embeddings."""

import os

from rankwise.embedding.base import Embedder, FloatArray

# ONNX Runtime reports usage to its vendor by default. It reads this once, when it is first
# imported, so it is set here, before any module of this package can import it.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

__all__ = ["Embedder", "FloatArray"]
