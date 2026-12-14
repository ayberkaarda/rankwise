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

/** Sorted, merged and clipped to the text, so bad offsets can never repeat or drop characters. */
export function normaliseSpans(
  spans: readonly (readonly [number, number])[],
  length: number,
): Range[] {
  const sorted = spans
    .map(([start, end]) => ({ start: Math.max(0, start), end: Math.min(length, end) }))
    .filter(({ start, end }) => start < end)
    .sort((a, b) => a.start - b.start || a.end - b.end);
  const merged: Range[] = [];
  for (const span of sorted) {
    const last = merged.at(-1);
    if (last && span.start <= last.end) last.end = Math.max(last.end, span.end);
    else merged.push(span);
  }
  return merged;
}

/**
 * Cut `text` from `start` to `end` into runs. A match stays one run even when it covers several tokens,
 * so its underline is continuous. Tokens and matches must be sorted and must not overlap.
 */
export function segment(
  text: string,
  { start, end }: Range,
  tokens: readonly Token[],
  matches: readonly Range[],
): Run[] {
  const inside = tokens.filter((token) => token.start < end && token.end > start);
  const runs: Run[] = [];

  const push = (from: number, to: number, match: boolean) => {
    if (from >= to) return;
    const parts: Run['parts'] = [];
    const add = (partStart: number, partEnd: number, kind: TokenKind | null) => {
      if (partStart < partEnd) {
        parts.push({ start: partStart, text: text.slice(partStart, partEnd), kind });
      }
    };
    let position = from;
    for (const token of inside) {
      if (token.end <= position || token.start >= to) continue;
      const tokenStart = Math.max(token.start, position);
      const tokenEnd = Math.min(token.end, to);
      add(position, tokenStart, null);
      add(tokenStart, tokenEnd, token.kind);
      position = tokenEnd;
    }
    add(position, to, null);
    runs.push({ start: from, match, parts });
  };

  let position = start;
  for (const match of matches) {
    if (match.end <= position || match.start >= end) continue;
    const matchStart = Math.max(match.start, position);
    const matchEnd = Math.min(match.end, end);
    push(position, matchStart, false);
    push(matchStart, matchEnd, true);
    position = matchEnd;
  }
  push(position, end, false);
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

/** A few very long lines can be as tall as a whole chunk, so the cut also counts characters. */
const MAX_CHARACTERS = 900;

/**
 * The lines to show before "Show all", at most `limit`. They start at the top of the chunk when the first
 * match is visible from there, because the signature says most about the code, and at the match
 * otherwise. Returns line indexes, `to` exclusive.
 */
export function excerptWindow(
  lines: readonly Range[],
  matches: readonly Range[],
  limit: number,
): { from: number; to: number } {
  const firstMatch = matches[0]?.start ?? 0;
  const matchLine = Math.max(
    0,
    lines.findIndex((line) => firstMatch <= line.end),
  );
  const fitsFromTop = matchLine < limit && (lines[matchLine]?.end ?? 0) <= MAX_CHARACTERS;
  // Near the end of a chunk the window moves up instead of showing fewer lines.
  const from = fitsFromTop ? 0 : Math.min(matchLine, Math.max(0, lines.length - limit));
  const origin = lines[from]?.start ?? 0;
  let to = from;
  while (to < lines.length && to - from < limit) {
    const tooLong = (lines[to]?.end ?? 0) - origin > MAX_CHARACTERS;
    if (tooLong && to > matchLine) break;
    to += 1;
  }
  return { from, to };
}
