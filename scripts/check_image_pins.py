"""Fails if an image from elsewhere is used without a digest, or without a readable tag next to it.

A tag can be moved to other content at any time, a digest cannot. Covers Dockerfiles, Compose files
and workflows. Standard library only. Usage: python scripts/check_image_pins.py [directory]
"""

import re
import sys
from collections.abc import Iterator
from pathlib import Path

PINNED = re.compile(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}")
FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*$", re.IGNORECASE)
COPY = re.compile(r"^\s*(?:COPY|ADD)\s.*?--from=(\S+)", re.IGNORECASE)
MOUNT = re.compile(r"--mount=\S*\bfrom=([^,\s]+)", re.IGNORECASE)
SYNTAX = re.compile(r"^#\s*syntax\s*=\s*(\S+)", re.IGNORECASE)
# `container: name` is the short form of a workflow, `docker://` an action that is an image.
YAML = re.compile(r"^\s*(?:-\s+)?(?:image|container):\s*[\"']?([^\s\"'#]+)")
ACTION = re.compile(r"^\s*(?:-\s+)?uses:\s*[\"']?docker://([^\s\"'#]+)")
# Built from this repository.
OWN = re.compile(r"rankwise-[\w-]+(?::\w+)?")


def dockerfile_images(text: str) -> Iterator[tuple[int, str]]:
    # A continued line counts as one, so that no option hides on the next.
    stages: set[str] = set()
    number = 1
    for line in re.sub(r"\\\r?\n", lambda match: "\0", text).split("\n"):
        start, number = number, number + 1 + line.count("\0")
        line = line.replace("\0", " ")
        names = [pattern.search(line) for pattern in (FROM, COPY, MOUNT, SYNTAX)]
        for match in names:
            if match and match[1] not in stages | {"scratch"} and not match[1].isdigit():
                yield start, match[1]
        if names[0] and names[0][2]:
            stages.add(names[0][2])


def yaml_images(text: str) -> Iterator[tuple[int, str]]:
    for number, line in enumerate(text.splitlines(), start=1):
        match = YAML.match(line) or ACTION.match(line)
        if match and not OWN.fullmatch(match[1]):
            yield number, match[1]


def images(root: Path) -> Iterator[tuple[Path, int, str]]:
    for path in sorted([*root.glob("deploy/**/*"), *root.glob(".github/**/*")]):
        if not path.is_file():
            continue
        if "Dockerfile" in path.name:
            find = dockerfile_images
        elif path.suffix in (".yml", ".yaml"):
            find = yaml_images
        else:
            continue
        for number, image in find(path.read_text(encoding="utf-8")):
            yield path.relative_to(root), number, image


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parents[1]
    found = list(images(root))
    loose = [item for item in found if not PINNED.fullmatch(item[2])]
    for path, number, image in loose:
        print(f"{path.as_posix()}:{number}: {image} needs a tag and a digest, name:tag@sha256:...")
    print(f"{len(found)} images from elsewhere, {len(loose)} not pinned")
    return 1 if loose or not found else 0


if __name__ == "__main__":
    sys.exit(main())
