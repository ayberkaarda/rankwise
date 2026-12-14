import * as v from 'valibot';
import { expect, test } from 'vitest';

import { respond } from '../test/results';
import { searchResponseSchema } from './schemas';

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
