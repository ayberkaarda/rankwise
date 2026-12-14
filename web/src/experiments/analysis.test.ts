import { expect, test } from 'vitest';

import { finishedExperiment, parsed } from '../test/experiments';
import { defaultPair, duels, leaders, measuredVariants, misses, slowestTick } from './analysis';

const experiment = parsed(finishedExperiment('helps'));
const variants = measuredVariants(experiment);

test('compares the best challenger with the best single mode, whoever wins', () => {
  const labels = (blend: 'helps' | 'hurts') =>
    defaultPair(measuredVariants(parsed(finishedExperiment(blend))))?.map(({ label }) => label);
  expect(labels('helps')).toEqual(['Hybrid 0.7', 'Vector']);
  expect(labels('hurts')?.[1]).toBe('Vector');
  expect(defaultPair(variants.slice(0, 1))).toBeNull();
});

test('duels are sorted by difference and near equal scores are ties', () => {
  const all = duels(experiment.per_query, 'Hybrid 0.7', 'Vector');
  const differences = all.map(({ difference }) => difference);
  expect(differences).toEqual([...differences].sort((a, b) => b - a));
  for (const { difference, outcome } of all) {
    const expected = Math.abs(difference) <= 0.005 ? 'tie' : difference > 0 ? 'a' : 'b';
    expect(outcome).toBe(expected);
  }
});

test('all equal leaders count, before rounding', () => {
  expect([
    ...leaders([
      ['a', 0.7],
      ['b', 0.7],
      ['c', 0.6999],
    ]),
  ]).toEqual(['a', 'b']);
});

test('counts the variants that missed a query', () => {
  const score = (rank: number | null) => ({ 'ndcg@10': 0, first_relevant_rank: rank });
  const query = {
    query_id: 'q',
    query: 'q',
    category: 'c',
    by_variant: new Map([
      ['a', score(null)],
      ['b', score(3)],
    ]),
  };
  expect(misses(query)).toBe(1);
});

test('the time scale ends at the next 5 ms', () => {
  expect(slowestTick(variants)).toBe(25);
});
