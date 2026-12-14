import type { SearchRequest } from '../api/client';

/** Everything that decides a search. It lives in the URL, so a ranking can be linked to. */
export type SearchParams = SearchRequest;

export const RESULT_COUNTS = [10, 20, 50] as const;

const DEFAULTS: SearchParams = {
  q: '',
  k: 10,
  mode: 'hybrid',
  fusion: 'rrf',
  alpha: 0.5,
  source: null,
};

/**
 * Read a raw query string. The text and the balance stay exactly as they are, because an experiment links
 * to the very search that it measured.
 */
export function parseParams(search: string): SearchParams {
  const query = new URLSearchParams(search);
  const mode = query.get('mode');
  const k = Number(query.get('k'));
  const alpha = Number(query.get('alpha')?.trim() || Number.NaN);
  const text = query.get('q') ?? '';
  return {
    q: text.trim() ? text : '',
    k: RESULT_COUNTS.find((count) => count === k) ?? DEFAULTS.k,
    mode: mode === 'keyword' || mode === 'vector' ? mode : DEFAULTS.mode,
    fusion: query.get('fusion') === 'weighted' ? 'weighted' : DEFAULTS.fusion,
    alpha: alpha >= 0 && alpha <= 1 ? alpha : DEFAULTS.alpha,
    source: query.get('source') || null,
  };
}

/** The page address for a search. Default values are left out to keep links short. */
export function searchHref(params: SearchParams): string {
  const query = new URLSearchParams();
  if (params.q) query.set('q', params.q);
  if (params.mode !== DEFAULTS.mode) query.set('mode', params.mode);
  if (params.fusion !== DEFAULTS.fusion) query.set('fusion', params.fusion);
  if (params.alpha !== DEFAULTS.alpha) query.set('alpha', String(params.alpha));
  if (params.source !== null) query.set('source', params.source);
  if (params.k !== DEFAULTS.k) query.set('k', String(params.k));
  const text = query.toString();
  return text ? `/?${text}` : '/';
}

/** Identifies the request a search makes. Settings that the API ignores in this mode do not count. */
export function requestKey({ q, k, mode, fusion, alpha, source }: SearchParams): string {
  const fused = mode === 'hybrid';
  const weighted = fused && fusion === 'weighted';
  return JSON.stringify([q, k, mode, fused && fusion, weighted && alpha, source]);
}
