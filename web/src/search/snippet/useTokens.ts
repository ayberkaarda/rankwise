import { useMemo } from 'react';

import type { Token } from './segments';
import { tokenize } from './tokenize';

/** A token becomes an element, so beyond this plain text is better than a page that stalls. */
const MAX_TOKENISED = 50_000;

/**
 * The tokens of `text` up to `end`. Nothing after the shown part is read, but everything before it is,
 * because only the start of a docstring tells that the lines in view belong to one.
 */
export function useTokens(text: string, end: number, lang: string | null): readonly Token[] {
  return useMemo(
    () => (lang && end <= MAX_TOKENISED ? tokenize(text.slice(0, end), lang) : []),
    [text, end, lang],
  );
}
