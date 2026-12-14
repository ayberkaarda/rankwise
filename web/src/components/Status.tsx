import type { Source } from '../api/schemas';
import { Icon } from './Icon';

const STATUS = {
  ready: { icon: 'done', label: 'Ready' },
  running: { icon: 'running', label: 'Running' },
  queued: { icon: 'waiting', label: 'Queued' },
  failed: { icon: 'failed', label: 'Failed' },
} as const;

/** Status colour sits on the icon only, and the word always stands beside it. */
export function Status({ of }: { of: Source['status'] }) {
  const { icon, label } = STATUS[of];
  return (
    <span className={`status ${of}`}>
      <Icon name={icon} />
      {label}
    </span>
  );
}
