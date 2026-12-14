import type { ReactNode } from 'react';

import { Icon } from './Icon';

interface FoldButtonProps {
  label: string;
  summary: ReactNode;
  open: boolean;
  controls: string;
  onToggle: () => void;
}

/** Opens a panel that is folded on narrow screens only. Wide screens hide the button, not the panel. */
export function FoldButton({ label, summary, open, controls, onToggle }: FoldButtonProps) {
  return (
    <button
      className="fold"
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      onClick={onToggle}
    >
      <b>{label}</b>
      <span className="num">
        {summary} <Icon name="down" />
      </span>
    </button>
  );
}
