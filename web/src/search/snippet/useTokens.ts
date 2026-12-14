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

export function useTokens(text: string, lang: string | null): readonly Token[] {
  const run = useSyncExternalStore(subscribe, () => tokenize);
  return useMemo(() => (run && lang ? run(text, lang) : NO_TOKENS), [run, text, lang]);
}
