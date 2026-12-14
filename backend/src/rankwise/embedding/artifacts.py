"""Pinned embedding model files: download and verification.

Standard library only, and imports nothing from this package: the image build runs this file on its
own so that the model layer is rebuilt only when the pin changes.

    python -m rankwise.embedding.artifacts [directory]
"""

import hashlib
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MODEL_REPOSITORY = "BAAI/bge-small-en-v1.5"
MODEL_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
EMBEDDING_DIMENSIONS = 384

_DEFAULT_DIRECTORY = Path(".models/bge-small-en-v1.5")
_BLOCK_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Artifact:
    remote_path: str
    file_name: str
    sha256: str


MODEL = Artifact(
    remote_path="onnx/model.onnx",
    file_name="model.onnx",
    sha256="828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
)
TOKENIZER = Artifact(
    remote_path="tokenizer.json",
    file_name="tokenizer.json",
    sha256="d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
)
ARTIFACTS = (MODEL, TOKENIZER)


class ArtifactError(Exception):
    """A model file is missing or does not match its pinned checksum."""


def verify(directory: Path) -> None:
    for artifact in ARTIFACTS:
        path = directory / artifact.file_name
        if not path.is_file():
            raise ArtifactError(f"model file is missing: {path}")
        with path.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
        if actual != artifact.sha256:
            raise ArtifactError(f"checksum mismatch for {path}: got {actual}")


def download(directory: Path) -> None:
    """Fetch the pinned files, then verify them. Files already in place are kept."""
    directory.mkdir(parents=True, exist_ok=True)
    for artifact in ARTIFACTS:
        target = directory / artifact.file_name
        if target.exists():
            continue
        url = (
            f"https://huggingface.co/{MODEL_REPOSITORY}/resolve/{MODEL_REVISION}/"
            f"{artifact.remote_path}"
        )
        partial = target.with_suffix(target.suffix + ".part")
        with (
            urllib.request.urlopen(url, timeout=60) as response,
            partial.open("wb") as file,
        ):
            while block := response.read(_BLOCK_SIZE):
                file.write(block)
        partial.replace(target)
    verify(directory)


if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else _DEFAULT_DIRECTORY
    download(destination)
    print(f"{MODEL_REPOSITORY}@{MODEL_REVISION} ready in {destination}")
