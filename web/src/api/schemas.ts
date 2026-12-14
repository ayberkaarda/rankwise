import * as v from 'valibot';

/**
 * The response shapes of the HTTP API. Every response passes through one of these before the rest of
 * the app sees it. Unknown extra fields are dropped, so the API can grow without breaking the app.
 */

const count = v.pipe(v.number(), v.integer(), v.minValue(0));
const rank = v.pipe(v.number(), v.integer(), v.minValue(1));
const score = v.pipe(v.number(), v.finite());

export const errorBodySchema = v.object({
  error: v.object({ code: v.string(), message: v.string() }),
});

const sourceStatus = v.picklist(['queued', 'running', 'ready', 'failed']);

export const sourceSchema = v.object({
  id: v.string(),
  kind: v.picklist(['doc', 'repo']),
  uri: v.string(),
  name: v.string(),
  commit_sha: v.nullable(v.string()),
  ingested_at: v.nullable(v.string()),
  status: sourceStatus,
  error: v.nullable(v.string()),
  chunk_count: count,
  languages: v.record(v.string(), count),
});

export const sourceListSchema = v.object({ items: v.array(sourceSchema) });

export const sourceProgressSchema = v.object({
  id: v.string(),
  status: sourceStatus,
  stage: v.nullable(v.picklist(['fetch', 'parse', 'embed', 'store'])),
  processed: count,
  total: count,
  error: v.nullable(v.string()),
  chunks_by_kind: v.record(v.string(), count),
});

export const acceptedSchema = v.object({ id: v.string(), status: v.string() });

const searchResultSchema = v.object({
  rank,
  chunk_key: v.string(),
  source_id: v.string(),
  source_name: v.string(),
  path: v.string(),
  lang: v.nullable(v.string()),
  symbol: v.nullable(v.string()),
  kind: v.string(),
  start_line: count,
  end_line: count,
  text: v.string(),
  context_header: v.string(),
  score,
  explain: v.object({
    keyword: v.nullable(v.object({ rank, score, contribution: v.nullable(score) })),
    vector: v.nullable(v.object({ rank, similarity: score, contribution: v.nullable(score) })),
    fused_score: v.nullable(score),
    matched_terms: v.array(v.string()),
    // A span that does not fit the text is dropped where the text is drawn, not a reason to fail.
    matched_spans: v.array(v.tuple([v.number(), v.number()])),
  }),
});

const stage = v.nullable(v.number());

const searchFields = {
  query: v.string(),
  k: count,
  candidates: rank,
  timings_ms: v.object({
    embed: stage,
    keyword: stage,
    vector: stage,
    fuse: stage,
    explain: v.optional(stage, null),
    total: v.number(),
  }),
  results: v.array(searchResultSchema),
};

const rrfSchema = v.object({
  ...searchFields,
  mode: v.literal('hybrid'),
  fusion: v.literal('rrf'),
  rrf_k: rank,
});

const weightedSchema = v.object({
  ...searchFields,
  mode: v.literal('hybrid'),
  fusion: v.literal('weighted'),
  alpha: v.pipe(v.number(), v.minValue(0), v.maxValue(1)),
});

const singleSchema = v.object({
  ...searchFields,
  mode: v.picklist(['keyword', 'vector']),
  fusion: v.null(),
});

/** Every number that an explanation is drawn from must be there. None is ever made up. */
function isExplained({ mode, results }: SearchResponse): boolean {
  return results.every(({ explain: { keyword, vector, fused_score: fused } }) => {
    if (mode === 'keyword') return keyword !== null && vector === null;
    if (mode === 'vector') return vector !== null && keyword === null;
    const sides = [keyword, vector].filter((side) => side !== null);
    return (
      fused !== null && sides.length > 0 && sides.every(({ contribution }) => contribution !== null)
    );
  });
}

export const searchResponseSchema = v.pipe(
  v.variant('mode', [v.variant('fusion', [rrfSchema, weightedSchema]), singleSchema]),
  v.check(isExplained, 'The explanation does not fit the search mode.'),
  v.check(
    ({ results }) => results.every((result, index) => result.rank === index + 1),
    'Ranks must count up from 1.',
  ),
);

export const evalSetListSchema = v.object({
  items: v.array(
    v.object({ id: v.string(), name: v.string(), description: v.string(), query_count: count }),
  ),
});

export const evalSetSchema = v.object({
  id: v.string(),
  name: v.string(),
  queries: v.array(v.object({ id: v.string(), query: v.string(), category: v.string() })),
});

const experimentStatus = v.picklist(['queued', 'running', 'done', 'failed']);
const share = v.pipe(v.number(), v.minValue(0), v.maxValue(1));
const optional = <Schema extends v.GenericSchema>(schema: Schema) =>
  v.optional(v.nullable(schema), null);

export const experimentListSchema = v.object({
  items: v.array(
    v.object({
      id: v.string(),
      name: v.string(),
      status: experimentStatus,
      created_at: v.string(),
      eval_set_name: v.string(),
      variant_labels: v.array(v.string()),
      best: v.nullable(v.object({ label: v.string(), 'ndcg@10': share })),
    }),
  ),
});

/** A setting that the mode does not use is null or missing. */
const variantConfigSchema = v.pipe(
  v.object({
    mode: v.picklist(['keyword', 'vector', 'hybrid']),
    fusion: optional(v.picklist(['rrf', 'weighted'])),
    alpha: optional(share),
    rrf_k: optional(rank),
    candidates: optional(rank),
    ef_search: optional(rank),
  }),
  v.check(
    ({ mode, fusion, alpha }) =>
      mode !== 'hybrid' || fusion === 'rrf' || (fusion === 'weighted' && alpha !== null),
    'A hybrid variant needs its fusion settings.',
  ),
);

const variantSchema = v.object({
  label: v.string(),
  config: variantConfigSchema,
  // There are no measurements until the experiment is done.
  metrics: optional(
    v.object({ 'recall@5': share, 'recall@10': share, 'mrr@10': share, 'ndcg@10': share }),
  ),
  latency_ms: optional(v.object({ p50: score, p95: score })),
  comparison: optional(
    v.object({
      baseline: v.string(),
      metric: v.literal('ndcg@10'),
      delta: score,
      ci_low: score,
      ci_high: score,
    }),
  ),
});

const queryScoreSchema = v.object({ 'ndcg@10': share, first_relevant_rank: v.nullable(rank) });

export const experimentSchema = v.pipe(
  v.object({
    id: v.string(),
    name: v.string(),
    status: experimentStatus,
    error: v.nullable(v.string()),
    created_at: v.string(),
    eval_set: v.object({
      id: v.string(),
      name: v.string(),
      query_count: count,
      source_id: v.string(),
      source_name: v.string(),
    }),
    progress: v.object({ done: count, total: count }),
    variants: v.array(variantSchema),
    per_query: v.optional(
      v.array(
        v.object({
          query_id: v.string(),
          query: v.string(),
          category: v.string(),
          by_variant: v.record(v.string(), queryScoreSchema),
        }),
      ),
      [],
    ),
    by_category: v.optional(
      v.array(
        v.object({
          category: v.string(),
          query_count: count,
          by_variant: v.record(v.string(), v.object({ 'ndcg@10': share })),
        }),
      ),
      [],
    ),
  }),
  v.check(
    ({ status, variants, per_query: queries, by_category: categories }) =>
      status !== 'done' ||
      (variants.length > 0 &&
        variants.every(
          ({ label, metrics, latency_ms: latency }) =>
            metrics !== null &&
            latency !== null &&
            [...queries, ...categories].every(({ by_variant: scores }) => label in scores),
        )),
    'A finished experiment must have every measurement.',
  ),
);

export type Source = v.InferOutput<typeof sourceSchema>;
export type SourceProgress = v.InferOutput<typeof sourceProgressSchema>;
export type SearchMode = 'keyword' | 'vector' | 'hybrid';
export type FusionMethod = 'rrf' | 'weighted';
export type SearchResult = v.InferOutput<typeof searchResultSchema>;
export type SearchResponse = v.InferOutput<
  typeof rrfSchema | typeof weightedSchema | typeof singleSchema
>;
export type EvalSetSummary = v.InferOutput<typeof evalSetListSchema>['items'][number];
export type ExperimentSummary = v.InferOutput<typeof experimentListSchema>['items'][number];
export type Experiment = v.InferOutput<typeof experimentSchema>;
export type VariantConfig = v.InferOutput<typeof variantConfigSchema>;
export type EvalSet = v.InferOutput<typeof evalSetSchema>;
