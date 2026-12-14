import * as v from 'valibot';
import { describe, expect, test } from 'vitest';

import { finishedExperiment } from '../test/experiments';
import { respond } from '../test/results';
import { type ExperimentBody, experimentSchema, searchResponseSchema } from './schemas';

type Loose = Record<string, unknown> & { results: { explain: Record<string, unknown> }[] };

function accepts(query: Record<string, string>, change: (body: Loose) => void = () => undefined) {
  const body = structuredClone(respond(query)) as unknown as Loose;
  change(body);
  return v.safeParse(searchResponseSchema, body).success;
}

test.each([{}, { fusion: 'weighted', alpha: '0.7' }, { mode: 'keyword' }, { mode: 'vector' }])(
  'accepts a response for %j',
  (query) => {
    expect(accepts(query)).toBe(true);
  },
);

test.each<[string, Record<string, string>, (body: Loose) => void]>([
  ['a hybrid response without a fusion method', {}, (body) => void (body.fusion = null)],
  ['RRF without its constant', {}, (body) => void (body.rrf_k = null)],
  ['weighted fusion without a weight', { fusion: 'weighted' }, (body) => void (body.alpha = null)],
  [
    'a hybrid result without a fused score',
    {},
    (body) => {
      for (const { explain } of body.results) explain.fused_score = null;
    },
  ],
  [
    'a hybrid side without its contribution',
    {},
    (body) => {
      for (const { explain } of body.results) {
        if (explain.vector) explain.vector = { ...explain.vector, contribution: null };
      }
    },
  ],
  [
    'a hybrid result that no side found',
    {},
    (body) => {
      for (const { explain } of body.results)
        Object.assign(explain, { keyword: null, vector: null });
    },
  ],
  [
    'a keyword result without its keyword side',
    { mode: 'keyword' },
    (body) => {
      for (const { explain } of body.results) explain.keyword = null;
    },
  ],
  ['ranks that do not count up from 1', {}, (body) => void body.results.reverse()],
])('rejects %s', (_name, query, change) => {
  expect(accepts(query, change)).toBe(false);
});

test('a stage that an older server does not report counts as not run', () => {
  const body = structuredClone(respond()) as unknown as { timings_ms: Record<string, unknown> };
  delete body.timings_ms.explain;
  expect(v.parse(searchResponseSchema, body).timings_ms).toHaveProperty('explain', null);
});

describe('a finished experiment', () => {
  const body = () => finishedExperiment('helps');
  const accepted = (change: Partial<ExperimentBody>) =>
    v.safeParse(experimentSchema, { ...body(), ...change }).success;
  const compared = (change: object, label = 'Hybrid 0.7') => ({
    variants: body().variants.map((variant) =>
      variant.label === label && variant.comparison
        ? { ...variant, comparison: { ...variant.comparison, ...change } }
        : variant,
    ),
  });

  test('is accepted as the server sends it', () => {
    expect(accepted({})).toBe(true);
    expect(v.safeParse(experimentSchema, finishedExperiment('same', ['Hybrid RRF'])).success).toBe(
      true,
    );
  });

  test.each<[string, Partial<ExperimentBody>]>([
    ['has no queries', { per_query: [], by_category: [] }],
    ['misses a query', { per_query: body().per_query?.slice(1) }],
    [
      'has a query twice',
      { per_query: body().per_query?.map((row) => ({ ...row, query_id: 'q' })) },
    ],
    ['misses a category', { by_category: body().by_category?.slice(1) }],
    [
      'counts a category wrongly',
      { by_category: body().by_category?.map((row) => ({ ...row, query_count: 1 })) },
    ],
    [
      'has a label twice',
      { variants: body().variants.map((variant) => ({ ...variant, label: 'Vector' })) },
    ],
    ['has an interval that is turned around', compared({ ci_low: 0.2, ci_high: 0.1 })],
    ['compares with a variant that is not there', compared({ baseline: 'Nobody' })],
    ['compares with two baselines', compared({ baseline: 'Keyword' })],
    [
      'leaves out a comparison',
      { variants: body().variants.map((variant) => ({ ...variant, comparison: null })) },
    ],
  ])('is refused when it %s', (_name, change) => {
    expect(accepted(change)).toBe(false);
  });

  test('may have comparisons without an interval, but not with half of one', () => {
    expect(accepted(compared({ ci_low: null, ci_high: null }))).toBe(true);
    expect(accepted(compared({ ci_low: null }))).toBe(false);
  });

  test('is refused when a score of a variant is missing', () => {
    const per_query = body().per_query?.map((row) => ({
      ...row,
      by_variant: Object.fromEntries(
        Object.entries(row.by_variant).filter(([label]) => label !== 'Vector'),
      ),
    }));
    expect(accepted({ per_query })).toBe(false);
  });
});
