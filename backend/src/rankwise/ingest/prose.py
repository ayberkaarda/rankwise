"""Split prose into source-line ranges, using ``document`` for unheaded content.

The same fallback slug is used for headings that render to an empty slug. Chunk
numbers continue across all sections with the same slug in a file.

Inline rendering is limited to 2,048 characters per heading and 32 levels of
nesting. Longer titles keep their full markup and use a SHA-256 slug of that
title. At the nesting limit, the remaining markup is kept verbatim.
"""

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from html import unescape
from itertools import accumulate
from string import punctuation
from unicodedata import category

from rankwise.ingest.chunk import ChunkDraft

_ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]++(.*)|$)")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*")
_THEMATIC = re.compile(r" {0,3}([-*_])(?:[ \t]*+\1){2,}+[ \t]*+")
_LIST_ITEM = re.compile(r"[ \t]*+(?:[-+*]|[0-9]{1,9}[.)])(?:[ \t]++|$)")
_FENCE = re.compile(r" {0,3}(?P<marker>`{3,}+|~{3,}+)(?P<info>.*)")

_MAX_INLINE_TITLE = 2048
_MAX_INLINE_DEPTH = 32
_CODE_SPAN = r"(?<!`)(?P<ticks>`++)(?P<code>.+?)(?<!`)(?P=ticks)(?!`)"
_ESCAPE = rf"\\(?P<escaped>[{re.escape(punctuation)}])"
_BACKTICKS = re.compile(r"`++")
_COMMENT_TOKEN = re.compile(rf"(?P<ticks>(?<!`)`++)|{_ESCAPE}|(?P<comment><!--)")
_INLINE = re.compile(
    rf"""{_CODE_SPAN}|{_ESCAPE}
    | !?\[(?P<label>(?:[^\[\]]|\[[^\[\]]*\])*)\]
      (?:\((?:[^()]|\([^()]*\))*\)|\[[^\[\]]*\])
    | <(?P<autolink>[A-Za-z][\w+.-]*:[^<>\s]+|[^<>\s@]+@[^<>\s@]+)>
    | </?[A-Za-z][\w:-]*+(?:[ \t][^<>]*+|\s*+/?)>
    | (?P<stars>\*{{1,3}})(?![\s*])(?P<strong>.+?)(?<!\s)(?P=stars)(?!\*)
    | (?<!\w)(?P<underscores>_{{1,3}})(?![\s_])(?P<em>.+?)(?<!\s)(?P=underscores)(?!\w)
    | (?P<tildes>~~?)(?![\s~])(?P<strike>.+?)(?<!\s)(?P=tildes)(?!~)
    | (?P<entity>&(?:\#[0-9]+|\#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);)
    """,
    re.VERBOSE,
)


@dataclass(frozen=True, slots=True)
class _Block:
    """An end-exclusive line range with an optional heading level and title."""

    start: int
    end: int
    level: int = 0
    title: str = ""


def _inline_text(markup: str, depth: int = 0) -> str:
    if len(markup) > _MAX_INLINE_TITLE or depth == _MAX_INLINE_DEPTH:
        return markup

    def replace(match: re.Match[str]) -> str:
        if (code := match["code"]) is not None:
            if code.startswith(" ") and code.endswith(" ") and code.strip(" "):
                return code[1:-1]
            return code
        if (entity := match["entity"]) is not None:
            return unescape(entity)
        for group in ("label", "strong", "em", "strike"):
            if (content := match[group]) is not None:
                return _inline_text(content, depth + 1)
        return match["escaped"] or match["autolink"] or ""

    return _INLINE.sub(replace, markup)


def _slug(title: str) -> str:
    if len(title) > _MAX_INLINE_TITLE:
        return f"heading-{sha256(title.encode('utf-8', errors='surrogatepass')).hexdigest()}"
    return (
        "".join(
            "-" if char.isspace() else char
            for char in title.lower()
            if char.isalnum() or char in "-_" or char.isspace() or category(char).startswith("M")
        )
        or "document"
    )


def _atx_title(title: str) -> str:
    title = title.rstrip(" \t")
    before_hashes = title.rstrip("#")
    if not before_hashes or before_hashes.endswith((" ", "\t")):
        return before_hashes.strip()
    return title.strip()


def _code_span_ends(line: str) -> dict[int, int]:
    """Find the next exact-length backtick run for each possible opener."""
    previous_runs: dict[int, int] = {}
    ends: dict[int, int] = {}
    for run in _BACKTICKS.finditer(line):
        start, end = run.span()
        length = end - start
        if length in previous_runs:
            ends[previous_runs[length]] = end
        previous_runs[length] = start
    return ends


def _visible_line(line: str, in_comment: bool) -> tuple[str, bool]:
    """Hide comments for heading recognition while keeping the source intact."""
    if not in_comment and "<!--" not in line:
        return line, False

    pieces: list[str] = []
    start = offset = 0
    code_ends: dict[int, int] | None = None
    while True:
        if in_comment:
            close = line.find("-->", offset)
            if close == -1:
                return "".join(pieces), True
            start = offset = close + 3
            in_comment = False

        match = _COMMENT_TOKEN.search(line, offset)
        if match is None:
            pieces.append(line[start:])
            return "".join(pieces), False
        offset = match.end()
        if match["ticks"] is not None:
            if code_ends is None:
                code_ends = _code_span_ends(line)
            offset = code_ends.get(match.start(), offset)
        elif match["comment"] is not None:
            pieces.append(line[start : match.start()])
            in_comment = True


def _fence_end(lines: list[str], start: int, marker: str) -> int:
    for index in range(start + 1, len(lines)):
        line = lines[index].lstrip(" ")
        if (
            len(lines[index]) - len(line) <= 3
            and line.startswith(marker)
            and not line[len(marker) :].lstrip(marker[0]).strip(" \t")
        ):
            return index + 1
    return len(lines)


def _blocks(lines: list[str], *, markdown: bool) -> Iterator[_Block]:
    index = 0
    start: int | None = None
    title_lines: list[str] = []
    in_comment = False
    while index < len(lines):
        line = lines[index]
        fence = None if in_comment else _FENCE.fullmatch(line)
        if fence and (fence["marker"][0] == "~" or "`" not in fence["info"]):
            if start is not None:
                yield _Block(start, index)
            end = _fence_end(lines, index, fence["marker"])
            yield _Block(index, end)
            index = end
            start = None
            title_lines.clear()
            continue

        visible, in_comment = _visible_line(line, in_comment) if markdown else (line, False)
        atx = _ATX.fullmatch(visible) if markdown and _ATX.match(line) else None
        setext = _SETEXT.fullmatch(line) if markdown and visible == line else None
        if atx:
            if start is not None:
                yield _Block(start, index)
            title = _atx_title(atx[2] or "")
            yield _Block(index, index + 1, len(atx[1]), title)
            start = None
            title_lines.clear()
        elif setext and start is not None and title_lines:
            level = 1 if setext[1][0] == "=" else 2
            yield _Block(start, index + 1, level, " ".join(title_lines))
            start = None
            title_lines.clear()
        elif not visible.strip() or _THEMATIC.fullmatch(visible):
            if start is not None:
                yield _Block(start, index)
            if line.strip():
                yield _Block(index, index + 1)
            start = None
            title_lines.clear()
        elif _LIST_ITEM.match(visible):
            if start is not None:
                yield _Block(start, index)
            start = index
            title_lines.clear()
        elif start is None:
            start = index
            if markdown and not visible.startswith(("    ", "\t", ">")):
                title_lines.append(visible.strip())
        elif title_lines:
            title_lines.append(visible.strip())

        index += 1

    if start is not None:
        yield _Block(start, index)


def _chunk_ranges(
    lines: list[str],
    offsets: list[int],
    blocks: list[_Block],
    max_chars: int,
    overlap: int,
) -> Iterator[tuple[int, int]]:
    block_ends = [block.end for block in blocks]
    section_end = block_ends[-1]
    next_line = previous_start = blocks[0].start
    while next_line < section_end:
        if not lines[next_line].strip():
            next_line += 1
            continue

        start = next_line
        if len(lines[next_line]) > max_chars:
            end = next_line + 1
        else:
            # Keep a fitting block intact, reducing overlap when it needs the space.
            block_end = block_ends[bisect_right(block_ends, next_line)]
            required_end = (
                block_end
                if offsets[block_end] - offsets[next_line] - 1 <= max_chars
                else next_line + 1
            )
            earliest_offset = max(
                offsets[next_line] - overlap, offsets[required_end] - max_chars - 1
            )
            start = bisect_left(offsets, earliest_offset, previous_start, next_line + 1)
            while start < next_line and not lines[start].strip():
                start += 1
            limit = (
                bisect_right(
                    offsets, offsets[start] + max_chars + 1, next_line + 1, section_end + 1
                )
                - 1
            )
            boundary = bisect_right(block_ends, limit) - 1
            end = limit
            if boundary >= 0 and block_ends[boundary] > next_line:
                end = block_ends[boundary]

        # The next range must include new content, even when the overlap is large.
        next_line = end
        while not lines[end - 1].strip():
            end -= 1
        yield start, end
        previous_start = start


def _chunk_prose(
    path: str, text: str, *, markdown: bool, max_chars: int, overlap: int
) -> list[ChunkDraft]:
    if max_chars <= 0 or not 0 <= overlap < max_chars:
        raise ValueError("max_chars must be positive and overlap must be in [0, max_chars)")

    lines = text.replace("\r\n", "\n").split("\n")
    offsets = list(accumulate((len(line) + 1 for line in lines), initial=0))
    lang = "markdown" if markdown else "text"
    chunks: list[ChunkDraft] = []
    counts: defaultdict[str, int] = defaultdict(int)
    trail: list[tuple[int, str]] = []
    section: list[_Block] = []

    def emit_section() -> None:
        if not section:
            return
        symbol = (trail[-1][1] or None) if trail else None
        slug = _slug(symbol or "")
        header = " > ".join([path, *(title for _, title in trail if title)])
        ranges = _chunk_ranges(lines, offsets, section, max_chars, overlap)
        for index, (start, end) in enumerate(ranges):
            counts[slug] += 1
            chunks.append(
                ChunkDraft(
                    key=f"{path}#{slug}#{counts[slug]}",
                    path=path,
                    lang=lang,
                    symbol=symbol,
                    kind="section" if index == 0 else "paragraph",
                    start_line=start + 1,
                    end_line=end,
                    text="\n".join(lines[start:end]),
                    context_header=header,
                )
            )

    for block in _blocks(lines, markdown=markdown):
        if block.level:
            emit_section()
            section.clear()
            while trail and trail[-1][0] >= block.level:
                trail.pop()
            trail.append((block.level, _inline_text(block.title).strip()))
        section.append(block)
    emit_section()
    return chunks


def chunk_markdown(
    path: str, text: str, *, max_chars: int = 1800, overlap: int = 200
) -> list[ChunkDraft]:
    """Chunk Markdown by heading, preserving line ranges and heading trails."""
    return _chunk_prose(path, text, markdown=True, max_chars=max_chars, overlap=overlap)


def chunk_plain_text(
    path: str, text: str, *, max_chars: int = 1800, overlap: int = 200
) -> list[ChunkDraft]:
    """Chunk plain text as one unheaded section."""
    return _chunk_prose(path, text, markdown=False, max_chars=max_chars, overlap=overlap)
