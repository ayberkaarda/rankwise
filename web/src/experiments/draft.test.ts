import { describe, expect, test } from 'vitest';

import { FIRST_VARIANTS, nextVariant, problemsOf, toVariants, type VariantDraft } from './draft';

const [keyword, vector, hybrid] = FIRST_VARIANTS as [VariantDraft, VariantDraft, VariantDraft];

test('the first three variants can be sent as they are', () => {
  expect(problemsOf('Run', FIRST_VARIANTS).size).toBe(0);
  expect(toVariants(FIRST_VARIANTS)).toEqual([
    {
      label: 'Keyword',
      mode: 'keyword',
      fusion: null,
      alpha: null,
      rrf_k: null,
      candidates: 50,
      ef_search: null,
    },
    {
      label: 'Vector',
      mode: 'vector',
      fusion: null,
      alpha: null,
      rrf_k: null,
      candidates: 50,
      ef_search: 100,
    },
    {
      label: 'Hybrid RRF',
      mode: 'hybrid',
      fusion: 'rrf',
      alpha: null,
      rrf_k: 60,
      candidates: 50,
      ef_search: 100,
    },
  ]);
});

describe('problems', () => {
  test.each<[string, Partial<VariantDraft>, string]>([
    ['no label', { label: ' ' }, 'label-3'],
    ['a label twice', { label: 'Vector' }, 'label-3'],
    ['alpha above 1', { fusion: 'weighted', alpha: '1.2' }, 'alpha-3'],
    ['no alpha', { fusion: 'weighted', alpha: '' }, 'alpha-3'],
    ['rrf k of zero', { rrfK: '0' }, 'rrfK-3'],
    ['fewer candidates than results', { candidates: '5' }, 'candidates-3'],
    ['ef_search below candidates', { candidates: '200' }, 'efSearch-3'],
    ['text for a number', { efSearch: 'many' }, 'efSearch-3'],
  ])('%s', (_name, change, id) => {
    expect([...problemsOf('Run', [keyword, vector, { ...hybrid, ...change }]).keys()]).toContain(
      id,
    );
  });

  test('settings that are not used are not checked', () => {
    const odd = { ...keyword, alpha: 'x', rrfK: 'x', efSearch: 'x' };
    expect(problemsOf('Run', [odd]).size).toBe(0);
  });
});

test('a new variant copies the last one under a free label', () => {
  const copy = nextVariant(FIRST_VARIANTS);
  expect(copy).toMatchObject({ key: 4, label: 'Hybrid RRF copy', fusion: 'rrf', rrfK: '60' });
  expect(nextVariant([...FIRST_VARIANTS, copy]).label).toBe('Hybrid RRF copy 2');
});
