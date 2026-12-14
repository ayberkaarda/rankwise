import { useMemo, useSyncExternalStore } from 'react';

import type { Token } from './segments';

type Tokenize = (text: string, lang: string) => Token[];

let tokenize: Tokenize | null = null;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();

/** Fetch the grammars. Code reads correctly without them, so a failure only leaves it unstyled. */
export function loadTokenizer(): Promise<void> {
  loading ??= import('./grammars').then(
    (module) => {
      tokenize = module.tokenize;
      for (const listener of listeners) listener();
    },
    () => {
      loading = null;
    },
  );
  return loading;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  void loadTokenizer();
  return () => {
    listeners.delete(listener);
  };
}

const NO_TOKENS: readonly Token[] = [];

/** Tokenising is synchronous. Beyond this, plain text at once is better than styled text later. */
const MAX_TOKENISED = 50_000;

/**
 * The tokens of `text` up to `end`. Nothing after the shown part is read, but everything before it is,
 * because only the start of a docstring tells that the lines in view belong to one.
 */
export function useTokens(text: string, end: number, lang: string | null): readonly Token[] {
  const run = useSyncExternalStore(subscribe, () => tokenize);
  return useMemo(
    () => (run && lang && end <= MAX_TOKENISED ? run(text.slice(0, end), lang) : NO_TOKENS),
    [run, text, end, lang],
  );
}
