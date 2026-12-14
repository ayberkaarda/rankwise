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
  /** Line indexes into the chunk, `to` exclusive. */
  from: number;
  to: number;
}

export function Snippet(props: SnippetProps) {
  const tokens = useTokens(props.result.text, props.result.lang);
  return isProseChunk(props.result.kind) ? (
    <ProseSnippet {...props} tokens={tokens} />
  ) : (
    <CodeSnippet {...props} tokens={tokens} />
  );
}

type LayerProps = SnippetProps & { tokens: readonly Token[] };

function CodeSnippet({ result, lines, matches, tokens, from, to }: LayerProps) {
  const first = result.start_line + from;
  const shown = lines.slice(from, to);
  const context = codeContext(result, shown);
  return (
    <figure className="code">
      {context && <div className="context">{context}</div>}
      {/* Long lines scroll sideways, so the list takes focus to be scrolled from the keyboard. */}
      <ol tabIndex={0} aria-label={`Code, lines ${first} to ${first + shown.length - 1}`}>
        {shown.map((line, index) => (
          <li key={line.start}>
            <i aria-hidden="true">{first + index}</i>
            <code>
              <Runs text={result.text} range={line} tokens={tokens} matches={matches} />
            </code>
          </li>
        ))}
      </ol>
    </figure>
  );
}

function ProseSnippet({ result, lines, matches, tokens, from, to }: LayerProps) {
  const blocks = useMemo(
    () => proseBlocks(result.text, lines, result.lang === 'markdown'),
    [result.text, result.lang, lines],
  );
  const context = proseContext(result);
  const shown = blocks.flatMap((block) => {
    if (block.from >= to || block.to <= from) return [];
    let start = lines[Math.max(block.from, from)]?.start ?? 0;
    const end = lines[Math.min(block.to, to) - 1]?.end ?? start;
    if (block.kind === 'heading') {
      // The weight already says that this is a heading.
      start += /^[\s#]*/.exec(result.text.slice(start, end))?.[0].length ?? 0;
      const isTitle =
        block.from === 0 &&
        blocks.length > 1 &&
        result.text.slice(start, end).trim() === result.symbol;
      if (isTitle && !matches.some((match) => match.start < end)) return [];
    }
    return [{ block, range: { start, end } }];
  });
  return (
    <div className="prose">
      {context && <p className="meta">{context}</p>}
      {shown.map(({ block, range }) => {
        const content = <Runs text={result.text} range={range} tokens={tokens} matches={matches} />;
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
function codeContext(
  { context_header: header, path, text }: SearchResult,
  shown: readonly Range[],
) {
  const visible = squeeze(text.slice(shown[0]?.start, shown.at(-1)?.end));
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
