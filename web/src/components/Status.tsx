import { Icon } from './Icon';

const STATUS = {
  ready: { icon: 'done', label: 'Ready' },
  done: { icon: 'done', label: 'Done' },
  running: { icon: 'running', label: 'Running' },
  queued: { icon: 'waiting', label: 'Queued' },
  failed: { icon: 'failed', label: 'Failed' },
} as const;

/** Status colour sits on the icon only, and the word always stands beside it. */
export function Status({ of }: { of: keyof typeof STATUS }) {
  const { icon, label } = STATUS[of];
  return (
    <span className={`status ${of}`}>
      <Icon name={icon} />
      {label}
    </span>
  );
}
