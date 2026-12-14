from pathlib import Path

import pytest

from rankwise.ingest.code import CodeSyntaxError, chunk_code
from rankwise.ingest.formats import ChunkingOptions, chunk_file

SAMPLE = Path(__file__).parents[1] / "fixtures" / "sample_repo"
OPTIONS = ChunkingOptions(max_chars=1800, overlap=200, max_pdf_pages=10)

# Every function, method and type of the sample, once. Nested functions, type aliases, variables and
# constants are missing on purpose: the key format has no name for them.
EXPECTED = {
    "java/Cache.java": [
        ("Cache", "class", 3, 9),
        ("Cache.Cache", "method", 10, 12),
        ("Cache.Cache~2", "method", 14, 16),
        ("Cache.get", "method", 18, 22),
        ("Cache.Listener", "class", 24, 24),
        ("Cache.Listener.evicted", "method", 25, 25),
        ("Cache.Listener.cleared", "method", 27, 27),
        ("Cache.Policy", "class", 30, 33),
        ("Cache.Policy.ordered", "method", 34, 36),
        ("Cache.Entry", "class", 39, 39),
        ("Cache.Entry.Entry", "method", 40, 42),
    ],
    "pkg/queue.py": [
        ("build", "function", 9, 17),
        ("Queue", "class", 20, 27),
        ("Queue.Full", "class", 25, 26),
        ("Queue.__init__", "method", 28, 29),
        ("Queue.limit", "method", 31, 33),
        ("Queue.limit~2", "method", 35, 37),
        ("Queue.drain", "method", 39, 39),
        ("parse", "function", 42, 43),
        ("parse~2", "function", 44, 45),
        ("parse~3", "function", 46, 47),
        ("conditional", "function", 52, 53),
    ],
    "store/store.go": [
        ("Store", "class", 7, 10),
        ("Reader", "class", 13, 14),
        ("Reader.Read", "method", 15, 16),
        ("Reader.Close", "method", 17, 17),
        ("ID", "class", 20, 20),
        ("New", "function", 24, 27),
        ("Store.Get", "method", 29, 33),
        ("ID.String", "method", 35, 35),
    ],
    "web/client.tsx": [
        ("Options", "class", 3, 5),
        ("Options.onError", "method", 6, 7),
        ("Mode", "class", 12, 14),
        ("wait", "function", 18, 22),
        ("Client", "class", 24, 27),
        ("Client.constructor", "method", 28, 28),
        ("Client.address", "method", 30, 32),
        ("Client.send", "method", 34, 34),
        ("Client.send~2", "method", 35, 35),
        ("Client.send~3", "method", 36, 36),
        ("Client.onError", "method", 38, 38),
        ("Client.close", "method", 40, 40),
        ("App", "function", 43, 45),
    ],
}


@pytest.mark.parametrize("path", EXPECTED)
def test_sample_repository_has_one_chunk_per_symbol(path: str) -> None:
    data = (SAMPLE / path).read_bytes()
    lines = data.decode().split("\n")

    chunks = list(chunk_file(path, data, OPTIONS))

    assert [(c.key, c.kind, c.start_line, c.end_line) for c in chunks] == [
        (f"{path}#{symbol}", kind, start, end) for symbol, kind, start, end in EXPECTED[path]
    ]
    for chunk in chunks:
        assert chunk.text == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
        assert chunk.symbol == chunk.key.partition("#")[2].partition("~")[0]
        assert chunk.path == path


def test_context_header_has_path_scope_and_signature() -> None:
    headers = {
        chunk.symbol: chunk.context_header
        for path in EXPECTED
        for chunk in chunk_file(path, (SAMPLE / path).read_bytes(), OPTIONS)
    }

    assert headers["build"] == 'pkg/queue.py\ndef build(size: int) -> "Queue"'
    assert headers["Cache.Policy.ordered"] == (
        "java/Cache.java\nin Cache > Policy\nboolean ordered()"
    )
    assert headers["Cache"] == "java/Cache.java\npublic class Cache<K, V> implements Store<K>"
    assert headers["wait"] == (
        "web/client.tsx\nexport const wait = async (ms: number): Promise<void>"
    )
    assert headers["Store.Get"] == (
        "store/store.go\nin Store\nfunc (s *Store[T]) Get(key string) (T, error)"
    )


def test_only_comments_directly_above_belong_to_a_symbol() -> None:
    source = "x = 1  # trailing\n# one\n# two\ndef f(): ...\n# far\n\ndef g(): ...\n"

    first, second = chunk_code("a.py", source, "python")

    assert (first.start_line, first.end_line) == (2, 4)
    assert (second.start_line, second.end_line) == (7, 7)


def test_type_and_first_method_on_one_line() -> None:
    chunks = list(chunk_code("a.ts", "interface A { b(): void; c(): void }", "typescript"))

    assert [(c.symbol, c.start_line, c.end_line) for c in chunks] == [
        ("A", 1, 1),
        ("A.b", 1, 1),
        ("A.c", 1, 1),
    ]


def test_typescript_names_without_an_identifier() -> None:
    source = (
        "class A {\n  [Symbol.iterator]() {}\n  #secret() {}\n  'quoted name'() {}\n"
        "  'run'() {}\n  'run'() {}\n  'run~2'() {}\n}\n"
        "export default () => 1;\n"
    )

    chunks = list(chunk_code("a.ts", source, "typescript"))

    assert [chunk.key for chunk in chunks] == [
        "a.ts#A",
        "a.ts#A.[Symbol.iterator]",
        "a.ts#A.#secret",
        "a.ts#A.quoted name",
        "a.ts#A.run",
        "a.ts#A.run~2",
        "a.ts#A.run~~2",
        "a.ts#default",
    ]
    assert chunks[6].symbol == "A.run~2"
    assert chunks[6].text == "  'run~2'() {}"


def test_typescript_namespace_is_not_part_of_the_key() -> None:
    source = "declare module 'm' {\n  export function f(): void;\n}\nnamespace N { class C {} }\n"

    keys = [chunk.key for chunk in chunk_code("a.ts", source, "typescript")]

    assert keys == ["a.ts#f", "a.ts#C"]


def test_several_constants_in_one_statement() -> None:
    source = "const a = () => 1,\n  b = () => 2;\nlet c = () => 3;\n"

    chunks = list(chunk_code("a.ts", source, "typescript"))

    assert [(c.symbol, c.start_line, c.end_line) for c in chunks] == [("a", 1, 1), ("b", 2, 2)]


def test_non_ascii_source_keeps_lines_and_names() -> None:
    source = '# ağaç 🌳\ndef düğüm(s="🌳"): return s\n'

    (chunk,) = chunk_code("a.py", source, "python")

    assert chunk.key == "a.py#düğüm"
    assert chunk.context_header == 'a.py\ndef düğüm(s="🌳")'
    assert (chunk.start_line, chunk.end_line) == (1, 2)


def test_syntax_error_is_reported() -> None:
    with pytest.raises(CodeSyntaxError):
        list(chunk_code("a.go", "package a\nfunc {", "go"))


def test_deeply_nested_types_stop_at_a_depth() -> None:
    depth = 2000
    source = "class A { " * depth + "}" * depth

    chunks = list(chunk_code("A.java", source, "java"))

    assert 1 < len(chunks) < 50


def test_long_signature_is_shortened() -> None:
    (chunk,) = chunk_code("a.py", f"def f({'a, ' * 1000}): pass", "python")

    assert len(chunk.context_header) < 500


def test_no_choice_of_names_makes_two_keys_equal() -> None:
    names = ["a", "a", "a~2", "a~2", "a~", "a~", "a~~2", "a~2~2", "a~~", "~2", "~", "a~3"]
    source = "interface I {\n" + "".join(f"  '{name}'(): void;\n" for name in names) + "}\n"

    keys = [chunk.key for chunk in chunk_code("a.ts", source, "typescript")]

    assert len(keys) == len(set(keys)) == len(names) + 1
