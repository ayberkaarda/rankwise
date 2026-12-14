import { useMemo } from 'react';

import type { SearchResult } from '../../api/schemas';
import { isProseChunk } from '../describe';
import { proseBlocks } from './prose';
import { Runs } from './Runs';
import type { Range, Token } from './segments';
import { useTokens } from './useTokens';

interface SnippetProps {
  result: SearchResult;
  lines: readonly Range[];
  matches: readonly Range[];
  /** The part of the text to show. It can start and end within a line. */
  range: Range;
}

export function Snippet(props: SnippetProps) {
  const { result, range } = props;
  const tokens = useTokens(result.text, range.end, result.lang);
  return isProseChunk(result.kind) ? (
    <ProseSnippet {...props} tokens={tokens} />
  ) : (
    <CodeSnippet {...props} tokens={tokens} />
  );
}

type LayerProps = SnippetProps & { tokens: readonly Token[] };

function clip(line: Range, { start, end }: Range): Range {
  return { start: Math.max(line.start, start), end: Math.min(line.end, end) };
}

function CodeSnippet({ result, lines, matches, tokens, range }: LayerProps) {
  const { from, to } = linesIn(lines, range);
  const first = result.start_line + from;
  const last = result.start_line + to - 1;
  const shown = lines.slice(from, to);
  const context = codeContext(result, range);
  return (
    <figure className="code">
      {context && <div className="context">{context}</div>}
      {/* Long lines scroll sideways, so the list takes focus to be scrolled from the keyboard. */}
      <ol tabIndex={0} aria-label={`Code, lines ${first} to ${last}`}>
        {shown.map((line, index) => (
          <li key={line.start}>
            <i aria-hidden="true">{first + index}</i>
            <code>
              {line.start < range.start && <Cut />}
              <Runs
                text={result.text}
                range={clip(line, range)}
                tokens={tokens}
                matches={matches}
              />
              {line.end > range.end && <Cut />}
            </code>
          </li>
        ))}
      </ol>
    </figure>
  );
}

/** Marks a line that goes on outside the excerpt. */
function Cut() {
  return <span className="dim">…</span>;
}

/** The lines that a range touches, as indexes with `to` exclusive. */
function linesIn(lines: readonly Range[], { start, end }: Range): { from: number; to: number } {
  const from = lines.findIndex((line) => line.end >= start);
  const after = lines.findIndex((line) => line.start > end);
  return { from: Math.max(from, 0), to: after === -1 ? lines.length : after };
}

function ProseSnippet({ result, lines, matches, tokens, range }: LayerProps) {
  const blocks = useMemo(
    () => proseBlocks(result.text, lines, result.lang === 'markdown', matches),
    [result.text, result.lang, lines, matches],
  );
  const context = proseContext(result);
  const shown = blocks.flatMap((block) => {
    const whole = { start: lines[block.from]?.start ?? 0, end: lines[block.to - 1]?.end ?? 0 };
    const part = clip(whole, range);
    if (part.start >= part.end) return [];
    if (block.kind === 'heading') {
      // The weight already says that this is a heading.
      part.start += /^[\s#]*/.exec(result.text.slice(part.start, part.end))?.[0].length ?? 0;
      const isTitle =
        block.from === 0 &&
        blocks.length > 1 &&
        result.text.slice(part.start, part.end).trim() === result.symbol;
      if (isTitle && !matches.some((match) => match.start < part.end)) return [];
    }
    // A part that ends with a line reads as complete. Only a cut within a line needs a sign.
    const within = (offset: number) => result.text[offset] !== '\n';
    const cut = {
      start: whole.start < part.start && within(part.start - 1),
      end: whole.end > part.end && within(part.end),
    };
    return [{ block, part, cut }];
  });
  return (
    <div className="prose">
      {context && <p className="meta">{context}</p>}
      {shown.map(({ block, part, cut }) => {
        const content = (
          <>
            {cut.start && block.kind !== 'heading' && <Cut />}
            <Runs text={result.text} range={part} tokens={tokens} matches={matches} />
            {cut.end && <Cut />}
          </>
        );
        if (block.kind === 'preformatted') {
          return (
            <pre key={block.from} tabIndex={0}>
              {content}
            </pre>
          );
        }
        return (
          <p
            key={block.from}
            className={block.kind}
            style={block.indent > 0 ? { marginLeft: `${Math.min(block.indent, 12)}ch` } : undefined}
          >
            {content}
          </p>
        );
      })}
    </div>
  );
}

const squeeze = (text: string) => text.replace(/\s+/g, '');

/**
 * The context header is written for the embedding model: the path, the scope and the signature. The path
 * is already above the snippet and the signature is often its first line, so only the rest is shown.
 */
function codeContext({ context_header: header, path, text }: SearchResult, shown: Range) {
  const visible = squeeze(text.slice(shown.start, shown.end));
  return header
    .split('\n')
    .filter((line) => line.trim() && line !== path && !visible.includes(squeeze(line)))
    .join('\n');
}

/** The headings above this section, without the path and the heading that is the title already. */
function proseContext({ context_header: header, path, symbol }: SearchResult) {
  const trail = header.split(' > ').filter((part) => part && part !== path);
  if (trail.at(-1) === symbol) trail.pop();
  return trail.join(' > ');
}
