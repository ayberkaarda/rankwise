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

const searchMode = v.picklist(['keyword', 'vector', 'hybrid']);
const fusionMethod = v.picklist(['rrf', 'weighted']);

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
    matched_spans: v.array(v.tuple([count, count])),
  }),
});

export const searchResponseSchema = v.object({
  query: v.string(),
  mode: searchMode,
  fusion: v.nullable(fusionMethod),
  k: count,
  alpha: v.nullable(v.pipe(v.number(), v.minValue(0), v.maxValue(1))),
  rrf_k: v.nullable(count),
  candidates: count,
  timings_ms: v.object({
    embed: v.nullable(v.number()),
    keyword: v.nullable(v.number()),
    vector: v.nullable(v.number()),
    fuse: v.nullable(v.number()),
    total: v.number(),
  }),
  results: v.array(searchResultSchema),
});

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
export type SearchMode = v.InferOutput<typeof searchMode>;
export type FusionMethod = v.InferOutput<typeof fusionMethod>;
export type SearchResult = v.InferOutput<typeof searchResultSchema>;
export type SearchResponse = v.InferOutput<typeof searchResponseSchema>;
export type EvalSet = v.InferOutput<typeof evalSetSchema>;
