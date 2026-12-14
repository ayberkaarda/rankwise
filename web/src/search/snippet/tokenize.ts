import { tokenizeCode } from './code';
import { tokenizeMarkdown } from './markdown';
import type { Token } from './segments';

/** The marks and words to set apart in a chunk. A language without rules stays plain. */
export function tokenize(text: string, lang: string): Token[] {
  return lang === 'markdown' ? tokenizeMarkdown(text) : tokenizeCode(text, lang);
}
