import { type CSSProperties, useEffect, useRef, useState } from 'react';

import { Mark } from '../components/Mark';
import { sharePercent } from '../lib/format';
import type { Gesture } from './useSearchResults';

const DEBOUNCE_MS = 150;

/** Counts across sliders, because a new one appears each time that weighted fusion is chosen. */
let lastGesture = 0;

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
  const drag = useRef({ id: lastGesture, active: false });
  const latest = useRef(onChange);

  // A change waits for a pause. By then another setting may have changed, so it goes to the newest one.
  useEffect(() => {
    latest.current = onChange;
  });

  useEffect(() => {
    // Back and forward bring their own balance, so a change that is still waiting is dropped.
    const cancel = () => {
      clearTimeout(timer.current);
      drag.current.active = false;
      setDraft(null);
    };
    window.addEventListener('popstate', cancel);
    return () => {
      window.removeEventListener('popstate', cancel);
      clearTimeout(timer.current);
    };
  }, []);

  const weight = draft ?? 1 - alpha;
  const keyword = sharePercent(weight);
  const vector = sharePercent(1 - weight);

  function commit(value: number) {
    clearTimeout(timer.current);
    const { id, active } = drag.current;
    // A drag keeps its own value until it ends, because the thumb is ahead of the last search.
    if (!active) setDraft(null);
    latest.current(Math.round((1 - value) * 100) / 100, { drag: id, live: active });
  }

  function change(value: number) {
    setDraft(value);
    if (!drag.current.active) drag.current.id = lastGesture += 1;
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
        value={weight}
        style={{ '--cut': keyword } as CSSProperties}
        aria-valuetext={`Vector ${vector}, keyword ${keyword}`}
        onPointerDown={() => {
          drag.current = { id: (lastGesture += 1), active: true };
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
          Keyword {keyword}
        </span>
        <span>
          Vector {vector}
          <Mark of="vector" />
        </span>
      </div>
    </div>
  );
}
