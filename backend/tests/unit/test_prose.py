import re
from collections import defaultdict
from pathlib import Path
from time import process_time
from typing import Protocol

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rankwise.ingest.chunk import ChunkDraft
from rankwise.ingest.prose import chunk_markdown, chunk_plain_text


class _Chunker(Protocol):
    def __call__(
        self, path: str, text: str, *, max_chars: int = 1800, overlap: int = 200
    ) -> list[ChunkDraft]: ...


def test_markdown_heading_trails_and_plain_labels() -> None:
    source = (
        "Intro\n\n"
        "Retry guide\n=======\nParent text\n"
        "## **Options** for [`retry_policy()`](https://example.test) ###\nChild text\n"
        "### A  caf\u00e9 &amp; &lt;tag&gt;\nNested text\n\n"
        "Final\nnotes\n-----\nSibling text\n"
        "# Appendix\n"
    )
    chunks = chunk_markdown("retry.md", source)

    assert [(chunk.symbol, chunk.context_header) for chunk in chunks] == [
        (None, "retry.md"),
        ("Retry guide", "retry.md > Retry guide"),
        ("Options for retry_policy()", "retry.md > Retry guide > Options for retry_policy()"),
        (
            "A  caf\u00e9 & <tag>",
            "retry.md > Retry guide > Options for retry_policy() > A  caf\u00e9 & <tag>",
        ),
        ("Final notes", "retry.md > Retry guide > Final notes"),
        ("Appendix", "retry.md > Appendix"),
    ]
    assert [chunk.key for chunk in chunks] == [
        "retry.md#document#1",
        "retry.md#retry-guide#1",
        "retry.md#options-for-retry_policy#1",
        "retry.md#a--caf\u00e9--tag#1",
        "retry.md#final-notes#1",
        "retry.md#appendix#1",
    ]
    assert [chunk.start_line for chunk in chunks] == [1, 3, 6, 8, 11, 15]
    assert all(chunk.lang == "markdown" for chunk in chunks)
    assert all(chunk.kind == "section" for chunk in chunks)


def test_fences_and_comments_hide_headings() -> None:
    source = (
        "# Visible\n"
        "````markdown\n# Fenced\n```\n## Still fenced\n```` trailing\n"
        "Fake setext\n-----------\n<!--\n`````\n"
        "<!--\n# Commented\n~~~\nFake setext\n===========\n-->\n"
        "`<!--` is literal here.\n"
        "## Real <!-- # inline comment -->\n"
        "~~~\n# In an unclosed fence\n"
    )
    chunks = chunk_markdown("sample.md", source)

    assert [chunk.symbol for chunk in chunks] == ["Visible", "Real"]
    assert chunks[0].end_line == 17
    assert chunks[1].text == "## Real <!-- # inline comment -->\n~~~\n# In an unclosed fence"


def test_repeated_slugs_continue_numbering_across_sections() -> None:
    source = "# Repeat!\nline\nline\n\n## Other\n\n# Repeat?\nline"
    chunks = chunk_markdown("sample.md", source, max_chars=10, overlap=4)

    assert [chunk.key for chunk in chunks] == [
        "sample.md#repeat#1",
        "sample.md#repeat#2",
        "sample.md#other#1",
        "sample.md#repeat#3",
        "sample.md#repeat#4",
    ]
    assert [chunk.kind for chunk in chunks] == [
        "section",
        "paragraph",
        "section",
        "section",
        "paragraph",
    ]
    assert [chunk.start_line for chunk in chunks] == [1, 2, 5, 7, 8]
    assert [chunk.end_line for chunk in chunks] == [1, 3, 5, 7, 8]


def test_fallback_slug_shares_numbering_with_matching_heading() -> None:
    chunks = chunk_markdown("sample.md", "Preamble\n# Document\n# !!!\n")
    assert [chunk.key for chunk in chunks] == [f"sample.md#document#{n}" for n in range(1, 4)]
    assert [chunk.symbol for chunk in chunks] == [None, "Document", "!!!"]


def test_atx_closing_hashes_and_comment_tokens_preserve_labels() -> None:
    source = (
        "# Title\t### \t\n"
        "# Attached###\n"
        "# ###\n"
        "# With\u00a0###\n"
        "# `<a x='y'>` and <i  data-x='y'/>text</i>\n"
        "# `<!--` \\<!-- <!-- hidden --> visible\n"
        "# ``code ` <!-- literal `` <!-- hidden -->\n"
        "# `literal \\` <!-- hidden -->\n"
        "# \\`` <!-- hidden\n"
        "# Hidden heading\n"
        "-->\n"
        "# Final"
    )
    chunks = chunk_markdown("sample.md", source, max_chars=1000)

    assert [chunk.symbol for chunk in chunks] == [
        "Title",
        "Attached###",
        None,
        "With\u00a0###",
        "<a x='y'> and text",
        "<!-- <!--  visible",
        "code ` <!-- literal",
        "literal \\",
        "``",
        "Final",
    ]


def test_oversized_atx_and_setext_titles_have_stable_distinct_slugs() -> None:
    prefix = "**Title**" * 300
    first, second = prefix + "!", prefix + "?"
    source = f"# {first}\n# {second}\n{first}\n==="
    chunks = chunk_markdown("sample.md", source, max_chars=3000)
    keys = [chunk.key.rsplit("#", 1) for chunk in chunks]

    assert [chunk.symbol for chunk in chunks] == [first, second, first]
    assert keys[0][0] == keys[2][0] != keys[1][0]
    assert [number for _, number in keys] == ["1", "1", "2"]
    assert chunks == chunk_markdown("sample.md", source, max_chars=3000)


_HOSTILE_SIZE = 100_000


@pytest.mark.parametrize(
    "hostile",
    [
        pytest.param("# " + "_a " * _HOSTILE_SIZE, id="underscores"),
        pytest.param("# a" + " " * _HOSTILE_SIZE + "x", id="atx-hash-suffix"),
        pytest.param("# <a" + " " * _HOSTILE_SIZE, id="atx-trailing-whitespace"),
        pytest.param("# <a" + " " * _HOSTILE_SIZE + "x", id="unclosed-html-tag"),
        pytest.param("# <a" + " " * 2000 + "x", id="unclosed-html-tag-within-inline-limit"),
        pytest.param("# " + "*a _b " * (_HOSTILE_SIZE // 6), id="mixed-emphasis"),
        pytest.param("# " + "**a " * (_HOSTILE_SIZE // 4), id="strong-emphasis"),
        pytest.param("_a " * _HOSTILE_SIZE + "\nsecond line\n===", id="setext"),
        pytest.param("# " + "*a " * 500 + "x" + "*" * 500, id="nested-emphasis"),
        pytest.param(
            " " * 2_000_000 + "1234567890. prose\n" + " " * 2_000_000 + "123456789. item",
            id="list-item",
        ),
        pytest.param("-" + " " * 2_000_000 + "- - x\n" + "- " * 200_000 + "-", id="thematic"),
        pytest.param(
            "`" * 1_000_000 + " info `\n" + "~" * 1_000_000 + "\n# Hidden\n" + "~" * 1_000_000,
            id="fence",
        ),
        pytest.param(
            " ".join("`" * length for length in range(1, 2200)) + " <!--\n# Hidden\n-->",
            id="comment-with-unmatched-backticks",
        ),
    ],
)
def test_hostile_markdown_preserves_source_and_finishes_quickly(hostile: str) -> None:
    source = f"{hostile}\n# Tail\n# Tail"
    started = process_time()
    chunks = chunk_markdown("sample.md", source, overlap=0)
    elapsed = process_time() - started

    lines = source.split("\n")
    next_line = 1
    for chunk in chunks:
        assert chunk.start_line == next_line
        assert next_line <= chunk.end_line <= len(lines)
        assert chunk.text == "\n".join(lines[next_line - 1 : chunk.end_line])
        next_line = chunk.end_line + 1
    assert next_line == len(lines) + 1
    assert len({chunk.key for chunk in chunks}) == len(chunks)
    assert [chunk.symbol for chunk in chunks[-2:]] == ["Tail", "Tail"]
    assert all(chunk.symbol != "Hidden" for chunk in chunks)
    assert elapsed < 4.0


@pytest.mark.parametrize(
    ("source", "max_chars", "expected"),
    [
        ("intro\n\nabc\ndef", 11, ["intro", "abc\ndef"]),
        ("intro\n- item\n  next", 14, ["intro", "- item\n  next"]),
        ("intro\n```\ntext\n```\nend", 14, ["intro", "```\ntext\n```", "end"]),
    ],
)
def test_fitting_blocks_stay_whole(source: str, max_chars: int, expected: list[str]) -> None:
    chunks = chunk_markdown("sample.md", source, max_chars=max_chars, overlap=0)
    assert [chunk.text for chunk in chunks] == expected


def test_plain_text_splits_on_lines_and_overlaps_whole_lines() -> None:
    chunks = chunk_plain_text("sample.txt", "aaaa\r\nbbbb\r\ncccc\r\n#ddd", max_chars=14, overlap=5)

    assert [chunk.text for chunk in chunks] == ["aaaa\nbbbb\ncccc", "cccc\n#ddd"]
    assert [(chunk.start_line, chunk.end_line) for chunk in chunks] == [(1, 3), (3, 4)]
    assert [chunk.key for chunk in chunks] == ["sample.txt#document#1", "sample.txt#document#2"]
    assert all(chunk.symbol is None and chunk.lang == "text" for chunk in chunks)
    assert all(chunk.context_header == "sample.txt" for chunk in chunks)


def test_plain_text_treats_heading_syntax_as_content() -> None:
    source = "# Visible\n\nSetext title\n============\n"
    [chunk] = chunk_plain_text("sample.txt", source)

    assert chunk.key == "sample.txt#document#1"
    assert chunk.text == source.rstrip("\n")
    assert chunk.symbol is None


def test_oversized_line_stays_whole_and_cannot_be_overlapped() -> None:
    chunks = chunk_plain_text("sample.txt", "abc\nlong line\ndef", max_chars=4, overlap=3)
    assert [chunk.text for chunk in chunks] == ["abc", "long line", "def"]


def test_overlap_reduces_to_keep_a_whole_block_and_stops_at_the_next_heading() -> None:
    source = "# One\nabc\n\ndef\nghi\n# Two\njkl"
    chunks = chunk_markdown("sample.md", source, max_chars=11, overlap=8)
    assert [chunk.text for chunk in chunks] == ["# One\nabc", "def\nghi", "# Two\njkl"]


_LINES = st.one_of(
    st.text(alphabet=st.characters(exclude_characters="\r\n"), max_size=60),
    st.sampled_from(
        ("", " \t", "# Repeat", "## Repeat!", "```", "~~~", "<!--", "-->", "---", "- x")
    ),
)
_VALID_BUDGETS = st.integers(min_value=1, max_value=120).flatmap(
    lambda size: st.tuples(st.just(size), st.integers(min_value=0, max_value=size - 1))
)


@pytest.mark.parametrize("chunker", [chunk_markdown, chunk_plain_text])
@settings(database=None)
@given(
    lines=st.lists(_LINES, max_size=40),
    newline=st.sampled_from(("\n", "\r\n")),
    budgets=_VALID_BUDGETS,
)
def test_chunk_properties(
    chunker: _Chunker, lines: list[str], newline: str, budgets: tuple[int, int]
) -> None:
    max_chars, overlap = budgets
    chunks = chunker("sample", newline.join(lines), max_chars=max_chars, overlap=overlap)
    covered: set[int] = set()
    previous_end = 0
    for chunk in chunks:
        assert 1 <= chunk.start_line <= chunk.end_line <= len(lines)
        assert previous_end < chunk.end_line
        assert chunk.text == "\n".join(lines[chunk.start_line - 1 : chunk.end_line])
        assert len(chunk.text) <= max_chars or chunk.start_line == chunk.end_line
        covered.update(range(chunk.start_line, chunk.end_line + 1))
        previous_end = chunk.end_line

    nonblank = {index for index, line in enumerate(lines, 1) if line.strip()}
    assert nonblank <= covered
    assert len({chunk.key for chunk in chunks}) == len(chunks) <= len(nonblank)


@pytest.mark.parametrize("chunker", [chunk_markdown, chunk_plain_text])
@settings(database=None)
@given(
    budgets=st.one_of(
        st.tuples(st.integers(max_value=0), st.integers()),
        st.tuples(st.integers(min_value=1), st.integers(max_value=-1)),
        st.tuples(st.integers(min_value=1), st.integers(min_value=0)).map(
            lambda pair: (pair[0], pair[0] + pair[1])
        ),
    )
)
def test_invalid_settings_raise(chunker: _Chunker, budgets: tuple[int, int]) -> None:
    max_chars, overlap = budgets
    with pytest.raises(ValueError, match=r"max_chars.*overlap"):
        chunker("sample", "", max_chars=max_chars, overlap=overlap)


def test_every_golden_prose_key_is_produced() -> None:
    demo = Path(__file__).resolve().parents[3] / "demo"
    golden = (demo / "golden" / "resilience.yaml").read_text(encoding="utf-8")
    expected: defaultdict[str, set[str]] = defaultdict(set)
    for key in re.findall(r'^\s*- "([^"\r\n]+#[^"#\r\n]*#[1-9][0-9]*)"\s*$', golden, re.M):
        path, _, _ = key.rsplit("#", 2)
        expected[path].add(key)

    assert expected
    missing: set[str] = set()
    for path, keys in expected.items():
        file = demo / "corpus" / path
        is_markdown = file.suffix.lower() in {".md", ".markdown"}
        chunker = chunk_markdown if is_markdown else chunk_plain_text
        produced = {chunk.key for chunk in chunker(path, file.read_text(encoding="utf-8"))}
        missing.update(keys - produced)
    assert not missing, sorted(missing)
