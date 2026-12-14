"""The bundled demo corpus, ingested as one repository."""

import hashlib
import json
from pathlib import Path

from rankwise.ingest.git import SourceFile

DEMO_NAME = "resilience"
# Not https, so the API can never be asked for it.
DEMO_URI = f"bundled:{DEMO_NAME}"

_INDEXED_ROLES = frozenset({"source", "docs"})


def read_corpus(directory: Path) -> tuple[str, list[SourceFile]]:
    """Return a digest of the indexed files and the files, as the manifest lists them."""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256()
    files: list[SourceFile] = []
    for project in manifest["projects"]:
        for entry in project["files"]:
            if entry["role"] not in _INDEXED_ROLES:
                continue
            path: str = entry["path"]
            content = (directory / path).read_bytes()
            sha256 = hashlib.sha256(content).hexdigest()
            if sha256 != entry["sha256"]:
                raise ValueError(f"corpus file does not match the manifest: {path}")
            digest.update(f"{path}\0{sha256}\n".encode())
            files.append(SourceFile(path, content))
    return digest.hexdigest(), files
