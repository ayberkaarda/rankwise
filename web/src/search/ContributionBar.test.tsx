import { render, screen } from '@testing-library/react';
import { describe, expect, test } from 'vitest';

import { find, respond } from '../test/results';
import { ContributionBar } from './ContributionBar';
import { scaleOf } from './explain';

function draw(query: Record<string, string>, symbol: string) {
  const response = respond(query);
  render(<ContributionBar result={find(response, symbol)} scale={scaleOf(response)} />);
  const bar = screen.getByRole('img');
  const segments = [...bar.children].map((child) => ({
    kind: child.className.replace('seg-', ''),
    width: Number.parseFloat((child as HTMLElement).style.width),
  }));
  return { bar, segments };
}

describe('hybrid', () => {
  test('RRF: keyword left, vector right, against the highest possible score', () => {
    const { bar, segments } = draw({}, 'RetryPolicy.next_delay');
    expect(bar).toHaveAccessibleName('Fused score 0.0325: keyword 0.0161, vector 0.0164');
    expect(segments.map(({ kind }) => kind)).toEqual(['keyword', 'vector']);
    expect(segments[0]?.width).toBeCloseTo((61 / 62) * 50, 1);
    expect(segments[1]?.width).toBeCloseTo(50, 1);
  });

  test('vector only: a slot after the real segment shows what keyword could have added', () => {
    const { bar, segments } = draw({}, 'withJitter');
    expect(bar).toHaveAccessibleName('Fused score 0.0161: keyword none, vector 0.0161');
    expect(segments.map(({ kind }) => kind)).toEqual(['vector', 'missing']);
    expect(segments[1]?.width).toBeCloseTo(50, 1);
    expect(bar).toHaveTextContent('no keyword rank');
  });

  test('keyword only: the slot is for vector', () => {
    const { bar, segments } = draw({}, '2.3.0');
    expect(segments.map(({ kind }) => kind)).toEqual(['keyword', 'missing']);
    expect(bar).toHaveTextContent('no vector rank');
  });

  test('weighted: the slot is as wide as the weight of the missing side', () => {
    const { bar, segments } = draw({ fusion: 'weighted', alpha: '0.7' }, 'withJitter');
    expect(bar).toHaveAccessibleName('Fused score 0.664: keyword none, vector 0.664');
    expect(segments[1]).toEqual({ kind: 'missing', width: 30 });
  });

  test('weighted: a missing side without weight gets no slot', () => {
    const { segments } = draw({ fusion: 'weighted', alpha: '1' }, 'withJitter');
    expect(segments.map(({ kind }) => kind)).toEqual(['vector']);
  });
});

describe('one side only', () => {
  test('keyword: one segment against the best score', () => {
    const { bar, segments } = draw({ mode: 'keyword' }, 'RetryPolicy.next_delay');
    expect(bar).toHaveAccessibleName('Keyword score 0.486');
    expect(segments).toEqual([{ kind: 'keyword', width: 94.92 }]);
  });

  test('vector: the similarity', () => {
    const { bar, segments } = draw({ mode: 'vector' }, 'RetryPolicy.next_delay');
    expect(bar).toHaveAccessibleName('Vector similarity 0.842');
    expect(segments).toEqual([{ kind: 'vector', width: 100 }]);
  });
});
