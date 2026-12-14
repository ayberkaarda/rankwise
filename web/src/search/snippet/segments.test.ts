import { describe, expect, test } from 'vitest';

import { CORPUS, unmark } from '../../test/corpus';
import { tokenize } from './grammars';
import { proseBlocks } from './prose';
import { excerptWindow, lineRanges, normaliseSpans, segment, type Token } from './segments';

function runs(text: string, spans: [number, number][], tokens: Token[] = []) {
  const matches = normaliseSpans(spans, text.length);
  return segment(text, { start: 0, end: text.length }, tokens, matches).map(({ match, parts }) => ({
    match,
    parts: parts.map(({ text: part, kind }) => (kind ? `${kind}:${part}` : part)),
  }));
}

describe('segment', () => {
  test('counts offsets in UTF-16 code units', () => {
    // The emoji is two units long, so an offset in bytes or code points would miss the word.
    const text = '# 🔁 réessai retry';
    expect(text.indexOf('retry')).toBe(13);
    expect(runs(text, [[13, 18]])).toEqual([
      { match: false, parts: ['# 🔁 réessai '] },
      { match: true, parts: ['retry'] },
    ]);
  });

  test('keeps a match in one run when it covers several tokens', () => {
    const tokens: Token[] = [
      { start: 0, end: 3, kind: 'keyword' },
      { start: 4, end: 9, kind: 'string' },
    ];
    expect(runs('def retry', [[1, 6]], tokens)).toEqual([
      { match: false, parts: ['keyword:d'] },
      { match: true, parts: ['keyword:ef', ' ', 'string:re'] },
      { match: false, parts: ['string:try'] },
    ]);
  });

  test('merges overlapping spans and drops impossible ones', () => {
    const spans: [number, number][] = [
      [6, 9],
      [2, 4],
      [3, 7],
      [5, 5],
      [40, 50],
      [18, 30],
    ];
    expect(normaliseSpans(spans, 20)).toEqual([
      { start: 2, end: 9 },
      { start: 18, end: 20 },
    ]);
  });
});

describe('tokenize', () => {
  const kinds = (lang: string, text: string) =>
    tokenize(text, lang).map(({ start, end, kind }) => `${kind}:${text.slice(start, end)}`);

  test.each([
    ['python', '    async def run(self):  # go', ['keyword:async', 'comment:# go']],
    ['typescript', 'export const a = "x"; /* c */', ['keyword:export', 'comment:/* c */']],
    ['go', 'func f() string { return `x` }', ['keyword:func', 'string:`x`']],
    ['java', '  private final int a = 1; // c', ['keyword:private', 'comment:// c']],
    ['markdown', '## Waiting\n\nUse `delay`.', ['heading:## Waiting', 'syntax:`', 'code:delay']],
  ])('%s fragment', (lang, text, expected) => {
    expect(kinds(lang, text)).toEqual(expect.arrayContaining(expected));
  });

  test('an expression inside a template string is plain again', () => {
    const text = 'const a = `x ${b} y`;';
    const expression = text.indexOf('b}');
    const covering = tokenize(text, 'typescript').filter(
      ({ start, end }) => start <= expression && end > expression,
    );
    expect(covering).toEqual([]);
  });

  test('an unknown language stays plain', () => {
    expect(tokenize('def a', 'cobol')).toEqual([]);
  });
});

test.each(CORPUS.map((entry) => [entry.key, entry] as const))(
  'every layer together gives back the text of %s',
  (_key, { marked, lang }) => {
    const { text, spans } = unmark(marked);
    const matches = normaliseSpans(spans, text.length);
    const tokens = tokenize(text, lang);
    const lines = lineRanges(text).map((line) => segment(text, line, tokens, matches));
    const read = (line: ReturnType<typeof segment>) =>
      line.flatMap((run) => run.parts.map((part) => part.text)).join('');

    expect(lines.map(read).join('\n')).toBe(text);
    const marks = lines.flat().filter((run) => run.match);
    expect(marks.map((run) => read([run]))).toEqual(
      spans.map(([start, end]) => text.slice(start, end)),
    );
  },
);

describe('excerptWindow', () => {
  const lines = lineRanges(Array.from({ length: 20 }, () => 'word word').join('\n'));
  const match = (line: number) => [{ start: line * 10, end: line * 10 + 4 }];

  test.each([
    ['no match: from the top', [], { from: 0, to: 6 }],
    ['an early match: from the top', match(4), { from: 0, to: 6 }],
    ['a late match: from the match', match(9), { from: 9, to: 15 }],
    ['a match near the end: still six lines', match(18), { from: 14, to: 20 }],
  ])('%s', (_name, matches, expected) => {
    expect(excerptWindow(lines, matches, 6)).toEqual(expected);
  });

  test('very long lines are cut earlier, but never above the match', () => {
    const long = lineRanges(Array.from({ length: 6 }, () => 'x'.repeat(500)).join('\n'));
    expect(excerptWindow(long, [], 6)).toEqual({ from: 0, to: 1 });
    expect(excerptWindow(long, [{ start: 1600, end: 1605 }], 6)).toEqual({ from: 0, to: 4 });
  });
});

test('prose blocks keep lists, tables and code apart and let paragraphs flow', () => {
  const text = [
    '# Title',
    'First line',
    'second line',
    '',
    '- one',
    '  more',
    '  - nested',
    '| a | b |',
    '| - | - |',
    '```go',
    '# not a heading',
    '',
    '```',
    'End',
  ].join('\n');
  const blocks = proseBlocks(text, lineRanges(text), true);
  expect(blocks.map(({ kind, from, to }) => `${kind} ${from}-${to}`)).toEqual([
    'heading 0-1',
    'paragraph 1-3',
    'item 4-6',
    'item 6-7',
    'preformatted 7-9',
    'preformatted 10-12',
    'paragraph 13-14',
  ]);
});
