import { expect, test } from 'vitest';

import { formatWhen, languageList, ordinal } from './format';

test('ordinals', () => {
  const words = [1, 2, 3, 4, 11, 12, 13, 21, 22, 43, 50].map(ordinal).join(' ');
  expect(words).toBe('1st 2nd 3rd 4th 11th 12th 13th 21st 22nd 43rd 50th');
});

test('dates are as short as they can be', () => {
  const now = new Date(2026, 11, 14, 15, 0);
  expect(formatWhen(new Date(2026, 11, 14, 10, 42).toISOString(), now)).toBe('Today, 10:42');
  expect(formatWhen(new Date(2026, 11, 11, 9, 2).toISOString(), now)).toBe('11 Dec, 09:02');
  expect(formatWhen(new Date(2025, 8, 1, 0, 5).toISOString(), now)).toBe('1 Sep 2025, 00:05');
});

test('languages are listed by size and documents count as prose', () => {
  expect(languageList({ markdown: 30, python: 50, text: 30, go: 40 })).toBe('Prose, Python, Go');
  expect(languageList({})).toBe('');
});
