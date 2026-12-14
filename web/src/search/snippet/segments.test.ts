import { describe, expect, test } from 'vitest';

import { CORPUS, unmark } from '../../test/corpus';
import { tokenize } from './tokenize';
import { proseBlocks } from './prose';
import { excerptRange, lineRanges, normaliseSpans, segment, type Token } from './segments';

function runs(text: string, spans: [number, number][], tokens: Token[] = []) {
  const matches = normaliseSpans(spans, text);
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
      [-2, 1],
      [12, 11],
      [10.5, 12],
      [40, 50],
      [18, 30],
      [19, 20],
    ];
    expect(normaliseSpans(spans, 'x'.repeat(20))).toEqual([
      { start: 2, end: 9 },
      { start: 19, end: 20 },
    ]);
  });

  test('drops a span that would split a character', () => {
    const text = 'a \u{1f501} b';
    expect(normaliseSpans([[0, 3]], text)).toEqual([]);
    expect(normaliseSpans([[3, 6]], text)).toEqual([]);
    expect(normaliseSpans([[2, 4]], text)).toEqual([{ start: 2, end: 4 }]);
  });

  test('looks at every token and match about once, however many there are on a line', () => {
    let reads = 0;
    const count = 4000;
    const ranges = Array.from({ length: count }, (_, index) => ({
      get start() {
        reads += 1;
        return index * 10;
      },
      end: index * 10 + 4,
      kind: 'keyword' as const,
    }));
    const text = 'abcd efgh '.repeat(count);
    const parts = segment(text, { start: 0, end: text.length }, ranges, ranges);
    expect(parts).toHaveLength(2 * count);
    expect(reads).toBeLessThan(40 * count);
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
    ['markdown', '## Waiting\n\nUse `delay`.', ['syntax:`', 'code:delay']],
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
    const matches = normaliseSpans(spans, text);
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

describe('excerptRange', () => {
  const text = Array.from({ length: 20 }, () => 'word word').join('\n');
  const lines = lineRanges(text);
  const match = (line: number) => [{ start: line * 10, end: line * 10 + 4 }];

  test.each([
    ['no match: from the top', [], [0, 6]],
    ['an early match: from the top', match(4), [0, 6]],
    ['a late match: from the match', match(9), [9, 15]],
    ['a match near the end: still six lines', match(18), [14, 20]],
  ])('%s', (_name, matches, [from = 0, to = 0]) => {
    expect(excerptRange(text, lines, matches, 6)).toEqual({ start: from * 10, end: to * 10 - 1 });
  });

  test('very long lines are cut earlier, but never above the match', () => {
    const long = Array.from({ length: 6 }, () => 'x'.repeat(500)).join('\n');
    const cut = (matches: { start: number; end: number }[]) =>
      excerptRange(long, lineRanges(long), matches, 6);
    expect(cut([])).toEqual({ start: 0, end: 500 });
    expect(cut([{ start: 1600, end: 1605 }])).toEqual({ start: 1503, end: 2003 });
  });

  test('one huge line is cut around its match, between characters', () => {
    const huge = '\u{1f501}'.repeat(5000);
    const cut = (start: number) =>
      excerptRange(huge, lineRanges(huge), [{ start, end: start + 2 }], 6);
    expect(cut(6000)).toEqual({ start: 5976, end: 6876 });
    const { start, end } = excerptRange(`a${huge}`, [{ start: 0, end: 10001 }], [], 6);
    expect([start, end]).toEqual([0, 899]);
  });
});

test('a fenced block ends only at a fence of its own kind without more text', () => {
  const text = ['~~~~', 'a', '~~~', '```', '~~~~ not yet', 'b', '~~~~', 'End'].join('\n');
  const blocks = proseBlocks(text, lineRanges(text), true, []);
  expect(blocks.map(({ kind, from, to }) => `${kind} ${from}-${to}`)).toEqual([
    'preformatted 1-6',
    'paragraph 7-8',
  ]);
});

test('a fence line stays when it holds a match', () => {
  const text = ['```golang', 'a', '```', '', '```', 'b', '```'].join('\n');
  const blocks = proseBlocks(text, lineRanges(text), true, [{ start: 3, end: 9 }]);
  expect(blocks.map(({ kind, from, to }) => `${kind} ${from}-${to}`)).toEqual([
    'preformatted 0-2',
    'preformatted 5-6',
  ]);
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
  const blocks = proseBlocks(text, lineRanges(text), true, []);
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

describe('inline Markdown', () => {
  const read = (text: string) =>
    tokenize(text, 'markdown').map(({ start, end, kind }) => `${kind}:${text.slice(start, end)}`);

  test.each<[string, string, string[]]>([
    ['strong', 'a **b c** d', ['syntax:**', 'strong:b c', 'syntax:**']],
    [
      'emphasis',
      '*a* and _b_',
      ['syntax:*', 'emphasis:a', 'syntax:*', 'syntax:_', 'emphasis:b', 'syntax:_'],
    ],
    ['an underscore in a name', 'retry_on_error and max_delay', []],
    ['a star that multiplies', '2 * 3 * 4', []],
    ['code with a backtick in it', '``a ` b``', ['syntax:``', 'code:a ` b', 'syntax:``']],
    ['stars in code', '`**a**`', ['syntax:`', 'code:**a**', 'syntax:`']],
    ['a link target', '[text](http://a_b_c/) more', ['syntax:http://a_b_c/']],
    ['a bullet', '- one', ['syntax:-']],
    ['marks that never close', '**a `b', []],
    ['a fenced block', '```\n**a**\n```', []],
    ['a phrase over two lines', '**a\nb**', ['syntax:**', 'strong:a\nb', 'syntax:**']],
  ])('%s', (_name, text, expected) => {
    expect(read(text)).toEqual(expected);
  });
});

describe('code that is easy to misread', () => {
  const read = (lang: string, text: string) =>
    tokenize(text, lang).map(({ start, end, kind }) => `${kind}:${text.slice(start, end)}`);

  test.each<[string, string, string, string[]]>([
    ['a slash that divides', 'typescript', 'a / b / c', []],
    ['a slash in a class', 'typescript', 'x = /[/"]/g', ['string:/[/"]/']],
    ['a word after a dot', 'typescript', 'a.default.in', []],
    ['a name that is also a keyword', 'typescript', 'const type = from;', ['keyword:const']],
    ['a type alias', 'typescript', 'type A = 1', ['keyword:type']],
    [
      'templates within templates',
      'typescript',
      '`a${`b${c}`}d` in e',
      ['string:`a', 'string:`b', 'string:`', 'string:d`', 'keyword:in'],
    ],
    ['an object in a template', 'typescript', '`${{ a: 1 }}x`', ['string:`', 'string:x`']],
    ['an apostrophe in markup', 'typescript', "<p>don't</p>; return", ['keyword:return']],
    ['a comment sign in a string', 'python', "'# no' # yes", ["string:'# no'", 'comment:# yes']],
    ['a docstring without an end', 'python', '"""def a', ['string:"""def a']],
    ['an escaped quote', 'java', '"a\\"b" new', ['string:"a\\"b"', 'keyword:new']],
    ['a raw string', 'go', '`a\\` return', ['string:`a\\`', 'keyword:return']],
    ['a name from an object', 'constructor', 'return', []],
  ])('%s', (_name, lang, text, expected) => {
    expect(read(lang, text)).toEqual(expected);
  });
});
