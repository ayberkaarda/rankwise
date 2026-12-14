import { describe, expect, test } from 'vitest';

import type { VariantConfig } from '../api/schemas';
import type { MeasuredVariant } from './analysis';
import { configText, milliseconds, signed, verdictFor } from './describe';

const config = (change: Partial<VariantConfig> = {}): VariantConfig => ({
  mode: 'hybrid',
  fusion: 'rrf',
  alpha: null,
  rrf_k: 60,
  candidates: 50,
  ef_search: 100,
  ...change,
});

function variant(
  label: string,
  ndcg: number,
  interval?: [low: number, high: number],
  change?: Partial<VariantConfig>,
): MeasuredVariant {
  return {
    label,
    config: config(change),
    metrics: { 'ndcg@10': ndcg, 'recall@5': 0.5, 'recall@10': 0.5, 'mrr@10': 0.5 },
    latency: { p50: 10, p95: ndcg * 10 },
    comparison: interval
      ? {
          baseline: 'Vector',
          metric: 'ndcg@10',
          delta: ndcg - 0.7,
          ci_low: interval[0],
          ci_high: interval[1],
        }
      : null,
  };
}

const vector = variant('Vector', 0.7, undefined, { mode: 'vector' });
const read = (variants: MeasuredVariant[], count = 53) => {
  const { lead, rest } = verdictFor(variants, count);
  return `${lead} ${rest}`;
};

describe('the verdict', () => {
  test('says better only when the interval excludes zero', () => {
    expect(read([vector, variant('RRF', 0.78, [0.02, 0.14])])).toBe(
      'RRF has the highest nDCG@10, 0.780, and is better than Vector, the best single mode. ' +
        'The difference is +0.080, with a 95% interval from +0.020 to +0.140. Its p95 is 7.8 ms, against 7 ms for Vector.',
    );
  });

  test.each([
    [-0.02, 0.1],
    [0, 0.1],
  ])('a lead with an interval from %d to %d is not a win', (low, high) => {
    const text = read([vector, variant('RRF', 0.74, [low, high])]);
    expect(text).toContain(
      'RRF has the highest nDCG@10, 0.740, but these 53 queries do not show that it is better than Vector',
    );
  });

  test('reads as well when every hybrid loses', () => {
    expect(read([vector, variant('A', 0.5, [-0.3, -0.1]), variant('B', 0.6, [-0.2, -0.01])])).toBe(
      'Vector has the highest nDCG@10, 0.700. These 53 queries show that B and A did worse.',
    );
  });

  test('keeps losses apart from what was not shown', () => {
    expect(read([vector, variant('A', 0.5, [-0.3, -0.1]), variant('B', 0.69, [-0.05, 0.04])])).toBe(
      'Vector has the highest nDCG@10, 0.700, and no other variant is shown to be better. ' +
        'A did worse. For B, these 53 queries do not show a difference.',
    );
    expect(read([vector, variant('B', 0.69, [-0.05, 0.04])])).toBe(
      'Vector has the highest nDCG@10, 0.700, but these 53 queries do not show a difference to B.',
    );
  });

  test('names all variants that share the highest score', () => {
    const text = read([vector, variant('RRF', 0.7, [-0.05, 0.05])]);
    expect(text).toBe('Vector and RRF share the highest nDCG@10, 0.700.');
  });

  test('each of several leaders is judged by its own interval', () => {
    const a = variant('A', 0.78, [0.02, 0.14]);
    const b = variant('B', 0.78, [-0.01, 0.2]);
    const expected =
      'A and B share the highest nDCG@10, 0.780. ' +
      'A is better than Vector, the best single mode: the difference is +0.080, with a 95% interval from +0.020 to +0.140. ' +
      'For B, these 53 queries do not show that: its interval runs from −0.010 to +0.200. ' +
      'The p95 of A is 7.8 ms and of B 7.8 ms, against 7 ms for Vector.';
    expect(read([vector, a, b])).toBe(expected);
    const turned = read([b, vector, a]);
    expect(turned).toContain('A is better than Vector');
    expect(turned).toContain('For B, these 53 queries do not show that');
    expect(turned).not.toMatch(/B is better/);
  });

  test('one query gives a difference but no finding', () => {
    expect(read([vector, variant('A', 1, [0.3, 0.3])], 1)).toBe(
      'A has the highest nDCG@10, 1.000. The observed difference to Vector, the best single mode, is +0.300, ' +
        'but one query cannot show whether it would hold for others. Its p95 is 10 ms, against 7 ms for Vector.',
    );
    expect(read([vector, variant('A', 0.4, [-0.3, -0.3])], 1)).toBe(
      'Vector has the highest nDCG@10, 0.700. For A, one query cannot show whether the difference would hold for others.',
    );
  });

  test('the same difference for every query has no interval either', () => {
    expect(read([vector, variant('A', 1, [0.3, 0.3])])).toContain(
      'but it is the same for every query, so there is no interval to judge it by.',
    );
  });

  test('claims nothing without a single mode or a second variant', () => {
    expect(read([variant('A', 0.6), variant('B', 0.5)])).toBe(
      'A has the highest nDCG@10, 0.600. Without a keyword or vector variant to compare with, no difference was tested.',
    );
    expect(read([vector], 1)).toBe(
      'Vector has an nDCG@10 of 0.700 over 1 query. There is no other variant to compare it with.',
    );
  });
});

test('numbers keep their sign and never round to nothing', () => {
  expect([0.0794, -0.02, 0, 0.0004, -0.00002].map(signed)).toEqual([
    '+0.079',
    '−0.020',
    '0.000',
    '+0.0004',
    '−0.00002',
  ]);
  expect([7.25, 12.6, 9].map(milliseconds)).toEqual(['7.3', '13', '9']);
});

test('a configuration names candidates and ef_search only when they differ', () => {
  const rrf = config();
  expect(configText(rrf, [rrf, config({ mode: 'vector' })])).toBe('RRF, k 60');
  expect(configText(config({ fusion: 'weighted', alpha: 0.7 }), [rrf])).toBe('weighted, alpha 0.7');
  expect(configText(config({ mode: 'vector' }), [rrf])).toBe('vector only, ef_search 100');
  const deep = config({ candidates: 100 });
  expect(configText(deep, [rrf, deep])).toBe('RRF, k 60, 100 candidates');
});
