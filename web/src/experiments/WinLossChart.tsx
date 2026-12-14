import { type KeyboardEvent, useId, useState } from 'react';

import { Mark, type MarkKind } from '../components/Mark';
import { type Duel, type MeasuredVariant, seriesPair } from './analysis';
import { signedShort } from './describe';

/** Half of the plot height, from the zero line to the highest possible bar. */
const HALF = 130;
const STEP = 0.25;

interface WinLossChartProps {
  duels: readonly Duel[];
  a: MeasuredVariant;
  b: MeasuredVariant;
}

/**
 * One column per query, sorted by the difference in nDCG@10. It is a single tab stop: arrow keys move
 * between queries, and the same values are in the table of queries below.
 */
export function WinLossChart({ duels, a, b }: WinLossChartProps) {
  const id = useId();
  const [active, setActive] = useState<number | null>(null);
  const [seriesA, seriesB] = seriesPair(a, b);

  const largest = Math.max(...duels.map(({ difference }) => Math.abs(difference)));
  const steps = Math.max(1, Math.ceil(largest / STEP));
  const limit = steps * STEP;
  const ticks = Array.from({ length: 2 * steps + 1 }, (_, index) => (steps - index) * STEP);

  // Without a pointer over it, the readout of narrow screens shows the first query.
  const shown = Math.min(active ?? 0, duels.length - 1);
  const duel = duels[shown];
  const optionId = (index: number) => `${id}-${index}`;

  function move(event: KeyboardEvent) {
    const last = duels.length - 1;
    const previous = Math.max(0, shown - 1);
    const following = Math.min(last, shown + 1);
    const next = {
      ArrowLeft: previous,
      ArrowUp: previous,
      ArrowRight: following,
      ArrowDown: following,
      Home: 0,
      End: last,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    setActive(next);
  }

  return (
    <div className="winloss">
      <div className="area">
        {ticks.map((tick) => (
          <div key={tick} className={tick === 0 ? 'grid zero' : 'grid'} style={{ top: y(tick) }}>
            <span>{tick === 0 ? '0' : signedShort(tick)}</span>
          </div>
        ))}
        <div
          className={duels.length > 120 ? 'columns dense' : 'columns'}
          role="listbox"
          aria-orientation="horizontal"
          tabIndex={0}
          aria-label={`Difference in nDCG@10 for each of ${duels.length} queries, the largest win of ${a.label} first`}
          aria-activedescendant={optionId(shown)}
          onKeyDown={move}
          onFocus={() => {
            setActive(shown);
          }}
          onBlur={() => {
            setActive(null);
          }}
          onPointerLeave={({ currentTarget }) => {
            if (document.activeElement !== currentTarget) setActive(null);
          }}
        >
          {duels.map(({ query, a: scoreA, b: scoreB, difference, outcome }, index) => (
            <div
              key={query.query_id}
              id={optionId(index)}
              role="option"
              aria-selected={index === shown}
              aria-label={`${query.query}: ${a.label} ${scoreA.toFixed(2)}, ${b.label} ${scoreB.toFixed(2)}, difference ${signedShort(difference)}`}
              className={index === active ? 'on' : undefined}
              onPointerMove={({ movementX, movementY }) => {
                // A page that scrolls under a resting pointer must not take over from the keyboard.
                if (movementX !== 0 || movementY !== 0) setActive(index);
              }}
            >
              <i
                className={`${outcome} of-${outcome === 'b' ? seriesB : seriesA}`}
                style={
                  outcome === 'tie'
                    ? undefined
                    : { height: `${((Math.abs(difference) / limit) * HALF).toFixed(1)}px` }
                }
              />
            </div>
          ))}
        </div>
        {duel && (
          <div
            className={tipClass(active !== null, duel, shown, duels.length)}
            style={tipPlace(shown, duels.length)}
            aria-hidden="true"
          >
            <p>{duel.query.query}</p>
            <TipRow of={seriesA} variant={a} duel={duel} />
            <TipRow of={seriesB} variant={b} duel={duel} />
          </div>
        )}
      </div>
      <div className="ends meta" aria-hidden="true">
        <span>{a.label} higher</span>
        <span>{b.label} higher</span>
      </div>
    </div>
  );

  function y(difference: number) {
    return `${HALF - (difference / limit) * HALF}px`;
  }
}

function TipRow({ of, variant, duel }: { of: MarkKind; variant: MeasuredVariant; duel: Duel }) {
  const score = duel.query.by_variant.get(variant.label);
  const rank = score?.first_relevant_rank ?? null;
  return (
    <p>
      <Mark of={of} />
      <b className="num">{(score?.['ndcg@10'] ?? 0).toFixed(2)}</b>
      <span>
        {variant.label}, {rank === null ? 'missed' : `first hit at ${rank}`}
      </span>
    </p>
  );
}

/** The tip stands in the half that the bar leaves empty, and on the side with more room. */
function tipClass(visible: boolean, { outcome }: Duel, index: number, count: number): string {
  const half = outcome === 'a' ? 'below' : 'above';
  const side = index < count / 2 ? 'right' : 'left';
  return `tip ${half} ${side}${visible ? ' visible' : ''}`;
}

function tipPlace(index: number, count: number) {
  // Columns stop growing at 26 px, so a short list does not fill the width.
  const centre = `calc(44px + min(100% - 44px, ${count * 28}px) * ${((index + 0.5) / count).toFixed(4)})`;
  return { '--at': centre } as React.CSSProperties;
}
