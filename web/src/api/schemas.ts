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

export type Source = v.InferOutput<typeof sourceSchema>;
export type SourceProgress = v.InferOutput<typeof sourceProgressSchema>;
export type SearchMode = 'keyword' | 'vector' | 'hybrid';
export type FusionMethod = 'rrf' | 'weighted';
export type SearchResult = v.InferOutput<typeof searchResultSchema>;
export type SearchResponse = v.InferOutput<
  typeof rrfSchema | typeof weightedSchema | typeof singleSchema
>;
export type EvalSet = v.InferOutput<typeof evalSetSchema>;
