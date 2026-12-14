"""Load the golden-set schema from bounded, alias-free YAML."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import yaml

MAX_FILE_BYTES = 256 * 1024
MAX_QUERIES = 1_000
MAX_TEXT_LENGTH = 4_096

_MAX_YAML_DEPTH = 16
_YAML_TAG = "tag:yaml.org,2002:"
_SET_FIELDS = {"name", "description", "queries"}
_QUERY_FIELDS = {"id", "query", "category", "relevant_chunk_keys"}
_CATEGORIES = {"identifier", "keyword", "paraphrase", "mixed", "docs"}
_ID_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class GoldenSetError(ValueError):
    """The YAML document is unsafe, malformed, or outside the golden-set schema."""


@dataclass(frozen=True, slots=True)
class GoldenQuery:
    id: str
    query: str
    category: str
    relevant_chunk_keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GoldenSet:
    name: str
    description: str
    queries: tuple[GoldenQuery, ...]


def load_golden(text: str) -> GoldenSet:
    """Load one golden set, retaining the query and chunk-key order in the document."""
    root = "golden set"
    fields = _fields(_mapping(_compose(text), root), _SET_FIELDS, root)
    name = _text(fields["name"], "name", root)
    description = _text(fields["description"], "description", root)
    items = _sequence(fields["queries"], "queries", root)
    if len(items) > MAX_QUERIES:
        raise GoldenSetError(f"{root}: queries exceeds the limit of {MAX_QUERIES} queries")

    queries: list[GoldenQuery] = []
    ids: set[str] = set()
    texts: dict[str, str] = {}
    for index, item in enumerate(items, start=1):
        query = _load_query(item, index)
        if query.id in ids:
            raise GoldenSetError(f"query #{index} ({query.id!r}): duplicate id")
        normalized = query.query.strip().lower()
        if normalized in texts:
            raise GoldenSetError(
                f"query {query.id!r}: duplicate query text also used by {texts[normalized]!r}"
            )
        ids.add(query.id)
        texts[normalized] = query.id
        queries.append(query)
    return GoldenSet(name, description, tuple(queries))


def _compose(text: str) -> object:
    size_error = f"golden set: YAML exceeds the file size limit of {MAX_FILE_BYTES} bytes"
    if len(text) > MAX_FILE_BYTES:
        raise GoldenSetError(size_error)
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise GoldenSetError("golden set: YAML must be valid UTF-8 text") from error
    if size > MAX_FILE_BYTES:
        raise GoldenSetError(size_error)

    # The event stream sees aliases and excessive nesting before composition can resolve them.
    try:
        depth = 0
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.AliasEvent):
                raise GoldenSetError(f"golden set: YAML alias *{event.anchor} is not allowed")
            if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                depth += 1
                if depth > _MAX_YAML_DEPTH:
                    raise GoldenSetError("golden set: YAML nesting is too deep")
            elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                depth -= 1
        # Work with YAML nodes so duplicate fields remain visible and no tags are constructed.
        node: object = yaml.compose(text, Loader=yaml.SafeLoader)
        return node
    except yaml.YAMLError as error:
        raise GoldenSetError(f"golden set: invalid YAML: {error}") from error


def _load_query(node: object, index: int) -> GoldenQuery:
    where = f"query #{index}"
    pairs = _mapping(node, where)
    for key, value in pairs:
        if _string_value(key) == "id":
            if (query_id := _string_value(value)) and query_id.strip():
                where = f"query {query_id[:80]!r} (#{index})"
            break

    fields = _fields(pairs, _QUERY_FIELDS, where)
    query_id = _text(fields["id"], "id", where)
    if not _ID_PATTERN.fullmatch(query_id):
        raise GoldenSetError(f"{where}: id must be kebab-case")
    query = _text(fields["query"], "query", where)
    category = _text(fields["category"], "category", where)
    if category not in _CATEGORIES:
        raise GoldenSetError(f"{where}: unknown category {category!r}")

    items = _sequence(fields["relevant_chunk_keys"], "relevant_chunk_keys", where)
    keys: dict[str, None] = {}
    for position, item in enumerate(items, start=1):
        key_text = _text(item, f"relevant_chunk_keys item #{position}", where)
        if key_text in keys:
            raise GoldenSetError(f"{where}: duplicate relevant_chunk_keys entry {key_text!r}")
        keys[key_text] = None
    return GoldenQuery(query_id, query, category, tuple(keys))


def _mapping(node: object, where: str) -> Sequence[tuple[object, object]]:
    yaml_node: Any = node
    if not isinstance(yaml_node, yaml.MappingNode) or yaml_node.tag != _YAML_TAG + "map":
        raise GoldenSetError(f"{where}: expected a mapping")
    pairs: Sequence[tuple[object, object]] = yaml_node.value
    return pairs


def _fields(
    pairs: Sequence[tuple[object, object]], expected: set[str], where: str
) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        name = _text(key, "field name", where)
        if name not in expected:
            raise GoldenSetError(f"{where}: unknown field {name!r}")
        if name in fields:
            raise GoldenSetError(f"{where}: duplicate field {name!r}")
        fields[name] = value
    if missing := expected.difference(fields):
        names = ", ".join(repr(name) for name in sorted(missing))
        raise GoldenSetError(f"{where}: missing field(s) {names}")
    return fields


def _sequence(node: object, field: str, where: str) -> Sequence[object]:
    yaml_node: Any = node
    if not isinstance(yaml_node, yaml.SequenceNode) or yaml_node.tag != _YAML_TAG + "seq":
        raise GoldenSetError(f"{where}: {field} must be a list")
    items: Sequence[object] = yaml_node.value
    if not items:
        raise GoldenSetError(f"{where}: {field} must not be empty")
    return items


def _string_value(node: object) -> str | None:
    yaml_node: Any = node
    if isinstance(yaml_node, yaml.ScalarNode) and yaml_node.tag == _YAML_TAG + "str":
        value: str = yaml_node.value
        return value
    return None


def _text(node: object, field: str, where: str) -> str:
    value = _string_value(node)
    if value is None:
        raise GoldenSetError(f"{where}: {field} must be a string")
    if not value.strip():
        raise GoldenSetError(f"{where}: {field} must not be blank")
    if len(value) > MAX_TEXT_LENGTH:
        raise GoldenSetError(f"{where}: {field} exceeds the limit of {MAX_TEXT_LENGTH} characters")
    # Escapes in a quoted YAML string can spell both, and PostgreSQL can store neither.
    if any(char == "\0" or "\ud800" <= char <= "\udfff" for char in value):
        raise GoldenSetError(f"{where}: {field} contains a character that cannot be stored")
    return value
