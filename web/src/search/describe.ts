import type { SearchResult } from '../api/schemas';
import { languageName } from '../lib/format';

/**
 * Identifies a result within and across responses. A chunk key is only unique within its source, so two
 * forks of one repository share theirs.
 */
export function resultId({ source_id: source, chunk_key: key }: SearchResult): string {
  return `${source} ${key}`;
}

export function isProseChunk(kind: string): boolean {
  return kind === 'section' || kind === 'paragraph';
}

/** The symbol or heading, or the file name for text above the first heading. */
export function titleOf({ symbol, path, kind, chunk_key: key }: SearchResult): string {
  const title = symbol ?? path.split('/').at(-1) ?? path;
  // A section that is too long for one chunk continues in paragraphs, numbered at the end of the key.
  const part = kind === 'paragraph' ? /#(\d+)$/.exec(key)?.[1] : undefined;
  return part ? `${title}, part ${part}` : title;
}

/** "Python method", "Markdown section". */
export function kindOf({ lang, path, kind }: SearchResult): string {
  // PDF text is extracted to plain text, but readers know the file as a PDF.
  const name = path.toLowerCase().endsWith('.pdf') ? 'PDF' : lang ? languageName(lang) : '';
  return `${name} ${kind}`.trim();
}
