import type { SearchResponse, SearchResult } from '../api/schemas';
import { ordinal } from '../lib/format';

export type Side = 'keyword' | 'vector';
type Explain = SearchResult['explain'];

/** How the scores of one response were made, which is what every bar and sum is drawn from. */
export type Scale =
  | { kind: 'rrf'; rrfK: number; max: number; slot: Record<Side, number>; digits: 4 }
  | {
      kind: 'weighted';
      weight: Record<Side, number>;
      max: 1;
      slot: Record<Side, number>;
      digits: 3;
    }
  | { kind: 'single'; side: Side; max: number; digits: 3 };

/**
 * `max` is the highest score that is possible, so bars compare across results and queries. `slot` is the
 * most that one side could have added. Raw scores of a single side have no ceiling, so there the best
 * result sets the scale.
 */
export function scaleOf(response: SearchResponse): Scale {
  const { mode, fusion, alpha, rrf_k: rrfK, results } = response;
  if (mode !== 'hybrid') {
    const max = Math.max(0, ...results.map((result) => result.score));
    return { kind: 'single', side: mode, max, digits: 3 };
  }
  if (fusion === 'weighted') {
    const vector = alpha ?? 0.5;
    const weight = { keyword: 1 - vector, vector };
    return { kind: 'weighted', weight, max: 1, slot: weight, digits: 3 };
  }
  const k = rrfK ?? 60;
  const best = 1 / (k + 1);
  return { kind: 'rrf', rrfK: k, max: 2 * best, slot: { keyword: best, vector: best }, digits: 4 };
}

export function contributionOf(explain: Explain, side: Side): number {
  return explain[side]?.contribution ?? 0;
}

/** The line above the results that says what a full bar means. */
export function scaleNote(scale: Scale): string {
  if (scale.kind === 'single') {
    const what = scale.side === 'keyword' ? 'keyword score' : 'vector similarity';
    return `Bars show the ${what}, drawn against the best match.`;
  }
  const what =
    scale.kind === 'rrf'
      ? 'the score for rank 1 on both sides'
      : 'the score for the best match on both sides';
  return `Bars are drawn against ${scale.max.toFixed(scale.digits)}, ${what}.`;
}

export interface Reason {
  lead: string;
  detail: string;
}

/** Ranks this close count as agreement. */
const CLOSE = 3;

/** Why a fused result is where it is. The first rule that fits wins. */
export function reasonFor(explain: Explain, candidates: number): Reason {
  const { keyword, vector, matched_terms: terms } = explain;
  if (!keyword) {
    return {
      lead: 'Vector only.',
      detail:
        terms.length > 0
          ? `It has query terms but fell outside the keyword top ${candidates}.`
          : 'No query term appears in this chunk.',
    };
  }
  if (!vector) {
    return {
      lead: 'Keyword only.',
      detail: `The words match, but the meaning fell outside the vector top ${candidates}.`,
    };
  }
  const keywordPut = `put it ${ordinal(keyword.rank)}`;
  const vectorPut = `put it ${ordinal(vector.rank)}`;
  if (Math.abs(keyword.rank - vector.rank) <= CLOSE) {
    return {
      lead: 'Both sides agree.',
      detail: `Keyword ${keywordPut}, vector ${ordinal(vector.rank)}.`,
    };
  }
  return vector.rank < keyword.rank
    ? {
        lead: 'Vector pulled it up.',
        detail: `Keyword alone ${keywordPut}, vector ${ordinal(vector.rank)}.`,
      }
    : {
        lead: 'Keyword pulled it up.',
        detail: `Vector alone ${vectorPut}, keyword ${ordinal(keyword.rank)}.`,
      };
}

/** The sum behind a fused score, written out with the numbers of this result. */
export function arithmetic(explain: Explain, scale: Exclude<Scale, { kind: 'single' }>): string {
  const sides: readonly Side[] = ['keyword', 'vector'];
  const terms = sides.map((side) => {
    const hit = explain[side];
    if (scale.kind === 'rrf') return hit ? `1/(${scale.rrfK} + ${hit.rank})` : '0';
    const weight = scale.weight[side];
    const normalised = weight > 0 ? contributionOf(explain, side) / weight : 0;
    return `${weight.toFixed(2)} × ${normalised.toFixed(3)}`;
  });
  const addends = sides.map((side) => contributionOf(explain, side).toFixed(scale.digits));
  const total = (explain.fused_score ?? 0).toFixed(scale.digits);
  // The printed addends are rounded, so their sum can miss the printed total by one digit.
  const exact =
    addends.reduce((sum, addend) => sum + Number(addend), 0).toFixed(scale.digits) === total;
  return `${terms.join(' + ')} = ${addends.join(' + ')} ${exact ? '=' : '≈'} ${total}`;
}
