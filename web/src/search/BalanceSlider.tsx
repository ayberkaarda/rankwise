import { type CSSProperties, useEffect, useRef, useState } from 'react';

import { Mark } from '../components/Mark';
import type { Gesture } from './useSearchResults';

const DEBOUNCE_MS = 150;

interface BalanceSliderProps {
  /** The weight of the vector side, as the API takes it. */
  alpha: number;
  onChange: (alpha: number, gesture: Gesture) => void;
}

/**
 * Drawn in the order of the bars, keyword on the left, so the thumb sits where the two colours of a
 * bar would meet. Its value is therefore the keyword weight, 1 - alpha.
 */
export function BalanceSlider({ alpha, onChange }: BalanceSliderProps) {
  const [draft, setDraft] = useState<number | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const drag = useRef({ id: 0, active: false });

  useEffect(
    () => () => {
      clearTimeout(timer.current);
    },
    [],
  );

  const keyword = Math.round((draft ?? 1 - alpha) * 100);
  const vector = 100 - keyword;

  function commit(value: number) {
    clearTimeout(timer.current);
    const { id, active } = drag.current;
    // A drag keeps its own value until it ends, because the thumb is ahead of the last search.
    if (!active) setDraft(null);
    onChange(Math.round((1 - value) * 100) / 100, { drag: id, live: active });
  }

  function change(value: number) {
    setDraft(value);
    if (!drag.current.active) drag.current.id += 1;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      commit(value);
    }, DEBOUNCE_MS);
  }

  function endDrag() {
    if (!drag.current.active) return;
    drag.current.active = false;
    if (draft !== null) commit(draft);
  }

  return (
    <div className="field balance">
      <label className="label" htmlFor="balance">
        Balance
      </label>
      <input
        id="balance"
        type="range"
        min={0}
        max={1}
        step={0.05}
        value={keyword / 100}
        style={{ '--cut': `${keyword}%` } as CSSProperties}
        aria-valuetext={`Vector ${vector}%, keyword ${keyword}%`}
        onPointerDown={() => {
          drag.current = { id: drag.current.id + 1, active: true };
        }}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onLostPointerCapture={endDrag}
        onChange={(event) => {
          change(event.target.valueAsNumber);
        }}
      />
      <div className="ends num">
        <span>
          <Mark of="keyword" />
          Keyword {keyword}%
        </span>
        <span>
          Vector {vector}%<Mark of="vector" />
        </span>
      </div>
    </div>
  );
}
