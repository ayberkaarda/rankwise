import { proseBlocks } from './prose';
import { lineRanges, type Range, type Token, type TokenKind } from './segments';

/**
 * Finds the inline marks of a Markdown text. General grammars try every way to read unbalanced marks and
 * take minutes for a hostile line, so this one looks at each character a fixed number of times. It
 * is no full parser: marks that do not pair up within their block stay plain text.
 */
export function tokenizeMarkdown(text: string): Token[] {
  const lines = lineRanges(text);
  return proseBlocks(text, lines, true, []).flatMap((block) => {
    if (block.kind === 'preformatted') return [];
    const start = lines[block.from]?.start ?? 0;
    const end = lines[block.to - 1]?.end ?? start;
    const marker =
      block.kind === 'item' ? (BULLET.exec(text.slice(start, end))?.[0].length ?? 0) : 0;
    return inlineTokens(text, { start, end }, marker);
  });
}

const BULLET = /^\s*([-*+]|\d{1,9}[.)])/;

const KINDS = ['syntax', 'code', 'strong', 'emphasis'] as const satisfies readonly TokenKind[];
type Kind = (typeof KINDS)[number];

/** A stretch of the same mark, such as two stars. */
interface Run extends Range {
  mark: string;
}

function inlineTokens(text: string, { start, end }: Range, bullet: number): Token[] {
  // One cell per character: 0 is plain, and later marks paint over earlier ones, so none overlap.
  const cells = new Uint8Array(end - start);
  const paint = (from: number, to: number, kind: Kind) => {
    cells.fill(KINDS.indexOf(kind) + 1, from - start, to - start);
  };
  const isFree = (offset: number) => cells[offset - start] === 0;

  paint(start, start + bullet, 'syntax');

  forPairs(runsOf(text, start + bullet, end, '`'), (open, close) => {
    paint(open.start, open.end, 'syntax');
    paint(open.end, close.start, 'code');
    paint(close.start, close.end, 'syntax');
  });

  // The target of a link, from "](" to the closing parenthesis. A target has no spaces.
  for (let at = text.indexOf('](', start); at !== -1 && at < end;) {
    let stop = at + 2;
    while (stop < end && !/[\s)]/.test(text.charAt(stop))) stop += 1;
    if (text.charAt(stop) === ')' && stop < end && isFree(at)) paint(at + 2, stop, 'syntax');
    at = text.indexOf('](', stop);
  }

  const phrases = [...runsOf(text, start, end, '*'), ...runsOf(text, start, end, '_')].filter(
    (run) => run.end - run.start <= 2 && isFree(run.start),
  );
  forPairs(
    phrases,
    (open, close) => {
      const kind = open.end - open.start === 2 ? 'strong' : 'emphasis';
      for (let at = open.start; at < close.end; at += 1) {
        const isMark = at < open.end || at >= close.start;
        if (isFree(at)) paint(at, at + 1, isMark ? 'syntax' : kind);
      }
    },
    // A mark opens before a word and closes after one, and an underscore within a word is a letter.
    (run) => isEdge(text, run.start - 1, run.mark) && !isSpace(text, run.end),
    (run) => isEdge(text, run.end, run.mark) && !isSpace(text, run.start - 1),
  );

  const tokens: Token[] = [];
  for (const [index, cell] of cells.entries()) {
    const kind = KINDS[cell - 1];
    if (!kind) continue;
    const last = tokens.at(-1);
    if (last?.end === start + index && last.kind === kind) last.end += 1;
    else tokens.push({ start: start + index, end: start + index + 1, kind });
  }
  return tokens;
}

const isSpace = (text: string, offset: number) => !text.charAt(offset).trim();
const isEdge = (text: string, offset: number, mark: string) =>
  !/[\p{L}\p{N}]/u.test(text.charAt(offset)) || mark === '*';

function runsOf(text: string, start: number, end: number, mark: string): Run[] {
  const runs: Run[] = [];
  let at = text.indexOf(mark, start);
  while (at !== -1 && at < end) {
    let stop = at;
    while (stop < end && text.charAt(stop) === mark) stop += 1;
    runs.push({ start: at, end: stop, mark });
    at = text.indexOf(mark, stop);
  }
  return runs;
}

/** Match each run with the next one of the same mark and length. A run inside a pair is skipped. */
function forPairs(
  runs: readonly Run[],
  found: (open: Run, close: Run) => void,
  opens: (run: Run) => boolean = () => true,
  closes: (run: Run) => boolean = () => true,
): void {
  const sorted = [...runs].sort((a, b) => a.start - b.start);
  // From the back, so that the next closing run of a kind is known without looking ahead.
  const next = new Map<string, number>();
  const partner = new Map<number, number>();
  for (let index = sorted.length - 1; index >= 0; index -= 1) {
    const run = sorted[index];
    if (!run) continue;
    const key = `${run.mark}${run.end - run.start}`;
    const close = next.get(key);
    if (close !== undefined && opens(run)) partner.set(index, close);
    if (closes(run)) next.set(key, index);
  }
  for (let index = 0; index < sorted.length; index += 1) {
    const close = partner.get(index);
    const [openRun, closeRun] = [sorted[index], close === undefined ? undefined : sorted[close]];
    if (close === undefined || !openRun || !closeRun) continue;
    found(openRun, closeRun);
    index = close;
  }
}
