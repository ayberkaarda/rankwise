import * as v from 'valibot';

import type { NewExperiment } from '../api/client';
import {
  type Experiment,
  type ExperimentBody,
  experimentSchema,
  type ExperimentSummary,
  type VariantConfig,
} from '../api/schemas';

/**
 * Invented experiments for tests. Ranks come from a fixed random sequence, and every metric, mean and
 * interval is computed from them, so the numbers on a page under test agree with each other.
 */
const QUERIES: Record<string, string[]> = {
  identifier: [
    'ConnectionPool',
    'max_delay default',
    'RetryPolicy.next_delay',
    'X-Request-Id header',
    'CourierTimeout',
    'HTTP_PROXY variable',
    'roundTripWithRetry',
    'follow_redirects flag',
    'status 429',
    'parse_retry_after',
    'TLS 1.3 only',
    'isRetryable',
  ],
  task: [
    'retry with exponential backoff',
    'reuse connections between calls',
    'send a file without loading it',
    'cancel a request halfway',
    'add a header to every call',
    'read a response line by line',
    'limit calls per second',
    'log every request',
    'set a timeout for one call',
    'go through a proxy',
    'refresh an expired token',
    'decode gzip responses',
  ],
  symptom: [
    'connection reset by peer',
    'pool exhausted',
    'certificate verify failed',
    'too many redirects',
    'request hangs forever',
    'unexpected end of stream',
    'header value is not a string',
    'token rejected after an hour',
    'slow first request',
    'duplicate POST sent',
    'memory grows while downloading',
    'proxy returns 407',
  ],
  concept: [
    'why add randomness to waits',
    'when to stop calling a failing server',
    'safe methods to repeat',
    'difference between read and connect timeout',
    'how the pool picks a connection',
    'what happens when the server is slow',
    'trade-offs of keep-alive',
    'ordering of middleware',
    'who closes the socket',
    'how retries interact with timeouts',
    'streaming versus buffering',
    'thread safety of the client',
  ],
};

/** The chance that each side ranks a relevant chunk first. */
const FIRST: Record<string, [keyword: number, vector: number]> = {
  identifier: [0.66, 0.28],
  task: [0.3, 0.5],
  symptom: [0.42, 0.4],
  concept: [0.14, 0.56],
};

function randomSequence(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state * 1103515245 + 12345) % 2147483648;
    return state / 2147483648;
  };
}

/** The source of the query set, by the id that the mock API gives it. */
export const SOURCE = '0b6f3c52-5f0e-4d53-9a39-8d4f6ad0c001';

/** The ids of the sample experiments. The app only asks for ids that have the form of one. */
export const IDS = {
  helps: '7d1f4a60-0000-4000-8000-000000000001',
  hurts: '7d1f4a60-0000-4000-8000-000000000002',
  same: '7d1f4a60-0000-4000-8000-000000000003',
  running: '7d1f4a60-0000-4000-8000-000000000004',
  failed: '7d1f4a60-0000-4000-8000-000000000005',
  exact: '7d1f4a60-0000-4000-8000-000000000006',
  unknown: '7d1f4a60-0000-4000-8000-00000000ffff',
};

/** One pass scores a ranking and the others measure its time. */
const PASSES = 5;

type Rank = number | null;

/** How the mock turns the two single rankings into a fused one. */
export type Blend = 'helps' | 'hurts' | 'same';

export const CONFIGS: Record<string, VariantConfig> = {
  Keyword: config('keyword', null, null),
  Vector: config('vector', null, null),
  'Hybrid RRF': config('hybrid', 'rrf', null),
  'Hybrid 0.5': config('hybrid', 'weighted', 0.5),
  'Hybrid 0.7': config('hybrid', 'weighted', 0.7),
};

function config(
  mode: VariantConfig['mode'],
  fusion: VariantConfig['fusion'],
  alpha: number | null,
): VariantConfig {
  return {
    mode,
    fusion,
    alpha,
    rrf_k: fusion === 'rrf' ? 60 : null,
    candidates: 50,
    ef_search: mode === 'keyword' ? null : 80,
  };
}

const LATENCY: Record<string, { p50: number; p95: number }> = {
  Keyword: { p50: 5, p95: 9 },
  Vector: { p50: 11, p95: 18 },
  'Hybrid RRF': { p50: 13, p95: 22 },
  'Hybrid 0.5': { p50: 13, p95: 22 },
  'Hybrid 0.7': { p50: 13, p95: 23 },
};

function scores(ranks: readonly Rank[]) {
  const total = ranks.length;
  const found = ranks.filter((rank): rank is number => rank !== null).sort((a, b) => a - b);
  const top = found.filter((rank) => rank <= 10);
  const gain = (rank: number) => 1 / Math.log2(rank + 1);
  const ideal = ranks.reduce<number>((sum, _rank, index) => sum + gain(index + 1), 0);
  return {
    'ndcg@10': top.reduce((sum, rank) => sum + gain(rank), 0) / ideal,
    'recall@5': top.filter((rank) => rank <= 5).length / total,
    'recall@10': top.length / total,
    'mrr@10': top[0] === undefined ? 0 : 1 / top[0],
    first_relevant_rank: top[0] ?? null,
  };
}

const mean = (values: readonly number[]) =>
  values.reduce((sum, value) => sum + value, 0) / values.length;

function interval(differences: readonly number[]): [low: number, high: number] {
  const random = randomSequence(7);
  const means = Array.from({ length: 2000 }, () =>
    mean(differences.map(() => differences[Math.floor(random() * differences.length)] ?? 0)),
  ).sort((a, b) => a - b);
  return [means[50] ?? 0, means[1949] ?? 0];
}

export function finishedExperiment(
  blend: Blend,
  labels: readonly string[] = Object.keys(CONFIGS),
  seed = 58,
): ExperimentBody {
  const random = randomSequence(seed);
  const pick = (first: number): Rank => {
    const roll = random();
    if (roll < first) return 1;
    if (roll < first + 0.2) return 2 + Math.floor(random() * 2);
    return roll < first + 0.42 ? 4 + Math.floor(random() * 6) : null;
  };
  const distinct = (ranks: readonly Rank[]) => {
    const taken = new Set<number>();
    return ranks.map((rank) => {
      if (rank === null) return null;
      let free = rank;
      while (taken.has(free)) free += 1;
      taken.add(free);
      return free;
    });
  };
  const lift = { helps: 1, same: 0.1, hurts: -1.4 }[blend];
  const fuse = (keyword: Rank, vector: Rank, weight: number): Rank => {
    if (keyword === null && vector === null) return null;
    const a = keyword ?? (vector ?? 0) * 1.2 + 2.5;
    const b = vector ?? (keyword ?? 0) * 1.2 + 2.5;
    const blended = (1 - weight) * a + weight * b;
    const bonus = keyword !== null && vector !== null ? lift : lift * 0.2;
    return Math.max(1, Math.round(blended - bonus + (random() - 0.5) * 2));
  };

  const rows = Object.entries(QUERIES).flatMap(([category, queries]) =>
    queries.map((query) => {
      const relevant = 1 + Math.floor(random() * 2.4);
      const [first, second] = FIRST[category] ?? [0.5, 0.5];
      const raw = Array.from({ length: relevant }, () => [pick(first), pick(second)] as const);
      const keyword = distinct(raw.map(([rank]) => rank));
      const vector = distinct(raw.map(([, rank]) => rank));
      const fused = (weight: number) =>
        distinct(keyword.map((rank, index) => fuse(rank, vector[index] ?? null, weight)));
      const ranks: Record<string, Rank[]> = {
        Keyword: keyword,
        Vector: vector,
        'Hybrid RRF': fused(0.5),
        'Hybrid 0.5': fused(0.45),
        'Hybrid 0.7': fused(0.68),
      };
      return {
        category,
        query,
        by_variant: Object.fromEntries(labels.map((label) => [label, scores(ranks[label] ?? [])])),
      };
    }),
  );

  const column = (label: string, metric: 'ndcg@10' | 'recall@5' | 'recall@10' | 'mrr@10') =>
    rows.map((row) => row.by_variant[label]?.[metric] ?? 0);
  const quality = (label: string) => mean(column(label, 'ndcg@10'));
  const baseline = labels
    .filter((label) => CONFIGS[label]?.mode !== 'hybrid')
    .sort((a, b) => quality(b) - quality(a))[0];

  return {
    id: IDS[blend],
    name: 'RRF against weighted fusion',
    status: 'done',
    error: null,
    created_at: at(0, 11, 5),
    eval_set: {
      id: 'set-1',
      name: 'courier golden set',
      query_count: rows.length,
      source_id: SOURCE,
      source_name: 'courier',
    },
    progress: {
      done: rows.length * labels.length * PASSES,
      total: rows.length * labels.length * PASSES,
    },
    variants: labels.map((label) => {
      const base = baseline === undefined ? [] : column(baseline, 'ndcg@10');
      const differences = column(label, 'ndcg@10').map(
        (value, index) => value - (base[index] ?? 0),
      );
      const [low, high] = interval(differences);
      return {
        label,
        config: CONFIGS[label] ?? config('hybrid', 'rrf', null),
        metrics: {
          'recall@5': mean(column(label, 'recall@5')),
          'recall@10': mean(column(label, 'recall@10')),
          'mrr@10': mean(column(label, 'mrr@10')),
          'ndcg@10': quality(label),
        },
        latency_ms: LATENCY[label] ?? { p50: 10, p95: 20 },
        comparison:
          baseline === undefined || label === baseline
            ? null
            : {
                baseline,
                metric: 'ndcg@10',
                delta: mean(differences),
                ci_low: low,
                ci_high: high,
              },
      };
    }),
    per_query: rows.map((row, index) => ({ query_id: `q-${index}`, ...row })),
    by_category: Object.keys(QUERIES).map((category) => {
      const members = rows.filter((row) => row.category === category);
      return {
        category,
        query_count: members.length,
        by_variant: Object.fromEntries(
          labels.map((label) => [
            label,
            { 'ndcg@10': mean(members.map((row) => row.by_variant[label]?.['ndcg@10'] ?? 0)) },
          ]),
        ),
      };
    }),
  };
}

/** A time of day, some days ago, so that pages can say "Today". */
function at(daysAgo: number, hours: number, minutes: number): string {
  const date = new Date();
  date.setDate(date.getDate() - daysAgo);
  date.setHours(hours, minutes, 0, 0);
  return date.toISOString();
}

function unfinished(
  id: string,
  name: string,
  labels: readonly string[],
  rest: Partial<ExperimentBody>,
): ExperimentBody {
  return {
    id,
    name,
    status: 'queued',
    error: null,
    created_at: at(0, 14, 20),
    eval_set: {
      id: 'set-1',
      name: 'courier golden set',
      query_count: 48,
      source_id: SOURCE,
      source_name: 'courier',
    },
    progress: { done: 0, total: 48 * labels.length * PASSES },
    variants: labels.map((label) => ({
      label,
      config: CONFIGS[label] ?? config('hybrid', 'rrf', null),
      metrics: null,
      latency_ms: null,
      comparison: null,
    })),
    per_query: [],
    by_category: [],
    ...rest,
  };
}

/** Settings and a query that only survive when nothing on the way to Search rounds or decodes them. */
function exactExperiment(): ExperimentBody {
  const base = finishedExperiment('same', ['Keyword', 'Vector', 'Hybrid 0.7']);
  return {
    ...base,
    id: IDS.exact,
    name: 'A trace of vector',
    created_at: at(4, 10, 0),
    variants: base.variants.map((variant) =>
      variant.config.fusion === 'weighted'
        ? { ...variant, config: { ...variant.config, alpha: 0.003 } }
        : variant,
    ),
    per_query: base.per_query?.map((query, index) =>
      index === 0 ? { ...query, query: 'HTTP status for %2F' } : query,
    ),
  };
}

/** The same body with other labels, also ones that a plain object would lose. */
export function relabel(body: ExperimentBody, labels: Record<string, string>): ExperimentBody {
  const rename = (label: string) => labels[label] ?? label;
  // A null prototype keeps `__proto__` as an ordinary key, as JSON.parse does.
  const keys = <Score>(scores: Record<string, Score>) => {
    const renamed = Object.create(null) as Record<string, Score>;
    for (const [label, score] of Object.entries(scores)) renamed[rename(label)] = score;
    return renamed;
  };
  return {
    ...body,
    variants: body.variants.map((variant) => ({
      ...variant,
      label: rename(variant.label),
      comparison: variant.comparison && {
        ...variant.comparison,
        baseline: rename(variant.comparison.baseline),
      },
    })),
    per_query: body.per_query?.map((row) => ({ ...row, by_variant: keys(row.by_variant) })),
    by_category: body.by_category?.map((row) => ({ ...row, by_variant: keys(row.by_variant) })),
  };
}

/** What the app makes of a body that the server sent. */
export function parsed(body: ExperimentBody): Experiment {
  return v.parse(experimentSchema, JSON.parse(JSON.stringify(body)));
}

const THREE = ['Keyword', 'Vector', 'Hybrid RRF'];

export function sampleExperiments(): ExperimentBody[] {
  return [
    unfinished(IDS.running, 'Fusion strategies', THREE, {
      status: 'running',
      progress: { done: 300, total: 720 },
    }),
    finishedExperiment('helps'),
    { ...finishedExperiment('hurts'), name: 'The same on other data', created_at: at(1, 17, 48) },
    unfinished(IDS.failed, 'Candidate depth', THREE, {
      status: 'failed',
      error: 'The source has no chunk "src/courier/retry.py#backoff", which 2 queries need.',
      created_at: at(2, 16, 31),
    }),
    {
      ...finishedExperiment('same', ['Keyword', 'Vector']),
      name: 'First baseline',
      created_at: at(3, 9, 12),
    },
    exactExperiment(),
  ];
}

export function summarise(experiment: ExperimentBody): ExperimentSummary {
  const [best] = experiment.variants
    .flatMap(({ label, metrics }) => (metrics ? [{ label, 'ndcg@10': metrics['ndcg@10'] }] : []))
    .sort((a, b) => b['ndcg@10'] - a['ndcg@10']);
  return {
    id: experiment.id,
    name: experiment.name,
    status: experiment.status,
    created_at: experiment.created_at,
    eval_set_name: experiment.eval_set.name,
    variant_labels: experiment.variants.map(({ label }) => label),
    best: best ?? null,
  };
}

/** What the server makes of a submitted experiment: a queued one without results. */
export function queued(id: string, { name, variants }: NewExperiment): ExperimentBody {
  const experiment = unfinished(id, name, [], { created_at: new Date().toISOString() });
  return {
    ...experiment,
    progress: { done: 0, total: variants.length * 48 * PASSES },
    variants: variants.map(({ label, ...rest }) => ({
      label,
      config: rest,
      metrics: null,
      latency_ms: null,
      comparison: null,
    })),
  };
}
