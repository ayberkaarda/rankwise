import { fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

import type { SearchResponse } from '../api/schemas';
import { find, respond } from '../test/results';
import { resultId } from './describe';
import { RankMap } from './RankMap';

function draw(response: SearchResponse, active: string | null = null) {
  const onActivate = vi.fn();
  const { container } = render(
    <RankMap
      results={response.results}
      candidates={response.candidates}
      active={active}
      onActivate={onActivate}
    />,
  );
  const count = (selector: string) => container.querySelectorAll(selector).length;
  return { container, count, onActivate };
}

test('a result found by one side is connected on that side only', () => {
  const { count } = draw(respond());
  expect(screen.getAllByRole('link')).toHaveLength(10);
  expect(count('.line-keyword')).toBe(8);
  expect(count('.line-vector')).toBe(9);
  expect(
    screen.getByRole('link', { name: 'Result 8, withJitter: keyword none, vector rank 2' }),
  ).toHaveAttribute('href', '#r8');
});

test('ranks beyond 10 sit below the line in order', () => {
  const { container } = draw(respond());
  expect(screen.getByText('ranks 11 to 50')).toBeInTheDocument();
  const y = (rank: string) => Number(screen.getByText(rank).getAttribute('y'));
  expect(y('21') - y('14')).toBe(22);
  expect(container.querySelector('svg')).toHaveAttribute('viewBox', '0 0 344 400');
});

test('without deep ranks the line is left out', () => {
  const response = respond();
  const shallow = response.results.filter(({ explain }) => (explain.vector?.rank ?? 1) <= 10);
  draw({ ...response, results: shallow });
  expect(screen.queryByText(/^ranks 11/)).not.toBeInTheDocument();
});

test('equal ranks on both sides make two level lines', () => {
  const response = respond();
  const tie = find(response, 'retry_with_backoff');
  const { container } = draw({ ...response, results: [{ ...tie, rank: 3 }] });
  const curve = (selector: string) => container.querySelector(selector)?.getAttribute('d');
  expect(curve('.line-keyword')).toBe('M50 104C102 104 100 104 152 104');
  expect(curve('.line-vector')).toBe('M294 104C242 104 244 104 192 104');
});

test('draws the first 10 of a longer list', () => {
  draw(respond({ k: '50' }));
  expect(screen.getAllByRole('link')).toHaveLength(10);
});

test('the active result keeps its lines and the others fade', () => {
  const response = respond();
  const { count, onActivate } = draw(response, resultId(find(response, 'withJitter')));
  // Every result has a group of lines and a group of marks.
  expect(count('g')).toBe(20);
  expect(count('g.faded')).toBe(18);

  fireEvent.focus(screen.getByRole('link', { name: /^Result 1,/ }));
  expect(onActivate).toHaveBeenCalledWith(resultId(find(response, 'RetryPolicy.next_delay')));
});

test('an active result outside the map fades nothing', () => {
  const { count } = draw(respond(), 'somewhere-else');
  expect(count('g.faded')).toBe(0);
});
