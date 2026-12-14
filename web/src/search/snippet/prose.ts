import type { Range } from './segments';

/** A part of a document that is laid out on its own. Lines are indexes, `to` exclusive. */
export interface ProseBlock {
  kind: 'heading' | 'paragraph' | 'item' | 'preformatted';
  from: number;
  to: number;
  /** Leading spaces of a list item, so nested lists stay readable. */
  indent: number;
}

const FENCE = /^\s*(`{3,}|~{3,})/;
const HEADING = /^ {0,3}#{1,6}(\s|$)/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s/;

/**
 * Find the blocks of a document, so that hard-wrapped lines flow again while lists, tables and code keep
 * their shape. The text itself is never changed, because matched spans count from its start.
 */
export function proseBlocks(
  text: string,
  lines: readonly Range[],
  markdown: boolean,
): ProseBlock[] {
  const blocks: ProseBlock[] = [];
  let open: ProseBlock | null = null;
  let fence: string | null = null;

  const start = (kind: ProseBlock['kind'], from: number, to = from + 1, indent = 0) => {
    open = { kind, from, to, indent };
    blocks.push(open);
  };

  for (const [index, range] of lines.entries()) {
    const line = text.slice(range.start, range.end);
    const current = open as ProseBlock | null;
    const marker = markdown ? FENCE.exec(line)?.[1] : undefined;

    if (fence !== null && current) {
      if (marker?.startsWith(fence)) {
        fence = null;
        open = null;
      } else {
        current.to = index + 1;
      }
    } else if (marker) {
      // The block is the code alone. Its look says what the fence says in plain text.
      start('preformatted', index + 1, index + 1);
      fence = marker;
    } else if (!line.trim()) {
      open = null;
    } else if (markdown && HEADING.test(line)) {
      start('heading', index);
      open = null;
    } else if (markdown && line.trimStart().startsWith('|')) {
      if (current?.kind === 'preformatted') current.to = index + 1;
      else start('preformatted', index);
    } else if (ITEM.test(line)) {
      start('item', index, index + 1, ITEM.exec(line)?.[1]?.length);
    } else if (current && current.kind !== 'preformatted') {
      current.to = index + 1;
    } else {
      start('paragraph', index);
    }
  }
  return blocks.filter((block) => block.from < block.to);
}
