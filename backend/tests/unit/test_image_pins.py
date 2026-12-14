import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[3]
SCRIPT = ROOT / "scripts" / "check_image_pins.py"
PIN = "@sha256:" + "a" * 64


def _check(root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), str(root)], capture_output=True, text=True, check=False
    )


def _project(root: Path, name: str, content: str) -> Path:
    file = root / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content, encoding="utf-8")
    return root


def test_this_repository_pins_every_image() -> None:
    result = _check(ROOT)

    assert result.returncode == 0, result.stdout
    # Every stage from elsewhere, the Compose services and the database of the workflow.
    assert int(result.stdout.split()[0]) >= 12


@pytest.mark.parametrize(
    ("name", "content", "line"),
    [
        ("deploy/Dockerfile", "FROM python:3.12\n", 1),
        ("deploy/a/web.Dockerfile", f"FROM a:1{PIN} AS one\nFROM b:1 AS two\nFROM one\n", 2),
        ("deploy/Dockerfile", f"FROM --platform=linux/amd64 a{PIN}\n", 1),
        ("deploy/Dockerfile", f"FROM a:1{PIN}\nCOPY --from=busybox:1 /a /b\n", 2),
        ("deploy/Dockerfile", f"FROM a:1{PIN}\nCOPY --chown=1 \\\n  --from=busybox:1 /a /b\n", 2),
        ("deploy/Dockerfile", f"FROM a:1{PIN}\nRUN --mount=type=bind,from=b:1,target=/x ls\n", 2),
        ("deploy/Dockerfile", f"# syntax=docker/dockerfile:1\nFROM a:1{PIN}\n", 1),
        ("deploy/docker-compose.yml", "services:\n  a:\n    image: grafana/grafana:13\n", 3),
        (".github/workflows/ci.yml", "services:\n  db:\n    image: 'postgres:16'\n", 3),
        (".github/workflows/ci.yml", "    container: node:24\n", 1),
        (".github/workflows/ci.yml", "      - uses: docker://alpine:3\n", 1),
    ],
)
def test_an_image_without_a_digest_is_found(
    tmp_path: Path, name: str, content: str, line: int
) -> None:
    result = _check(_project(tmp_path, name, content))

    assert result.returncode == 1
    assert f"{name}:{line}: " in result.stdout
    assert result.stdout.strip().endswith("1 not pinned")


def test_stages_and_images_of_this_project_need_none(tmp_path: Path) -> None:
    _project(
        tmp_path,
        "deploy/Dockerfile",
        f"FROM ghcr.io/a/b:1.2-x{PIN} AS build\nFROM scratch\nCOPY --from=build /a /b\n"
        "COPY --from=0 /a /b\n",
    )
    _project(tmp_path, "deploy/docker-compose.yml", "    image: rankwise-api\n")

    result = _check(tmp_path)

    assert (result.returncode, result.stdout) == (0, "1 images from elsewhere, 0 not pinned\n")


def test_finding_nothing_is_a_failure(tmp_path: Path) -> None:
    """Otherwise the check would pass for ever after the files have moved."""
    assert _check(tmp_path).returncode == 1
