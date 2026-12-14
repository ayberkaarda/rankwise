from collections.abc import Iterator, Sequence
from pathlib import Path

import numpy as np
import onnxruntime
from tokenizers import Tokenizer

from rankwise.embedding import artifacts
from rankwise.embedding.base import FloatArray

# bge v1.5 is trained with this prefix on queries only; documents are embedded as they are.
_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "
_MAX_TOKENS = 512
# Texts times the length of the longest. Attention needs memory for the square of the length, and
# the runtime keeps the memory of its largest batch for good. On the demo corpus, batches of 32
# texts of any length peaked at 1.6 GB and this limit at 0.5 GB, without being slower.
_MAX_BATCH_TOKENS = 4 * _MAX_TOKENS
# How many texts are sorted by length together.
_WINDOW = 256


class OnnxEmbedder:
    """bge-small-en-v1.5 on the ONNX runtime CPU provider."""

    def __init__(self, model_dir: Path) -> None:
        artifacts.verify(model_dir)
        self._tokenizer = Tokenizer.from_file(str(model_dir / artifacts.TOKENIZER.file_name))
        self._tokenizer.enable_truncation(max_length=_MAX_TOKENS)
        self._session = onnxruntime.InferenceSession(
            str(model_dir / artifacts.MODEL.file_name), providers=["CPUExecutionProvider"]
        )

    def embed_documents(self, texts: Sequence[str]) -> FloatArray:
        if not texts:
            return np.empty((0, artifacts.EMBEDDING_DIMENSIONS), dtype=np.float32)
        vectors = np.empty((len(texts), artifacts.EMBEDDING_DIMENSIONS), dtype=np.float32)
        for start in range(0, len(texts), _WINDOW):
            encodings = self._tokenizer.encode_batch(list(texts[start : start + _WINDOW]))
            tokens = [encoding.ids for encoding in encodings]
            for batch in _batches([len(ids) for ids in tokens]):
                rows = [start + index for index in batch]
                vectors[rows] = self._embed_tokens([tokens[index] for index in batch])
        return vectors

    def embed_query(self, text: str) -> FloatArray:
        encoding = self._tokenizer.encode(_QUERY_INSTRUCTION + text)
        vector: FloatArray = self._embed_tokens([encoding.ids])[0]
        return vector

    def _embed_tokens(self, texts: Sequence[Sequence[int]]) -> FloatArray:
        shape = (len(texts), max(len(ids) for ids in texts))
        input_ids = np.zeros(shape, dtype=np.int64)
        attention_mask = np.zeros(shape, dtype=np.int64)
        for row, ids in enumerate(texts):
            input_ids[row, : len(ids)] = ids
            attention_mask[row, : len(ids)] = 1
        (hidden,) = self._session.run(
            ["last_hidden_state"],
            {
                "input_ids": input_ids,
                "attention_mask": attention_mask,
                "token_type_ids": np.zeros(shape, dtype=np.int64),
            },
        )
        # The model is trained with CLS pooling: the first token stands for the whole text.
        pooled = hidden[:, 0]
        normalised: FloatArray = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
        return normalised


def _batches(lengths: Sequence[int]) -> Iterator[list[int]]:
    """Group the indices of texts of similar length, so that little of a batch is padding."""
    batch: list[int] = []
    for index in sorted(range(len(lengths)), key=lengths.__getitem__):
        # Lengths ascend, so this one is the longest of its batch.
        if batch and (len(batch) + 1) * lengths[index] > _MAX_BATCH_TOKENS:
            yield batch
            batch = []
        batch.append(index)
    if batch:
        yield batch
