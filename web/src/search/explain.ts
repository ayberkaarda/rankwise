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
  if (response.mode !== 'hybrid') {
    const max = Math.max(0, ...response.results.map((result) => result.score));
    return { kind: 'single', side: response.mode, max, digits: 3 };
  }
  if (response.fusion === 'weighted') {
    const weight = { keyword: 1 - response.alpha, vector: response.alpha };
    return { kind: 'weighted', weight, max: 1, slot: weight, digits: 3 };
  }
  const best = 1 / (response.rrf_k + 1);
  return {
    kind: 'rrf',
    rrfK: response.rrf_k,
    max: 2 * best,
    slot: { keyword: best, vector: best },
    digits: 4,
  };
}

/** What one side added to the fused score. A side that did not return the chunk added nothing. */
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

/**
 * Why a fused result is where it is, in words that the response proves: which side returned the chunk,
 * at which rank, and how much each one added. Why a side left a chunk out is not known here. It can be
 * the cut-off, a quoted phrase or an excluded word.
 */
export function reasonFor(explain: Explain): Reason {
  const { keyword, vector, matched_terms: terms } = explain;
  if (!keyword) {
    return {
      lead: 'Vector only.',
      detail:
        terms.length > 0
          ? 'Terms of the query match, but it is not among the keyword candidates.'
          : 'No term of the query matches this chunk.',
    };
  }
  if (!vector) {
    return { lead: 'Keyword only.', detail: 'It is not among the vector candidates.' };
  }
  return {
    lead: leadFor(
      contributionOf(explain, 'keyword'),
      contributionOf(explain, 'vector'),
      Math.abs(keyword.rank - vector.rank) <= CLOSE,
    ),
    detail: `Keyword put it ${ordinal(keyword.rank)}, vector ${ordinal(vector.rank)}.`,
  };
}

function leadFor(keyword: number, vector: number, close: boolean): string {
  if (keyword === 0 && vector === 0) return 'Neither side added to the score.';
  if (vector === 0) return 'Keyword gave the whole score.';
  if (keyword === 0) return 'Vector gave the whole score.';
  if (close) return 'Both sides agree.';
  if (keyword === vector) return 'Both sides added the same.';
  return keyword > vector ? 'Keyword added more.' : 'Vector added more.';
}

/** Two decimals, or four for a weight that two would change. */
function formatWeight(weight: number): string {
  const short = weight.toFixed(2);
  return Math.abs(Number(short) - weight) < 1e-9 ? short : weight.toFixed(4);
}

/** The sum behind a fused score, written out with the numbers of this result. */
export function arithmetic(explain: Explain, scale: Exclude<Scale, { kind: 'single' }>): string {
  const sides: readonly Side[] = ['keyword', 'vector'];
  const terms = sides.map((side) => {
    const hit = explain[side];
    if (scale.kind === 'rrf') return hit ? `1/(${scale.rrfK} + ${hit.rank})` : '0';
    const weight = scale.weight[side];
    const normalised = weight > 0 ? contributionOf(explain, side) / weight : 0;
    return `${formatWeight(weight)} × ${normalised.toFixed(3)}`;
  });
  const addends = sides.map((side) => contributionOf(explain, side).toFixed(scale.digits));
  const total = (explain.fused_score ?? 0).toFixed(scale.digits);
  // The printed addends are rounded, so their sum can miss the printed total by one digit.
  const exact =
    addends.reduce((sum, addend) => sum + Number(addend), 0).toFixed(scale.digits) === total;
  return `${terms.join(' + ')} = ${addends.join(' + ')} ${exact ? '=' : '≈'} ${total}`;
}
