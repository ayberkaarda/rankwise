import type { NewExperiment } from '../api/client';
import type { SearchResponse, SearchResult, Source, SourceProgress } from '../api/schemas';
import { CORPUS, unmark } from './corpus';
import { queued, sampleExperiments, SOURCE as COURIER, summarise } from './experiments';

/**
 * Answers API calls from memory, with the fusion formulas of the real backend, so the numbers on a page
 * under test agree with each other. Unit tests put it behind `fetch`, the browser test behind a route.
 */
export interface MockReply {
  status: number;
  body: unknown;
  headers?: Record<string, string>;
}

/** The token of the mock. */
export const TOKEN = 'a-token-for-tests-only-0001';
const MAX_WRONG_TOKENS = 10;

const FIELD_GUIDE = '0b6f3c52-5f0e-4d53-9a39-8d4f6ad0c002';
const GATEHOUSE = '0b6f3c52-5f0e-4d53-9a39-8d4f6ad0c003';
const LEDGERLINE = '0b6f3c52-5f0e-4d53-9a39-8d4f6ad0c004';
const OLD_WIKI = '0b6f3c52-5f0e-4d53-9a39-8d4f6ad0c005';

const RRF_K = 60;
const CANDIDATES = 50;
/** The lowest and highest raw score among the candidates of each side, for min-max scaling. */
const KEYWORD_RANGE = [0.031, 0.512] as const;
const VECTOR_RANGE = [0.588, 0.842] as const;

type SearchSettings =
  | { mode: 'hybrid'; fusion: 'rrf'; rrf_k: number }
  | { mode: 'hybrid'; fusion: 'weighted'; alpha: number }
  | { mode: 'keyword' | 'vector'; fusion: null };

function scaled(value: number, [low, high]: readonly [number, number]): number {
  return (value - low) / (high - low);
}

export function searchResponse(query: URLSearchParams): SearchResponse {
  const mode = (query.get('mode') ?? 'hybrid') as SearchResponse['mode'];
  const hybrid = mode === 'hybrid';
  const fusion = hybrid ? ((query.get('fusion') ?? 'rrf') as 'rrf' | 'weighted') : null;
  const alpha = fusion === 'weighted' ? Number(query.get('alpha') ?? 0.5) : null;
  const k = Number(query.get('k') ?? 10);
  const sourceId = query.get('source');
  const words = (query.get('q') ?? '').toLowerCase().split(/\s+/);
  const known = words.some((word) => CORPUS.some(({ terms }) => terms.includes(word)));

  const results = CORPUS.flatMap((entry): Omit<SearchResult, 'rank'>[] => {
    const source_id = entry.source === 'courier' ? COURIER : FIELD_GUIDE;
    if (sourceId !== null && sourceId !== source_id) return [];
    const keyword = mode === 'vector' || !known ? null : entry.keyword;
    const vector = mode === 'keyword' ? null : entry.vector;
    if (!keyword && !vector) return [];

    const contribution = (side: 'keyword' | 'vector'): number | null => {
      const hit = side === 'keyword' ? keyword : vector;
      if (!hit || !hybrid) return null;
      if (alpha === null) return 1 / (RRF_K + hit[0]);
      return side === 'keyword'
        ? (1 - alpha) * scaled(hit[1], KEYWORD_RANGE)
        : alpha * scaled(hit[1], VECTOR_RANGE);
    };
    const parts = { keyword: contribution('keyword'), vector: contribution('vector') };
    const fused = (parts.keyword ?? 0) + (parts.vector ?? 0);
    const { text, spans } = unmark(entry.marked);
    return [
      {
        chunk_key: entry.key,
        source_id,
        source_name: entry.source,
        path: entry.path,
        lang: entry.lang,
        symbol: entry.symbol,
        kind: entry.kind,
        start_line: entry.startLine,
        end_line: entry.startLine + text.split('\n').length - 1,
        text,
        context_header: entry.header,
        score: hybrid ? fused : (keyword?.[1] ?? vector?.[1] ?? 0),
        explain: {
          keyword: keyword && {
            rank: keyword[0],
            score: keyword[1],
            contribution: parts.keyword,
          },
          vector: vector && {
            rank: vector[0],
            similarity: vector[1],
            contribution: parts.vector,
          },
          fused_score: hybrid ? fused : null,
          matched_terms: known ? entry.terms : [],
          matched_spans: known ? spans : [],
        },
      },
    ];
  });
  let settings: SearchSettings = { mode: 'hybrid', fusion: 'rrf', rrf_k: RRF_K };
  if (alpha !== null) settings = { mode: 'hybrid', fusion: 'weighted', alpha };
  if (mode !== 'hybrid') settings = { mode, fusion: null };
  results.sort((a, b) => b.score - a.score || (a.chunk_key < b.chunk_key ? -1 : 1));

  return {
    ...settings,
    query: query.get('q') ?? '',
    k,
    candidates: CANDIDATES,
    timings_ms: {
      embed: mode === 'keyword' ? null : 6.2,
      keyword: mode === 'vector' ? null : 4.1,
      vector: mode === 'keyword' ? null : 3.4,
      fuse: hybrid ? 0.2 : null,
      explain: 1.1,
      total: hybrid ? 11.7 : mode === 'vector' ? 10.9 : 5.4,
    },
    results: results.slice(0, k).map((result, index) => ({ rank: index + 1, ...result })),
  };
}

function repository(id: string, name: string, rest: Partial<Source>): Source {
  return {
    id,
    kind: 'repo',
    uri: `https://git.example.com/acme/${name}.git`,
    name,
    commit_sha: null,
    ingested_at: null,
    status: 'queued',
    error: null,
    chunk_count: 0,
    languages: {},
    ...rest,
  };
}

const KINDS = { function: 412, method: 388, class: 96, section: 141, paragraph: 23 };

export class MockApi {
  sources: Source[];
  experiments = sampleExperiments();
  /** Most tests are about the pages, so they start with a session. */
  signedIn = true;
  private wrongTokens = 0;
  private readonly progress = new Map<string, Partial<SourceProgress>>();

  constructor(now = new Date()) {
    const today = new Date(now);
    today.setHours(10, 42, 0, 0);
    this.sources = [
      repository(GATEHOUSE, 'gatehouse', { status: 'running' }),
      repository(COURIER, 'courier', {
        status: 'ready',
        commit_sha: '9f3c1ab2d4e6f8091a2b3c4d5e6f708192a3b4c5',
        ingested_at: today.toISOString(),
        chunk_count: 1284,
        languages: { python: 610, go: 342, typescript: 248, markdown: 84 },
      }),
      {
        ...repository(FIELD_GUIDE, 'http-field-guide.pdf', {
          status: 'ready',
          ingested_at: new Date(today.getTime() - 3 * 24 * 3600 * 1000).toISOString(),
          chunk_count: 318,
          languages: { text: 318 },
        }),
        kind: 'doc',
        uri: 'http-field-guide.pdf',
      },
      repository(LEDGERLINE, 'ledgerline', {}),
      repository(OLD_WIKI, 'old-wiki', {
        status: 'failed',
        error: 'Could not clone: repository not found.',
      }),
    ];
    this.progress.set(GATEHOUSE, {
      stage: 'embed',
      processed: 636,
      total: 1060,
      chunks_by_kind: KINDS,
    });
    this.progress.set(COURIER, { chunks_by_kind: { ...KINDS, function: 636 } });
    this.progress.set(FIELD_GUIDE, { chunks_by_kind: { section: 41, paragraph: 277 } });
  }

  /** Let the worker finish a source. */
  finish(name: string) {
    this.sources = this.sources.map((source) =>
      source.name === name
        ? { ...source, status: 'ready', chunk_count: 1060, languages: { go: 1060 } }
        : source,
    );
  }

  /** Let a source be ready although the worker could not read all of its files. */
  finishPartly(name: string, error: string) {
    this.finish(name);
    this.sources = this.sources.map((source) =>
      source.name === name ? { ...source, error } : source,
    );
  }

  /** Let the worker give up on a source. */
  fail(name: string) {
    this.sources = this.sources.map((source) =>
      source.name === name ? { ...source, status: 'failed' } : source,
    );
  }

  handle(method: string, url: URL, body: string | null = null): MockReply {
    const path = url.pathname.replace(/^\/api/, '');
    if (path === '/session') return this.session(method, body);
    if (!this.signedIn) {
      const error = { code: 'unauthenticated', message: 'Sign in first' };
      return { status: 401, body: { error } };
    }
    if (path === '/search') return ok(searchResponse(url.searchParams));
    if (path === '/sources' && method === 'GET') return ok({ items: this.sources });
    if (path === '/sources' && method === 'POST') return this.add(body);
    const id = /^\/sources\/([^/]+)\/status$/.exec(path)?.[1];
    const source = this.sources.find((candidate) => candidate.id === id);
    if (source) {
      return ok({
        id: source.id,
        status: source.status,
        stage: null,
        processed: 0,
        total: 0,
        error: source.error,
        chunks_by_kind: {},
        ...this.progress.get(source.id),
      });
    }
    if (path === '/experiments' && method === 'GET') {
      return ok({ items: this.experiments.map(summarise) });
    }
    if (path === '/experiments' && method === 'POST') {
      const id = `7d1f4a60-0000-4000-9000-${String(this.experiments.length).padStart(12, '0')}`;
      const experiment = queued(id, JSON.parse(body ?? '') as NewExperiment);
      this.experiments = [experiment, ...this.experiments];
      return { status: 202, body: { id, status: 'queued' } };
    }
    const wanted = /^\/experiments\/([^/]+)$/.exec(path)?.[1];
    const experiment = this.experiments.find((candidate) => candidate.id === wanted);
    if (experiment) return ok(experiment);
    if (path === '/eval-sets') {
      return ok({
        items: [{ id: 'set-1', name: 'courier golden set', description: '', query_count: 48 }],
      });
    }
    if (path === '/eval-sets/set-1') {
      return ok({
        id: 'set-1',
        name: 'courier golden set',
        description: '',
        queries: EVAL_QUERIES,
      });
    }
    return { status: 404, body: { error: { code: 'not_found', message: 'Not Found' } } };
  }

  private session(method: string, body: string | null): MockReply {
    if (method === 'GET') return ok({ signed_in: this.signedIn });
    if (method === 'DELETE') {
      this.signedIn = false;
      return { status: 204, body: null };
    }
    if ((JSON.parse(body ?? '') as { token: string }).token !== TOKEN) {
      if (this.wrongTokens >= MAX_WRONG_TOKENS) {
        const error = { code: 'too_many_attempts', message: 'Too many wrong tokens' };
        return { status: 429, body: { error }, headers: { 'Retry-After': '42' } };
      }
      this.wrongTokens += 1;
      const error = { code: 'invalid_token', message: 'This token is not valid' };
      return { status: 401, body: { error } };
    }
    this.signedIn = true;
    return { status: 204, body: null };
  }

  private add(body: string | null): MockReply {
    let uri: string | undefined;
    try {
      uri = (JSON.parse(body ?? '') as { uri?: string }).uri;
    } catch {
      // A file upload: the body is multipart, not JSON.
    }
    const existing = this.sources.find((source) => source.uri === uri);
    const id = existing?.id ?? `0b6f3c52-5f0e-4d53-9a39-${this.sources.length}`.padEnd(36, '0');
    if (existing) Object.assign(existing, { status: 'queued', error: null });
    else if (uri) {
      const name =
        uri
          .split('/')
          .at(-1)
          ?.replace(/\.git$/, '') ?? uri;
      this.sources = [...this.sources, repository(id, name, { uri })];
    } else {
      this.sources = [
        ...this.sources,
        { ...repository(id, 'notes.md', { uri: 'notes.md' }), kind: 'doc' },
      ];
    }
    return { status: 202, body: { id, status: 'queued' } };
  }
}

const EVAL_QUERIES = [
  { query: 'retry with exponential backoff', category: 'task' },
  { query: 'stop calling a failing server', category: 'task' },
  { query: 'ConnectionPool', category: 'identifier' },
  { query: 'what happens when the server is slow', category: 'concept' },
].map((entry, index) => ({ id: `q-${index}`, relevant_chunk_keys: ['x'], ...entry }));

function ok(body: unknown): MockReply {
  return { status: 200, body };
}
