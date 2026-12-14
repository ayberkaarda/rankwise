"""Split source code into one chunk per function, method and type.

Keys follow demo/golden/README.md: `path#Scope.symbol`, where the scope is the chain of enclosing
types and later definitions with the same key get `~2`, `~3` in source order. Functions nested in a
function, variables, constants and type aliases have no key and therefore no chunk.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from typing import Literal

import tree_sitter_go
import tree_sitter_java
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser, Query, QueryCursor

from rankwise.ingest.chunk import ChunkDraft

# Deeper types are ignored. Enclosing types can repeat the text of nested ones, so unlimited
# nesting would let a small file grow without bound.
_MAX_SCOPE_DEPTH = 16
_MAX_SIGNATURE_CHARS = 400


class CodeSyntaxError(Exception):
    """The file has syntax errors, so its symbols cannot be trusted."""


@dataclass(frozen=True, slots=True)
class _Symbol:
    """What a syntax node defines. `body` is where the signature ends."""

    name: str
    is_type: bool = False
    body: Node | None = None
    receiver: str | None = None


@dataclass(frozen=True, slots=True)
class _Grammar:
    language: Language
    # Nodes searched for definitions, without adding to the scope.
    containers: frozenset[str]
    # Nodes that belong to the definition they hold, such as `export` or a decorator list.
    wrappers: frozenset[str]
    # Comments, decorators and annotations: kept in the text, left out of the signature.
    annotations: str


@dataclass(slots=True)
class _Definition:
    symbol: _Symbol
    scope: tuple[str, ...]
    node: Node
    anchor: Node
    parent: "_Definition | None"
    start_row: int = 0
    end_row: int = 0
    first_method_row: int | None = field(default=None)


_PYTHON = _Grammar(
    language=Language(tree_sitter_python.language()),
    containers=frozenset(
        {
            "module",
            "block",
            "if_statement",
            "elif_clause",
            "else_clause",
            "try_statement",
            "except_clause",
            "except_group_clause",
            "finally_clause",
            "with_statement",
            "for_statement",
            "while_statement",
            "match_statement",
            "case_clause",
        }
    ),
    wrappers=frozenset({"decorated_definition"}),
    annotations="[(comment) (decorator)] @a",
)
_TYPESCRIPT_CONTAINERS = frozenset(
    {"program", "class_body", "interface_body", "internal_module", "module", "statement_block"}
)
_TYPESCRIPT_WRAPPERS = frozenset(
    {"export_statement", "ambient_declaration", "expression_statement", "lexical_declaration"}
)
_TYPESCRIPT = _Grammar(
    language=Language(tree_sitter_typescript.language_typescript()),
    containers=_TYPESCRIPT_CONTAINERS,
    wrappers=_TYPESCRIPT_WRAPPERS,
    annotations="[(comment) (decorator)] @a",
)
_TSX = _Grammar(
    language=Language(tree_sitter_typescript.language_tsx()),
    containers=_TYPESCRIPT_CONTAINERS,
    wrappers=_TYPESCRIPT_WRAPPERS,
    annotations="[(comment) (decorator)] @a",
)
_GO = _Grammar(
    language=Language(tree_sitter_go.language()),
    containers=frozenset({"source_file", "interface_type"}),
    wrappers=frozenset({"type_declaration"}),
    annotations="(comment) @a",
)
_JAVA = _Grammar(
    language=Language(tree_sitter_java.language()),
    containers=frozenset(
        {
            "program",
            "class_body",
            "interface_body",
            "enum_body",
            "enum_body_declarations",
            "annotation_type_body",
        }
    ),
    wrappers=frozenset(),
    annotations="[(line_comment) (block_comment) (marker_annotation) (annotation)] @a",
)

_GRAMMARS = {"python": _PYTHON, "typescript": _TYPESCRIPT, "tsx": _TSX, "go": _GO, "java": _JAVA}

type Dialect = Literal["python", "typescript", "tsx", "go", "java"]


def _text(node: Node) -> str:
    return (node.text or b"").decode()


def _python_symbol(node: Node) -> _Symbol | None:
    if node.type not in ("function_definition", "class_definition"):
        return None
    name = node.child_by_field_name("name")
    if name is None:
        return None
    return _Symbol(
        _text(name),
        is_type=node.type == "class_definition",
        body=node.child_by_field_name("body"),
    )


_TYPESCRIPT_TYPES = frozenset(
    {
        "class_declaration",
        "abstract_class_declaration",
        "interface_declaration",
        "enum_declaration",
    }
)
_TYPESCRIPT_FUNCTIONS = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "function_signature",
        "method_definition",
        "method_signature",
        "abstract_method_signature",
    }
)
_TYPESCRIPT_FUNCTION_VALUES = frozenset(
    {"arrow_function", "function_expression", "generator_function"}
)


def _typescript_symbol(node: Node) -> _Symbol | None:
    name = node.child_by_field_name("name")
    body = node.child_by_field_name("body")
    if name is not None and node.type in _TYPESCRIPT_TYPES:
        return _Symbol(_text(name), is_type=True, body=body)
    if name is not None and node.type in _TYPESCRIPT_FUNCTIONS:
        return _Symbol(_text(name).strip("'\""), body=body)
    if name is not None and node.type in ("variable_declarator", "public_field_definition"):
        # `const f = () => {}` at the top level, or the same as a class member.
        value = node.child_by_field_name("value")
        if value is None or value.type not in _TYPESCRIPT_FUNCTION_VALUES:
            return None
        if node.type == "variable_declarator" and not _is_const(node.parent):
            return None
        return _Symbol(_text(name), body=value.child_by_field_name("body"))
    if node.parent is not None and node.parent.type == "export_statement":
        # Only an `export default` can hold one of these directly.
        if node.type == "class":
            return _Symbol(_text(name) if name else "default", is_type=True, body=body)
        if node.type in _TYPESCRIPT_FUNCTION_VALUES:
            return _Symbol(_text(name) if name else "default", body=body)
    return None


def _is_const(declaration: Node | None) -> bool:
    kind = declaration.child_by_field_name("kind") if declaration is not None else None
    return kind is not None and kind.type == "const"


def _go_symbol(node: Node) -> _Symbol | None:
    if node.type not in (
        "function_declaration",
        "method_declaration",
        "method_elem",
        "type_spec",
    ):
        return None
    name = node.child_by_field_name("name")
    if name is None:
        return None
    if node.type == "type_spec":
        definition = node.child_by_field_name("type")
        body = None
        if definition is not None and definition.type == "struct_type":
            body = definition.named_child(0)
        elif definition is not None and definition.type == "interface_type":
            body = next((child for child in definition.children if child.type == "{"), None)
        return _Symbol(_text(name), is_type=True, body=body)
    receiver = node.child_by_field_name("receiver")
    return _Symbol(
        _text(name),
        body=node.child_by_field_name("body"),
        receiver=_go_receiver(receiver) if receiver is not None else None,
    )


def _go_receiver(receiver: Node) -> str | None:
    """The receiver's type name, without pointer and type parameters."""
    parameter = next(
        (c for c in receiver.named_children if c.type == "parameter_declaration"), None
    )
    node = parameter.child_by_field_name("type") if parameter is not None else None
    while node is not None and node.type != "type_identifier":
        node = node.child_by_field_name("type") or next(iter(node.named_children), None)
    return _text(node) if node is not None else None


_JAVA_TYPES = frozenset(
    {
        "class_declaration",
        "interface_declaration",
        "enum_declaration",
        "record_declaration",
        "annotation_type_declaration",
    }
)
_JAVA_METHODS = frozenset(
    {"method_declaration", "constructor_declaration", "compact_constructor_declaration"}
)


def _java_symbol(node: Node) -> _Symbol | None:
    if node.type not in _JAVA_TYPES | _JAVA_METHODS:
        return None
    name = node.child_by_field_name("name")
    if name is None:
        return None
    return _Symbol(
        _text(name), is_type=node.type in _JAVA_TYPES, body=node.child_by_field_name("body")
    )


_SYMBOLS = {
    "python": _python_symbol,
    "typescript": _typescript_symbol,
    "tsx": _typescript_symbol,
    "go": _go_symbol,
    "java": _java_symbol,
}


def _holds_one_definition(node: Node) -> bool:
    """False for `type ( A ...; B ... )` and `const a = ..., b = ...`."""
    if node.type == "type_declaration":
        return all(child.type != "(" for child in node.children)
    if node.type == "lexical_declaration":
        return sum(child.type == "variable_declarator" for child in node.children) == 1
    return True


def _definitions(root: Node, dialect: Dialect) -> Iterator[_Definition]:
    """Yield definitions in source order. Iterative, because hostile input can nest deeply."""
    grammar = _GRAMMARS[dialect]
    find_symbol = _SYMBOLS[dialect]
    stack: list[tuple[Node, tuple[str, ...], Node | None, _Definition | None]] = [
        (root, (), None, None)
    ]
    while stack:
        node, scope, anchor, parent = stack.pop()
        symbol = find_symbol(node)
        if symbol is not None:
            if symbol.receiver is not None:
                scope = (symbol.receiver,)
            definition = _Definition(symbol, scope, node, anchor or node, parent)
            yield definition
            if not symbol.is_type or len(scope) >= _MAX_SCOPE_DEPTH:
                continue
            # A Go type keeps its members in the type expression instead of a body.
            members = node.child_by_field_name("type" if dialect == "go" else "body")
            if members is None or members.type not in grammar.containers:
                continue
            scope, anchor, parent = (*scope, symbol.name), None, definition
            node = members
        elif node.type in grammar.wrappers:
            anchor = (anchor or node) if _holds_one_definition(node) else None
        elif node.type in grammar.containers:
            anchor = None
        else:
            continue
        stack.extend((child, scope, anchor, parent) for child in reversed(node.named_children))


@cache
def _annotation_query(dialect: Dialect) -> Query:
    grammar = _GRAMMARS[dialect]
    return Query(grammar.language, grammar.annotations)


def _mask_annotations(root: Node, source: bytes, dialect: Dialect) -> bytes:
    """Replace comments and decorators with spaces, keeping every offset and line break."""
    masked = bytearray(source)
    for nodes in QueryCursor(_annotation_query(dialect)).captures(root).values():
        for node in nodes:
            span = slice(node.start_byte, node.end_byte)
            masked[span] = re.sub(rb"[^\n]", b" ", source[span])
    return bytes(masked)


def _signature(definition: _Definition, masked: bytes) -> str:
    body = definition.symbol.body
    end = body.start_byte if body is not None else definition.node.end_byte
    signature = " ".join(masked[definition.anchor.start_byte : end].decode().split())
    signature = re.sub(r"\s*(?:=>|[:;{])$", "", signature)
    if len(signature) > _MAX_SIGNATURE_CHARS:
        signature = signature[: _MAX_SIGNATURE_CHARS - 3] + "..."
    return signature


def _locate(definitions: list[_Definition], lines: list[str], masked_lines: list[bytes]) -> None:
    """Set the rows of every definition, including the comments and decorators right above it."""
    for definition in definitions:
        anchor = definition.anchor
        row = anchor.start_point.row
        while row > 0 and lines[row - 1].strip() and not masked_lines[row - 1].strip():
            row -= 1
        definition.start_row = row
        end = anchor.end_point
        definition.end_row = max(end.row if end.column else end.row - 1, anchor.start_point.row)
        parent = definition.parent
        if parent is not None and not definition.symbol.is_type and parent.first_method_row is None:
            parent.first_method_row = row
    for definition in definitions:
        if definition.first_method_row is not None:
            # Both can start on one line, as in `interface A { b(): void }`.
            declaration_row = definition.node.start_point.row
            definition.end_row = max(definition.first_method_row - 1, declaration_row)


def chunk_code(path: str, text: str, dialect: Dialect) -> list[ChunkDraft]:
    """Return the chunks of one file in source order, or raise `CodeSyntaxError`."""
    source = text.encode()
    tree = Parser(_GRAMMARS[dialect].language).parse(source)
    if tree.root_node.has_error:
        raise CodeSyntaxError(path)
    masked = _mask_annotations(tree.root_node, source, dialect)
    lines = text.split("\n")
    definitions = list(_definitions(tree.root_node, dialect))
    _locate(definitions, lines, masked.split(b"\n"))

    chunks: list[ChunkDraft] = []
    keys: set[str] = set()
    counts: dict[str, int] = {}
    for definition in definitions:
        symbol = ".".join((*definition.scope, definition.symbol.name))
        key = base = f"{path}#{symbol}"
        counts[base] = counts.get(base, 0) + 1
        if counts[base] > 1:
            key = f"{base}~{counts[base]}"
        if key in keys:
            # A quoted TypeScript member can be named like a numbered duplicate: "run~2"() {}.
            continue
        keys.add(key)
        header = [path]
        if definition.scope:
            header.append(f"in {' > '.join(definition.scope)}")
        header.append(_signature(definition, masked))
        chunks.append(
            ChunkDraft(
                key=key,
                path=path,
                lang="typescript" if dialect == "tsx" else dialect,
                symbol=symbol,
                kind="class"
                if definition.symbol.is_type
                else ("method" if definition.scope else "function"),
                start_line=definition.start_row + 1,
                end_line=definition.end_row + 1,
                text="\n".join(lines[definition.start_row : definition.end_row + 1]),
                context_header="\n".join(header),
            )
        )
    return chunks
