import { describe, expect, test } from 'vitest';

import { proseBlocks } from './prose';
import { lineRanges } from './segments';
import { tokenize } from './tokenize';

/**
 * Chunks come from any repository, and this code runs on the page's only thread. Each of these texts made
 * an earlier version take seconds or minutes, or run out of stack. The time limit is far above what a
 * linear scan needs, so a slow machine does not fail it.
 */
const LIMIT_MS = 1500;

function timed(run: () => unknown): number {
  const start = performance.now();
  run();
  return performance.now() - start;
}

describe.each([100_000, 1_000_000])('a line of %i characters is split in linear time', (size) => {
  test.each([
    ['backticks before another backtick', '`'.repeat(size) + ' a `'],
    ['tildes before a line separator', '~'.repeat(size) + '  a'],
    ['spaces', ' '.repeat(size) + 'x'],
    ['hashes', '#'.repeat(size)],
    ['digits', '1'.repeat(size)],
  ])('%s', (_name, text) => {
    expect(timed(() => proseBlocks(text, lineRanges(text), true, []))).toBeLessThan(LIMIT_MS);
  });
});

describe.each([6_000, 50_000])('%i characters of Markdown are read in linear time', (size) => {
  test.each([
    ['link openings', '[]('],
    ['brackets', '['],
    ['backticks of growing length', '` `` ``` '],
    ['backticks', '`'],
    ['stars', '*a'],
    ['stars without an end', '**a '],
    ['underscores', '_'],
    ['nested quotes', '> '],
  ])('%s', (_name, unit) => {
    const text = unit.repeat(Math.ceil(size / unit.length));
    expect(timed(() => tokenize(text, 'markdown'))).toBeLessThan(LIMIT_MS);
  });
});

test.each(['python', 'typescript', 'go', 'java'])('%s is read in linear time', (lang) => {
  for (const unit of ['`${', '"\\"', '/*', 'a(', '(a,', 'f"{', "'", '1_', '\t', '@a.', 'a<']) {
    const text = unit.repeat(Math.ceil(200_000 / unit.length));
    expect(
      timed(() => tokenize(text, lang)),
      unit,
    ).toBeLessThan(LIMIT_MS);
  }
});
