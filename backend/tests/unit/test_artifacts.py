import hashlib
from pathlib import Path

import pytest

from rankwise.embedding import artifacts


@pytest.fixture
def model_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    content = b"model"
    artifact = artifacts.Artifact("model.bin", "model.bin", hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(artifacts, "ARTIFACTS", (artifact,))
    (tmp_path / "model.bin").write_bytes(content)
    return tmp_path


def test_verify_accepts_the_pinned_content(model_dir: Path) -> None:
    artifacts.verify(model_dir)


def test_verify_rejects_changed_content(model_dir: Path) -> None:
    (model_dir / "model.bin").write_bytes(b"tampered")

    with pytest.raises(artifacts.ArtifactError, match="checksum mismatch"):
        artifacts.verify(model_dir)


def test_verify_rejects_a_missing_file(model_dir: Path) -> None:
    (model_dir / "model.bin").unlink()

    with pytest.raises(artifacts.ArtifactError, match="missing"):
        artifacts.verify(model_dir)
