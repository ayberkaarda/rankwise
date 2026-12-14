import { type SyntheticEvent, useLayoutEffect, useMemo, useRef } from 'react';

import { scaleOf } from './explain';
import type { RerankMotion } from './rerankMotion';
import { ResultCard } from './ResultCard';
import type { Ranking } from './useSearchResults';

interface ResultListProps {
  ranking: Ranking;
  motion: RerankMotion;
  onActivate: (key: string | null) => void;
}

export function ResultList({ ranking, motion, onActivate }: ResultListProps) {
  const { response, previousRanks } = ranking;
  const scale = useMemo(() => scaleOf(response), [response]);

  const listRef = useRef<HTMLOListElement>(null);
  const ghostsRef = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    motion.attach(listRef.current, ghostsRef.current);
    return () => {
      motion.attach(null, null);
    };
  }, [motion]);

  useLayoutEffect(() => {
    motion.play(ranking.animate);
  }, [motion, ranking]);

  function activate(event: SyntheticEvent<HTMLElement>) {
    const item = (event.target as Element).closest<HTMLElement>('[data-key]');
    onActivate(item?.dataset.key ?? null);
  }
  function reset() {
    onActivate(null);
  }

  return (
    <div className="hits">
      <ol
        ref={listRef}
        onPointerOver={activate}
        onPointerLeave={reset}
        onFocus={activate}
        onBlur={reset}
      >
        {response.results.map((result) => (
          // Keyed by chunk, so a result keeps its element, and its open parts, when its rank changes.
          <li
            key={result.chunk_key}
            className="hit"
            id={`r${result.rank}`}
            data-key={result.chunk_key}
            tabIndex={-1}
          >
            <ResultCard
              result={result}
              scale={scale}
              candidates={response.candidates}
              previousRank={previousRanks.get(result.chunk_key)}
            />
          </li>
        ))}
      </ol>
      {/* Results that leave the list fade out here. React does not manage the content. */}
      <div ref={ghostsRef} className="ghosts" aria-hidden="true" inert />
    </div>
  );
}
