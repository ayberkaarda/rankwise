from collections.abc import Sequence
from pathlib import Path

import numpy as np
import onnxruntime
from tokenizers import Tokenizer

from rankwise.embedding import artifacts
from rankwise.embedding.base import FloatArray

# bge v1.5 is trained with this prefix on queries only; documents are embedded as they are.
_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
_MAX_TOKENS = 512
_BATCH_SIZE = 32


class OnnxEmbedder:
    """bge-small-en-v1.5 on the ONNX runtime CPU provider."""

    def __init__(self, model_dir: Path) -> None:
        artifacts.verify(model_dir)
        self._tokenizer = Tokenizer.from_file(str(model_dir / artifacts.TOKENIZER.file_name))
        self._tokenizer.enable_truncation(max_length=_MAX_TOKENS)
        self._tokenizer.enable_padding()
        self._session = onnxruntime.InferenceSession(
            str(model_dir / artifacts.MODEL.file_name), providers=["CPUExecutionProvider"]
        )

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.empty((0, artifacts.EMBEDDING_DIMENSIONS), dtype=np.float32)
        batches = [
            self._embed_batch(texts[start : start + _BATCH_SIZE])
            for start in range(0, len(texts), _BATCH_SIZE)
        ]
        return np.concatenate(batches)

    def embed_query(self, text: str) -> FloatArray:
        vector: FloatArray = self._embed_batch([_QUERY_INSTRUCTION + text])[0]
        return vector

    def _embed_batch(self, texts: Sequence[str]) -> FloatArray:
        encodings = self._tokenizer.encode_batch(list(texts))
        (hidden,) = self._session.run(
            ["last_hidden_state"],
            {
                "input_ids": np.array([e.ids for e in encodings], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encodings], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encodings], dtype=np.int64),
            },
        )
        # The model is trained with CLS pooling: the first token stands for the whole text.
        pooled = hidden[:, 0]
        normalised: FloatArray = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
        return normalised
