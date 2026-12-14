/** What a stretch of text is, as far as the page shows it. Everything else is plain. */
export type TokenKind =
  'keyword' | 'comment' | 'string' | 'heading' | 'code' | 'strong' | 'emphasis' | 'syntax';

/** A half-open range of UTF-16 code units, the unit of both JavaScript strings and `matched_spans`. */
export interface Range {
  start: number;
  end: number;
}

export interface Token extends Range {
  kind: TokenKind;
}

/** A stretch that is inside or outside a match, split where the syntax changes. */
export interface Run {
  start: number;
  match: boolean;
  parts: { start: number; text: string; kind: TokenKind | null }[];
}

/** True inside a surrogate pair, where a cut would leave two halves that are no character. */
function splitsCharacter(text: string, offset: number): boolean {
  return /^[\uD800-\uDBFF][\uDC00-\uDFFF]$/.test(text.slice(offset - 1, offset + 1));
}

/** Sorted and merged. A span that does not fit the text exactly is dropped, because it marks nothing. */
export function normaliseSpans(
  spans: readonly (readonly [number, number])[],
  text: string,
): Range[] {
  const isOffset = (offset: number) =>
    Number.isInteger(offset) &&
    offset >= 0 &&
    offset <= text.length &&
    !splitsCharacter(text, offset);
  const sorted = spans
    .filter(([start, end]) => start < end && isOffset(start) && isOffset(end))
    .map(([start, end]) => ({ start, end }))
    .sort((a, b) => a.start - b.start || a.end - b.end);
  const merged: Range[] = [];
  for (const span of sorted) {
    const last = merged.at(-1);
    if (last && span.start <= last.end) last.end = Math.max(last.end, span.end);
    else merged.push(span);
  }
  return merged;
}

/** The index of the first of these sorted ranges that ends after `offset`. */
export function firstEndingAfter(ranges: readonly Range[], offset: number): number {
  let low = 0;
  let high = ranges.length;
  while (low < high) {
    const middle = (low + high) >> 1;
    if ((ranges[middle]?.end ?? 0) > offset) high = middle;
    else low = middle + 1;
  }
  return low;
}

/**
 * Cut `text` from `start` to `end` into runs. A match stays one run even when it covers several tokens,
 * so its underline is continuous. Tokens and matches must be sorted and must not overlap. Both are
 * walked once, side by side, because a generated line can hold thousands of each.
 */
export function segment(
  text: string,
  { start, end }: Range,
  tokens: readonly Token[],
  matches: readonly Range[],
): Run[] {
  const runs: Run[] = [];
  let tokenIndex = firstEndingAfter(tokens, start);
  let matchIndex = firstEndingAfter(matches, start);
  let token = tokens[tokenIndex];
  let match = matches[matchIndex];
  let position = start;

  while (position < end) {
    const inMatch = match !== undefined && match.start <= position;
    const runEnd = Math.min(end, match === undefined ? end : inMatch ? match.end : match.start);
    const run: Run = { start: position, match: inMatch, parts: [] };
    while (position < runEnd) {
      const inToken = token !== undefined && token.start <= position;
      const next = token === undefined ? runEnd : inToken ? token.end : token.start;
      const partEnd = Math.min(runEnd, next);
      run.parts.push({
        start: position,
        text: text.slice(position, partEnd),
        kind: inToken && token ? token.kind : null,
      });
      position = partEnd;
      if (token && token.end <= position) token = tokens[(tokenIndex += 1)];
    }
    runs.push(run);
    if (match && match.end <= position) match = matches[(matchIndex += 1)];
  }
  return runs;
}

/** The range of every line, without its line break. */
export function lineRanges(text: string): Range[] {
  const lines: Range[] = [];
  let start = 0;
  for (;;) {
    const next = text.indexOf('\n', start);
    if (next === -1) {
      lines.push({ start, end: text.length });
      return lines;
    }
    lines.push({ start, end: next });
    start = next + 1;
  }
}

/** A few very long lines can be as tall as a whole chunk, so an excerpt also counts characters. */
const MAX_CHARACTERS = 900;
/** How much of a very long line is shown before its first match, so that a phone still has it in view. */
const LEAD = 24;

/**
 * The part of a chunk to show before "Show all", at most `limit` lines. It starts at the top of the chunk
 * when the first match is visible from there, because the signature says most about the code, and at the
 * match otherwise. Lines stay whole unless a single one is too long.
 */
export function excerptRange(
  text: string,
  lines: readonly Range[],
  matches: readonly Range[],
  limit: number,
): Range {
  const match = matches[0] ?? { start: 0, end: 0 };
  const matchLine = Math.min(firstEndingAfter(lines, match.start), lines.length - 1);
  const fitsFromTop = matchLine < limit && match.end <= MAX_CHARACTERS;
  // Near the end of a chunk the excerpt moves up instead of showing fewer lines.
  let from = fitsFromTop ? 0 : Math.min(matchLine, Math.max(0, lines.length - limit));
  if (match.end - (lines[from]?.start ?? 0) > MAX_CHARACTERS) from = matchLine;

  let start = lines[from]?.start ?? 0;
  if (match.end - start > MAX_CHARACTERS) start = match.start - LEAD;
  if (splitsCharacter(text, start)) start += 1;

  const most = start + MAX_CHARACTERS;
  const last = lines[Math.min(from + limit, lines.length) - 1]?.end ?? text.length;
  if (last <= most) return { start, end: last };
  const whole = lines[firstEndingAfter(lines, most) - 1]?.end ?? 0;
  if (whole >= match.end && whole > start) return { start, end: whole };
  return { start, end: splitsCharacter(text, most) ? most - 1 : most };
}
