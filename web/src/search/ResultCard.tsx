import { memo, useEffect, useState } from 'react';

import type { SearchResult } from '../api/schemas';
import { Mark } from '../components/Mark';
import { ContributionBar } from './ContributionBar';
import { isProseChunk, kindOf, titleOf } from './describe';
import { arithmetic, reasonFor, type Scale, type Side } from './explain';
import { Snippet } from './snippet/Snippet';
import { useExcerpt } from './snippet/useExcerpt';

interface ResultCardProps {
  result: SearchResult;
  scale: Scale;
  candidates: number;
  /** The rank before the last change of settings, when this result was in that list. */
  previousRank: number | undefined;
}

export const ResultCard = memo(function ResultCard({
  result,
  scale,
  candidates,
  previousRank,
}: ResultCardProps) {
  const { rank, explain, path, start_line: start, end_line: end } = result;
  const prose = isProseChunk(result.kind);
  const { lines, matches, excerpt } = useExcerpt(result, rank === 1 ? 7 : 6);
  const [expanded, setExpanded] = useState(false);
  const [sumChoice, setSumChoice] = useState<boolean | null>(null);
  const sumOpen = sumChoice ?? rank === 1;
  const isCut = excerpt.to - excerpt.from < lines.length;

  return (
    <>
      <div>
        <span className="rank">{rank}</span>
        {previousRank !== undefined && previousRank !== rank && (
          <span className="was">was {previousRank}</span>
        )}
      </div>
      <header>
        <h3 className={prose ? undefined : 'mono'}>{titleOf(result)}</h3>
        <p className="location">
          <span className="mono">
            {path}:{start}-{end}
          </span>
          <span>{kindOf(result)}</span>
          {result.source_name !== path && <span>{result.source_name}</span>}
        </p>
      </header>
      <div className="body">
        <div className="why">
          {scale.kind === 'single' ? (
            <ContributionBar result={result} scale={scale} />
          ) : (
            <>
              <Reason explain={explain} candidates={candidates} />
              <ContributionBar result={result} scale={scale} />
              <div className="sides">
                <SideFacts side="keyword" explain={explain} candidates={candidates} />
                <SideFacts side="vector" explain={explain} candidates={candidates} />
              </div>
              {sumOpen && <p className="sum">{arithmetic(explain, scale)}</p>}
            </>
          )}
        </div>
        <Snippet
          result={result}
          lines={lines}
          matches={matches}
          from={expanded ? 0 : excerpt.from}
          to={expanded ? lines.length : excerpt.to}
        />
        <div className="actions">
          {isCut && (
            <button
              className="txt"
              type="button"
              aria-expanded={expanded}
              onClick={() => {
                setExpanded(!expanded);
              }}
            >
              {expanded ? 'Show fewer lines' : `Show all ${lines.length} lines`}
            </button>
          )}
          {scale.kind !== 'single' && (
            <button
              className="txt"
              type="button"
              aria-expanded={sumOpen}
              onClick={() => {
                setSumChoice(!sumOpen);
              }}
            >
              {sumOpen ? 'Hide arithmetic' : 'Show arithmetic'}
            </button>
          )}
          <CopyButton text={result.chunk_key} />
        </div>
      </div>
    </>
  );
});

function Reason({ explain, candidates }: { explain: SearchResult['explain']; candidates: number }) {
  const { lead, detail } = reasonFor(explain, candidates);
  return (
    <p>
      <b>{lead}</b> {detail}
    </p>
  );
}

function SideFacts({
  side,
  explain,
  candidates,
}: {
  side: Side;
  explain: SearchResult['explain'];
  candidates: number;
}) {
  const rank = explain[side]?.rank;
  const raw =
    side === 'keyword'
      ? `score ${explain.keyword?.score.toFixed(3) ?? ''}`
      : `similarity ${explain.vector?.similarity.toFixed(3) ?? ''}`;
  return (
    <p>
      <Mark of={rank === undefined ? 'none' : side} />
      <span>{side === 'keyword' ? 'Keyword' : 'Vector'}</span>{' '}
      {rank === undefined ? (
        <span className="dim">not in its top {candidates}</span>
      ) : (
        <>
          <b>rank {rank}</b> <span className="dim">{raw}</span>
        </>
      )}
    </p>
  );
}

function CopyButton({ text }: { text: string }) {
  const [outcome, setOutcome] = useState<'copied' | 'failed' | null>(null);

  useEffect(() => {
    if (!outcome) return;
    const timer = setTimeout(() => {
      setOutcome(null);
    }, 2000);
    return () => {
      clearTimeout(timer);
    };
  }, [outcome]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setOutcome('copied');
    } catch {
      setOutcome('failed');
    }
  }

  return (
    <button className="txt" type="button" onClick={() => void copy()}>
      <span aria-live="polite">
        {outcome === 'copied' ? 'Copied' : outcome === 'failed' ? 'Copy failed' : 'Copy chunk key'}
      </span>
    </button>
  );
}
