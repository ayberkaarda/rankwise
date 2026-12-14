"""Validate the golden set against the bundled corpus.

Usage: python demo/golden/validate.py [--golden FILE] [--corpus DIR]

Needs the standard library and PyYAML only. Exits with status 1 if any check fails.
The checks are textual: they prove that a labelled symbol or heading occurs in its file,
not that a particular chunker emits exactly that key.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
CATEGORIES = ("identifier", "keyword", "paraphrase", "mixed", "docs")
LANGUAGES = {
    ".py": "python",
    ".ts": "typescript",
    ".go": "go",
    ".java": "java",
    ".md": "markdown",
}
ROLES = ("source", "docs", "license")
# Files in the corpus folder that are ours rather than upstream's.
OWN_FILES = {".gitattributes", "README.md", "manifest.json"}
QUERY_FIELDS = {"id", "query", "category", "relevant_chunk_keys"}
ID_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
CODE_KEY = re.compile(r"(?P<scope>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)(?:~(?P<nth>\d+))?")
PROSE_KEY = re.compile(r"(?P<slug>[\w-]+)#(?P<n>[1-9]\d*)")


class UniqueKeyLoader(yaml.SafeLoader):
    """Safe loader that rejects duplicate mapping keys instead of keeping the last one."""


def _unique_mapping(loader: UniqueKeyLoader, node: yaml.MappingNode) -> dict[Any, Any]:
    keys = [loader.construct_object(key, deep=True) for key, _ in node.value]
    repeated = [key for key, count in Counter(keys).items() if count > 1]
    if repeated:
        raise yaml.constructor.ConstructorError(
            None, None, f"duplicate mapping key(s): {repeated}", node.start_mark
        )
    return loader.construct_mapping(node, deep=True)


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def slugify(heading: str) -> str:
    """GitHub-style slug: drop markup and punctuation, lowercase, spaces become hyphens."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    text = re.sub(r"[^\w\s-]", "", text.strip().lower())
    return re.sub(r"\s", "-", text)


def heading_slugs(text: str) -> set[str]:
    """Slugs of all ATX headings outside fenced code blocks."""
    slugs: set[str] = set()
    fence: str | None = None
    for line in text.splitlines():
        marker = re.match(r"\s*(```+|~~~+)", line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = None
            continue
        heading = re.match(r"#{1,6}\s+(.+?)\s*#*$", line) if fence is None else None
        if heading:
            slugs.add(slugify(heading[1]))
    return slugs


def safe_path(value: Any) -> bool:
    """True for a relative POSIX path that stays inside the corpus."""
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        return False
    path = PurePosixPath(value)
    return not path.is_absolute() and ".." not in path.parts and str(path) == value


def check_manifest(corpus: Path, errors: list[str]) -> dict[str, dict[str, Any]]:
    """Check hashes and coverage; return manifest entries by path."""
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    entries: dict[str, dict[str, Any]] = {}
    for project in manifest["projects"]:
        name = project["name"]
        if not re.fullmatch(r"[0-9a-f]{40}", project["commit"]):
            errors.append(f"manifest: {name}: commit is not a full SHA")
        if not project["upstream"].startswith("https://") or not project["license"]:
            errors.append(f"manifest: {name}: upstream or license is missing")
        licenses = [f["path"] for f in project["files"] if f["role"] == "license"]
        if licenses != [project["license_file"]]:
            errors.append(f"manifest: {name}: license_file does not match the license entry")
        for entry in project["files"]:
            path = entry["path"]
            if not safe_path(path) or not path.startswith(f"{name}/"):
                errors.append(f"manifest: unsafe or misplaced path {path!r}")
                continue
            if path in entries:
                errors.append(f"manifest: {path} is listed twice")
            entries[path] = {**entry, "project": name}
            if entry["role"] not in ROLES:
                errors.append(f"manifest: {path}: unknown role {entry['role']!r}")
            expected = None if entry["role"] == "license" else LANGUAGES.get(Path(path).suffix)
            if entry["language"] != expected:
                errors.append(f"manifest: {path}: language should be {expected!r}")
            file = corpus / path
            if not file.is_file():
                errors.append(f"manifest: {path} does not exist")
                continue
            data = file.read_bytes()
            if len(data) != entry["bytes"]:
                errors.append(f"manifest: {path}: size {len(data)}, expected {entry['bytes']}")
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                errors.append(f"manifest: {path}: SHA-256 mismatch")
    on_disk = {p.relative_to(corpus).as_posix() for p in corpus.rglob("*") if p.is_file()}
    for path in sorted(on_disk - set(entries) - OWN_FILES):
        errors.append(f"corpus: {path} is not in the manifest")
    return entries


def check_key(
    key: Any, corpus: Path, entries: dict[str, dict[str, Any]], texts: dict[str, str]
) -> str | None:
    """Return a description of what is wrong with one chunk key, or None."""
    if not isinstance(key, str) or "#" not in key:
        return "is not a chunk key"
    path, _, rest = key.partition("#")
    if not safe_path(path):
        return "has an invalid path"
    if path not in entries or entries[path]["role"] == "license":
        return "points at a path that is not an indexable corpus file"
    if not (corpus / path).is_file():
        return "points at a missing file"
    if path not in texts:
        texts[path] = (corpus / path).read_text(encoding="utf-8")
    text = texts[path]
    if entries[path]["language"] == "markdown":
        match = PROSE_KEY.fullmatch(rest)
        if not match:
            return "is not of the form path#heading-slug#n"
        if match["slug"] not in heading_slugs(text):
            return f"names heading {match['slug']!r}, which is not in the file"
        return None
    match = CODE_KEY.fullmatch(rest)
    if not match:
        return "is not of the form path#Scope.symbol"
    nth = int(match["nth"]) if match["nth"] else 1
    if match["nth"] and nth < 2:
        return "has a duplicate suffix below ~2"
    *scope, symbol = match["scope"].split(".")
    for part in scope:
        if not re.search(rf"(?<![\w$]){re.escape(part)}(?![\w$])", text):
            return f"names scope {part!r}, which is not in the file"
    found = len(re.findall(rf"(?<![\w$]){re.escape(symbol)}(?![\w$])", text))
    if found < nth:
        return f"needs {nth} occurrence(s) of {symbol!r}, found {found}"
    return None


def check_golden(
    path: Path, corpus: Path, entries: dict[str, dict[str, Any]], errors: list[str]
) -> list[dict[str, Any]]:
    """Check the schema and every label; return the well-formed queries."""
    golden = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    if not isinstance(golden, dict) or set(golden) != {"name", "description", "queries"}:
        errors.append("golden: top level must have exactly name, description and queries")
        return []
    for field in ("name", "description"):
        if not isinstance(golden[field], str) or not golden[field].strip():
            errors.append(f"golden: {field} must be a non-empty string")
    if not isinstance(golden["queries"], list) or not golden["queries"]:
        errors.append("golden: queries must be a non-empty list")
        return []
    texts: dict[str, str] = {}
    valid: list[dict[str, Any]] = []
    for index, query in enumerate(golden["queries"]):
        if not isinstance(query, dict) or set(query) != QUERY_FIELDS:
            errors.append(f"golden: query #{index}: fields must be exactly {sorted(QUERY_FIELDS)}")
            continue
        where = f"golden: {query['id']}"
        before = len(errors)
        if not isinstance(query["id"], str) or not ID_PATTERN.fullmatch(query["id"]):
            errors.append(f"{where}: id must be kebab-case")
        if not isinstance(query["query"], str) or not query["query"].strip():
            errors.append(f"{where}: query must be a non-empty string")
        if query["category"] not in CATEGORIES:
            errors.append(f"{where}: unknown category {query['category']!r}")
        keys = query["relevant_chunk_keys"]
        if not isinstance(keys, list) or not keys:
            errors.append(f"{where}: relevant_chunk_keys must be a non-empty list")
            continue
        for key in keys:
            problem = check_key(key, corpus, entries, texts)
            if problem:
                errors.append(f"{where}: {key} {problem}")
        if len({str(key) for key in keys}) != len(keys):
            errors.append(f"{where}: relevant_chunk_keys has duplicates")
        if len(errors) == before:
            valid.append(query)
    for field in ("id", "query"):
        counts = Counter(str(q[field]).strip().lower() for q in valid)
        for value, count in counts.items():
            if count > 1:
                errors.append(f"golden: {field} {value!r} is used {count} times")
    return valid


def print_summary(
    corpus: Path, entries: dict[str, dict[str, Any]], queries: list[dict[str, Any]]
) -> None:
    files = Counter(e["language"] or "(license)" for e in entries.values())
    sizes: Counter[str] = Counter()
    for entry in entries.values():
        sizes[entry["language"] or "(license)"] += entry["bytes"]
    keys = [key for query in queries for key in query["relevant_chunk_keys"]]
    labels = Counter(entries[key.partition("#")[0]]["language"] for key in keys)
    print(f"corpus: {len(entries)} files, {sum(sizes.values()):,} bytes")
    for language in sorted(files):
        print(
            f"  {language:<11} {files[language]:>3} files {sizes[language]:>8,} bytes"
            f" {labels[language]:>4} labels"
        )
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    licenses: dict[str, list[str]] = {}
    for project in manifest["projects"]:
        licenses.setdefault(project["license"], []).append(project["name"])
    for name, projects in sorted(licenses.items()):
        print(f"  {name}: {', '.join(projects)}")
    print(f"golden: {len(queries)} queries, {len(keys)} labels, {len(set(keys))} distinct chunks")
    categories = Counter(query["category"] for query in queries)
    print("  " + ", ".join(f"{name} {categories[name]}" for name in CATEGORIES))


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate the golden set and the corpus.")
    parser.add_argument("--golden", type=Path, default=HERE / "resilience.yaml")
    parser.add_argument("--corpus", type=Path, default=HERE.parent / "corpus")
    args = parser.parse_args()
    errors: list[str] = []
    try:
        entries = check_manifest(args.corpus, errors)
        queries = check_golden(args.golden, args.corpus, entries, errors)
    except (OSError, ValueError, KeyError, TypeError, yaml.YAMLError) as error:
        print(f"FAILED: unreadable input: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    if errors:
        for message in errors:
            print(message, file=sys.stderr)
        print(f"FAILED: {len(errors)} problem(s)", file=sys.stderr)
        return 1
    print_summary(args.corpus, entries, queries)
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
