import { describe, expect, test } from 'vitest';

import type { SearchResponse } from '../api/schemas';
import { find, respond, resultWith } from '../test/results';
import { arithmetic, reasonFor, type Scale, scaleNote, scaleOf } from './explain';

const keyword = (rank: number, contribution = 1 / (60 + rank)) => ({
  rank,
  score: 0.4,
  contribution,
});
const vector = (rank: number, contribution = 1 / (60 + rank)) => ({
  rank,
  similarity: 0.8,
  contribution,
});

// A sentence may only repeat what the response says: who returned the chunk, where, and how much each
// side added. Why a side left a chunk out is not in there.
describe('reasonFor', () => {
  test.each([
    [{ vector: vector(2) }, 'Vector only. No term of the query matches this chunk.'],
    [
      { vector: vector(2), matched_terms: ['retry'] },
      'Vector only. Terms of the query match, but it is not among the keyword candidates.',
    ],
    [{ keyword: keyword(4) }, 'Keyword only. It is not among the vector candidates.'],
    [
      { keyword: keyword(3), vector: vector(3) },
      'Both sides agree. Keyword put it 3rd, vector 3rd.',
    ],
    [
      { keyword: keyword(1), vector: vector(4) },
      'Both sides agree. Keyword put it 1st, vector 4th.',
    ],
    [
      { keyword: keyword(12), vector: vector(8) },
      'Vector added more. Keyword put it 12th, vector 8th.',
    ],
    [
      { keyword: keyword(22), vector: vector(41) },
      'Keyword added more. Keyword put it 22nd, vector 41st.',
    ],
  ])('%j', (sides, sentence) => {
    const { lead, detail } = reasonFor(resultWith(sides).explain);
    expect(`${lead} ${detail}`).toBe(sentence);
  });

  test('the side that added more is named, even when the other one ranked it higher', () => {
    const sides = { keyword: keyword(10, 0.4), vector: vector(1, 0.1) };
    expect(reasonFor(resultWith(sides).explain).lead).toBe('Keyword added more.');
  });

  test('a side without weight gets no credit', () => {
    const sides = { keyword: keyword(10, 0.4), vector: vector(1, 0) };
    expect(reasonFor(resultWith(sides).explain).lead).toBe('Keyword gave the whole score.');
  });

  test('equal shares and no shares', () => {
    const equal = { keyword: keyword(10, 0.3), vector: vector(1, 0.3) };
    expect(reasonFor(resultWith(equal).explain).lead).toBe('Both sides added the same.');
    const nothing = { keyword: keyword(50, 0), vector: vector(50, 0) };
    expect(reasonFor(resultWith(nothing).explain).lead).toBe('Neither side added to the score.');
  });
});

describe('scaleOf', () => {
  test('a full RRF bar is rank 1 on both sides', () => {
    const scale = scaleOf(respond());
    expect(scale.max).toBeCloseTo(2 / 61);
    expect(scaleNote(scale)).toContain('0.0328');
  });

  test('RRF follows the constant that the response reports', () => {
    expect(scaleOf({ ...respond(), rrf_k: 10 } as SearchResponse).max).toBeCloseTo(2 / 11);
  });

  test('a weighted slot is the weight of its side', () => {
    const scale = scaleOf(respond({ fusion: 'weighted', alpha: '0.7' }));
    expect(scale).toMatchObject({ kind: 'weighted', max: 1 });
    expect((scale as Extract<Scale, { kind: 'weighted' }>).slot.keyword).toBeCloseTo(0.3);
    expect(scaleNote(scale)).toContain('1.000');
  });

  test('a single side is drawn against its best result', () => {
    expect(scaleOf(respond({ mode: 'keyword' }))).toMatchObject({ kind: 'single', max: 0.512 });
    expect(scaleOf(respond({ mode: 'vector' }))).toMatchObject({ kind: 'single', max: 0.842 });
  });
});

describe('arithmetic', () => {
  function sum(query: Record<string, string>, symbol: string) {
    const response = respond(query);
    const scale = scaleOf(response);
    if (scale.kind === 'single') throw new Error('nothing is added in a single mode');
    return arithmetic(find(response, symbol).explain, scale);
  }

  test('RRF', () => {
    expect(sum({}, 'RetryPolicy.next_delay')).toBe(
      '1/(60 + 2) + 1/(60 + 1) = 0.0161 + 0.0164 = 0.0325',
    );
  });

  test('a missing side adds zero', () => {
    expect(sum({}, 'withJitter')).toBe('0 + 1/(60 + 2) = 0.0000 + 0.0161 = 0.0161');
  });

  test('weighted', () => {
    expect(sum({ fusion: 'weighted', alpha: '0.7' }, 'RetryPolicy.next_delay')).toBe(
      '0.30 × 0.946 + 0.70 × 1.000 = 0.284 + 0.700 = 0.984',
    );
  });

  test('a side without weight does not divide by zero', () => {
    expect(sum({ fusion: 'weighted', alpha: '1' }, 'RetryPolicy.next_delay')).toBe(
      '0.00 × 0.000 + 1.00 × 1.000 = 0.000 + 1.000 = 1.000',
    );
  });

  test('says "about" when the rounded parts miss the rounded total', () => {
    expect(sum({}, 'retry_with_backoff')).toBe(
      '1/(60 + 3) + 1/(60 + 3) = 0.0159 + 0.0159 ≈ 0.0317',
    );
  });
});
