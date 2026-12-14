import { firstEndingAfter, type Range } from './segments';

/** A part of a document that is laid out on its own. Lines are indexes, `to` exclusive. */
export interface ProseBlock {
  kind: 'heading' | 'paragraph' | 'item' | 'preformatted';
  from: number;
  to: number;
  /** Leading spaces of a list item, so nested lists stay readable. */
  indent: number;
}

const FENCE = /^\s*(`{3,}|~{3,})/;

/**
 * The marks of a fence line and what follows them. After backticks, another backtick means code within a
 * sentence. That is checked apart from the expression, which would try every split of a long row of them.
 */
function fenceIn(line: string): { marks: string; info: string } | null {
  const match = FENCE.exec(line);
  const marks = match?.[1];
  if (!match || !marks) return null;
  const info = line.slice(match[0].length);
  return marks.startsWith('`') && info.includes('`') ? null : { marks, info };
}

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
  matches: readonly Range[],
): ProseBlock[] {
  const blocks: ProseBlock[] = [];
  let open: ProseBlock | null = null;
  let fence: string | null = null;

  const start = (kind: ProseBlock['kind'], from: number, to = from + 1, indent = 0) => {
    open = { kind, from, to, indent };
    blocks.push(open);
  };

  const isMatched = (line: Range) => {
    const match = matches[firstEndingAfter(matches, line.start)];
    return match !== undefined && match.start < line.end;
  };

  for (const [index, range] of lines.entries()) {
    const line = text.slice(range.start, range.end);
    const current = open as ProseBlock | null;
    const marker = markdown ? fenceIn(line) : null;

    if (fence !== null && current) {
      const closes = marker?.marks.startsWith(fence) && !marker.info.trim();
      if (!closes || isMatched(range)) current.to = index + 1;
      if (closes) {
        fence = null;
        open = null;
      }
    } else if (marker) {
      // The look of the block says what the fence does, so the line itself is only needed for a match.
      start('preformatted', isMatched(range) ? index : index + 1, index + 1);
      fence = marker.marks;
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
