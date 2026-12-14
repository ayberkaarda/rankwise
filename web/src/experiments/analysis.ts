import type { Experiment, VariantConfig } from '../api/schemas';
import type { MarkKind } from '../components/Mark';

type Variant = Experiment['variants'][number];
export type QueryScores = Experiment['per_query'][number];
export type Comparison = NonNullable<Variant['comparison']>;
export type Metric = 'ndcg@10' | 'recall@5' | 'recall@10' | 'mrr@10';

/** A variant of a finished experiment, whose measurements are all there. */
export interface MeasuredVariant {
  label: string;
  config: VariantConfig;
  metrics: NonNullable<Variant['metrics']>;
  latency: NonNullable<Variant['latency_ms']>;
  comparison: Variant['comparison'];
}

export function measuredVariants({ variants }: Experiment): MeasuredVariant[] {
  return variants.flatMap(({ label, config, metrics, latency_ms: latency, comparison }) =>
    metrics && latency ? [{ label, config, metrics, latency, comparison }] : [],
  );
}

/**
 * What a paired bootstrap interval allows to say. Only an interval without zero tells the two apart. A
 * difference that is merely visible is not a finding. It stays `observed` when there is no interval:
 * resampling one query, or queries that all differ by the same amount, always gives the same mean.
 */
export type Finding = 'better' | 'worse' | 'unclear' | 'observed';

const NO_WIDTH = 1e-9;

export function findingOf(comparison: Comparison, queryCount: number): Finding {
  const { delta, ci_low: low, ci_high: high } = comparison;
  if (low === null || high === null || queryCount < 2) return 'observed';
  if (high - low < NO_WIDTH && Math.abs(delta) >= NO_WIDTH) return 'observed';
  if (low > 0) return 'better';
  return high < 0 ? 'worse' : 'unclear';
}

/** Highest nDCG@10 first. Equal scores keep the order of the experiment. */
export function byQuality(variants: readonly MeasuredVariant[]): MeasuredVariant[] {
  return [...variants].sort((a, b) => b.metrics['ndcg@10'] - a.metrics['ndcg@10']);
}

/** The variant that all others were compared with: the best one that uses a single side. */
export function baselineOf(variants: readonly MeasuredVariant[]): MeasuredVariant | null {
  const label = variants.find(({ comparison }) => comparison)?.comparison?.baseline;
  return variants.find((variant) => variant.label === label) ?? null;
}

/** The pair that the query charts start with: the best challenger against the best single mode. */
export function defaultPair(
  variants: readonly MeasuredVariant[],
): [MeasuredVariant, MeasuredVariant] | null {
  const ranked = byQuality(variants);
  const other = baselineOf(variants) ?? ranked[1];
  const challenger = ranked.find((variant) => variant !== other);
  return challenger && other ? [challenger, other] : null;
}

/** The two variants that the reader chose, or the starting pair where a label is missing or unknown. */
export function comparedPair(
  variants: readonly MeasuredVariant[],
  compare: string | null,
  other: string | null,
): [a: MeasuredVariant | undefined, b: MeasuredVariant | undefined] {
  const [first, second] = defaultPair(variants) ?? [variants[0], undefined];
  const named = (label: string | null) => variants.find((variant) => variant.label === label);
  const a = named(compare) ?? first;
  const b = [named(other), second, first].find((variant) => variant && variant !== a);
  return [a, b];
}

/** A smaller difference in nDCG@10 than this does not count as a win. */
const TIE = 0.005;

export type Outcome = 'a' | 'b' | 'tie';

export interface Duel {
  query: QueryScores;
  a: number;
  b: number;
  difference: number;
  outcome: Outcome;
}

function ndcg(query: QueryScores, label: string): number {
  return query.by_variant.get(label)?.['ndcg@10'] ?? 0;
}

/** Every query as a duel between two variants, the largest win of `a` first. */
export function duels(queries: readonly QueryScores[], a: string, b: string): Duel[] {
  return queries
    .map((query): Duel => {
      const difference = ndcg(query, a) - ndcg(query, b);
      let outcome: Outcome = 'tie';
      if (difference > TIE) outcome = 'a';
      if (difference < -TIE) outcome = 'b';
      return { query, a: ndcg(query, a), b: ndcg(query, b), difference, outcome };
    })
    .sort((x, y) => y.difference - x.difference);
}

export function misses({ by_variant: scores }: QueryScores): number {
  return [...scores.values()].filter((score) => score.first_relevant_rank === null).length;
}

/** Labels of the highest values. Equal ones all count, compared before any rounding. */
export function leaders(values: readonly (readonly [string, number])[]): ReadonlySet<string> {
  const top = Math.max(...values.map(([, value]) => value));
  return new Set(values.filter(([, value]) => value === top).map(([label]) => label));
}

/** The end of the time scale: the slowest p95, rounded up to the next 5 ms. */
export function slowestTick(variants: readonly MeasuredVariant[]): number {
  return Math.max(5, Math.ceil(Math.max(...variants.map(({ latency }) => latency.p95)) / 5) * 5);
}

/** Two variants that use the same mode would share a colour, so the second one turns grey. */
export function seriesPair(a: MeasuredVariant, b: MeasuredVariant): [MarkKind, MarkKind] {
  if (a.config.mode !== b.config.mode) return [a.config.mode, b.config.mode];
  return ['hybrid', 'other'];
}
