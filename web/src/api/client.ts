import * as v from 'valibot';

import {
  acceptedSchema,
  errorBodySchema,
  evalSetListSchema,
  evalSetSchema,
  type EvalSet,
  type EvalSetSummary,
  type Experiment,
  experimentListSchema,
  experimentSchema,
  type ExperimentSummary,
  type FusionMethod,
  type SearchMode,
  type SearchResponse,
  searchResponseSchema,
  type Source,
  sourceListSchema,
  type SourceProgress,
  sourceProgressSchema,
  type VariantConfig,
} from './schemas';

/** Any failed call: the API's own error, a server that did not answer, or a body of another shape. */
export class ApiError extends Error {
  readonly code: string;
  readonly status: number | null;

  constructor(code: string, message: string, status: number | null = null) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
  }

  /** Asking again cannot help: the request or the answer itself is wrong. */
  get isFinal(): boolean {
    if (this.code === 'invalid_response') return true;
    const { status } = this;
    return status !== null && status >= 400 && status < 500 && ![408, 425, 429].includes(status);
  }
}

async function request<Schema extends v.GenericSchema>(
  schema: Schema,
  path: string,
  init: RequestInit,
): Promise<v.InferOutput<Schema>> {
  let response: Response;
  let body: unknown;
  try {
    response = await fetch(`/api${path}`, init);
    body = await response.json().catch(() => null);
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new ApiError(
      'network_error',
      'The server did not answer. Check that the API is running.',
    );
  }
  init.signal?.throwIfAborted();

  if (!response.ok) {
    const parsed = v.safeParse(errorBodySchema, body);
    if (parsed.success) {
      const { code, message } = parsed.output.error;
      throw new ApiError(code, message, response.status);
    }
    // The proxy answers with an HTML page when the API itself is down.
    const message =
      response.status === 413
        ? 'The file is larger than the server accepts.'
        : 'The API is not reachable right now. It may still be starting.';
    throw new ApiError(`http_${response.status}`, message, response.status);
  }

  const parsed = v.safeParse(schema, body);
  if (!parsed.success) {
    const where = v.getDotPath(parsed.issues[0]);
    throw new ApiError(
      'invalid_response',
      `The API answered in a form this page does not understand${where === null ? '' : ` (${where})`}.`,
      response.status,
    );
  }
  return parsed.output;
}

export interface SearchRequest {
  q: string;
  k: number;
  mode: SearchMode;
  fusion: FusionMethod;
  alpha: number;
  source: string | null;
}

export function search(params: SearchRequest, signal: AbortSignal): Promise<SearchResponse> {
  const query = new URLSearchParams({ q: params.q, k: String(params.k), mode: params.mode });
  if (params.mode === 'hybrid') {
    query.set('fusion', params.fusion);
    if (params.fusion === 'weighted') query.set('alpha', String(params.alpha));
  }
  if (params.source !== null) query.set('source', params.source);
  return request(searchResponseSchema, `/search?${query.toString()}`, { signal });
}

export async function listSources(signal: AbortSignal): Promise<Source[]> {
  return (await request(sourceListSchema, '/sources', { signal })).items;
}

export function getSourceProgress(id: string, signal: AbortSignal): Promise<SourceProgress> {
  return request(sourceProgressSchema, `/sources/${encodeURIComponent(id)}/status`, { signal });
}

export async function addRepository(uri: string): Promise<void> {
  await request(acceptedSchema, '/sources', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ kind: 'repo', uri }),
  });
}

export async function uploadDocument(file: File): Promise<void> {
  const body = new FormData();
  body.set('file', file);
  await request(acceptedSchema, '/sources', { method: 'POST', body });
}

export async function listEvalSets(signal: AbortSignal): Promise<EvalSetSummary[]> {
  return (await request(evalSetListSchema, '/eval-sets', { signal })).items;
}

/** The first query set, or null when none is loaded. */
export async function getFirstEvalSet(signal: AbortSignal): Promise<EvalSet | null> {
  const [first] = await listEvalSets(signal);
  if (!first) return null;
  return request(evalSetSchema, `/eval-sets/${encodeURIComponent(first.id)}`, { signal });
}

export async function listExperiments(signal: AbortSignal): Promise<ExperimentSummary[]> {
  return (await request(experimentListSchema, '/experiments', { signal })).items;
}

export function getExperiment(id: string, signal: AbortSignal): Promise<Experiment> {
  return request(experimentSchema, `/experiments/${encodeURIComponent(id)}`, { signal });
}

export interface NewExperiment {
  name: string;
  eval_set_id: string;
  variants: ({ label: string } & VariantConfig)[];
}

/** Queue an experiment and return its id. */
export async function startExperiment(experiment: NewExperiment): Promise<string> {
  const { id } = await request(acceptedSchema, '/experiments', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(experiment),
  });
  return id;
}

/** Why an experiment was not accepted, with what to do about it. */
export function startProblem(reason: unknown): string {
  const error = toApiError(reason);
  return error.status === 429
    ? 'Too many experiments are waiting. Try again when one of them is done.'
    : error.message;
}

/** Why a source was not accepted, with what to do about it. */
export function submitProblem(reason: unknown): string {
  const error = toApiError(reason);
  if (error.status === 429) {
    return 'Too many sources are waiting to be indexed. Try again when one of them is done.';
  }
  if (error.status === 507) {
    return 'The server has no room left for uploaded documents. Add the document as part of a Git repository, or ask whoever runs the server to make room.';
  }
  return error.message;
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError('unexpected_error', error instanceof Error ? error.message : String(error));
}
