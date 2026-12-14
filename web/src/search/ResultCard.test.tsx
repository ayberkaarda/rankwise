import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';

import type { SearchResult } from '../api/schemas';
import { find, respond } from '../test/results';
import { scaleOf } from './explain';
import { ResultCard } from './ResultCard';
import { loadTokenizer } from './snippet/useTokens';

function draw(change: Partial<SearchResult> = {}, symbol = 'RetryPolicy.next_delay') {
  const response = respond();
  return render(
    <ResultCard
      result={{ ...find(response, symbol), ...change }}
      scale={scaleOf(response)}
      candidates={50}
      previousRank={undefined}
    />,
  );
}

test('line numbers and matches lie on the right text', async () => {
  await loadTokenizer();
  const { container } = draw();
  const list = screen.getByRole('list', { name: 'Code, lines 58 to 64' });
  const lines = within(list).getAllByRole('listitem');
  expect(lines).toHaveLength(7);
  expect(lines[1]).toHaveTextContent('59 """Exponential backoff with a ceiling.');
  const marks = [...container.querySelectorAll('mark')].map((mark) => mark.textContent);
  expect(marks).toEqual(['Exponential', 'backoff', 'retry']);
  expect(container.querySelector('.tok-keyword')).toHaveTextContent('def');
});

test('shows the scope but not the path or a signature that is in view', () => {
  const { container } = draw();
  expect(container.querySelector('.context')).toHaveTextContent(/^class RetryPolicy$/);
});

test('markup in a chunk is text', async () => {
  await loadTokenizer();
  const text = 'x = "<img src=x onerror=alert(1)>"\n<script>alert(2)</script>';
  const start = text.indexOf('<script>');
  const { explain } = find(respond(), 'RetryPolicy.next_delay');
  const { container } = draw({
    text,
    symbol: '<b>bold</b>',
    explain: { ...explain, matched_spans: [[start, start + 8]] },
  });
  expect(container.querySelector('img, script, h3 b')).toBeNull();
  expect(container.querySelector('mark')).toHaveTextContent('<script>');
  expect(screen.getByRole('heading')).toHaveTextContent('<b>bold</b>');
});

test('opens the whole chunk, closes the arithmetic and copies the key', async () => {
  const user = userEvent.setup();
  draw();
  expect(screen.getByText(/^1\/\(60 \+ 2\)/)).toBeVisible();

  await user.click(screen.getByRole('button', { name: 'Show all 14 lines' }));
  expect(screen.getByRole('list', { name: 'Code, lines 58 to 71' })).toBeVisible();

  await user.click(screen.getByRole('button', { name: 'Hide arithmetic' }));
  expect(screen.queryByText(/^1\/\(60 \+ 2\)/)).not.toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'Copy chunk key' }));
  expect(await screen.findByRole('button', { name: 'Copied' })).toBeVisible();
  expect(await navigator.clipboard.readText()).toBe('src/courier/retry.py#RetryPolicy.next_delay');
});

test('a part of a long section says which part it is', () => {
  draw({}, 'Backoff and jitter');
  expect(screen.getByRole('heading', { name: 'Backoff and jitter, part 2' })).toBeVisible();
  expect(screen.getByText('PDF paragraph')).toBeVisible();
});

test('a chunk without a heading is named after its file', () => {
  draw({ symbol: null }, '2.3.0');
  expect(screen.getByRole('heading')).toHaveTextContent('CHANGELOG.md');
});

test('a huge line is cut around its match until it is asked for', async () => {
  await loadTokenizer();
  const text = `def generated(): ${'call("retry") or '.repeat(4000)}`;
  const spans = [...text.matchAll(/retry/g)].map(({ index }): [number, number] => [
    index,
    index + 5,
  ]);
  const { explain } = find(respond(), 'RetryPolicy.next_delay');
  const { container } = draw({
    text,
    end_line: 58,
    explain: { ...explain, matched_spans: spans.slice(2000) },
  });
  const shown = () => container.querySelector('.code ol')?.textContent.length ?? 0;
  expect(container.querySelector('mark')).toHaveTextContent('retry');
  expect(shown()).toBeLessThan(2000);
  expect(container.querySelectorAll('.code ol *').length).toBeLessThan(500);

  await userEvent.click(screen.getByRole('button', { name: 'Show the whole text' }));
  expect(shown()).toBeGreaterThan(text.length);
});

test('prose that stops at the end of a line gets no sign of a cut', () => {
  const text = Array.from({ length: 9 }, (_, index) => `line ${index}`).join('\n');
  const { explain } = find(respond(), 'Exponential backoff');
  const { container } = draw(
    { text, explain: { ...explain, matched_spans: [] } },
    'Exponential backoff',
  );
  expect(container.querySelector('.prose')).toHaveTextContent(/line 5$/);
});
