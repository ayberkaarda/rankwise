import type { ReactNode } from 'react';

const SHAPES = {
  search: {
    size: 20,
    width: 2,
    path: 'M14 8.5a5.5 5.5 0 1 1-11 0a5.5 5.5 0 0 1 11 0zM13 13l4.5 4.5',
  },
  done: { size: 16, width: 2, path: 'M3 8.5l3.2 3.2L13 4.8' },
  running: { size: 16, width: 2, path: 'M8 2.5a5.5 5.5 0 1 0 5.5 5.5' },
  waiting: { size: 16, width: 2, path: 'M13.5 8a5.5 5.5 0 1 1-11 0a5.5 5.5 0 0 1 11 0z' },
  failed: { size: 16, width: 2, path: 'M8 3v6M8 12.6v.1' },
  remove: { size: 16, width: 2, path: 'M4 4l8 8M12 4l-8 8' },
  down: { size: 16, width: 2, path: 'M4 6l4 4 4-4' },
  sun: {
    size: 18,
    width: 1.8,
    path: 'M12.4 9a3.4 3.4 0 1 1-6.8 0a3.4 3.4 0 0 1 6.8 0zM9 1.5v1.6M9 14.9v1.6M1.5 9h1.6M14.9 9h1.6M3.7 3.7l1.1 1.1M13.2 13.2l1.1 1.1M3.7 14.3l1.1-1.1M13.2 4.8l1.1-1.1',
  },
  moon: { size: 18, width: 1.8, path: 'M15 11.2A6.6 6.6 0 0 1 6.8 3 6.6 6.6 0 1 0 15 11.2z' },
} as const;

export type IconName = keyof typeof SHAPES;

export function Icon({ name }: { name: IconName }): ReactNode {
  const { size, width, path } = SHAPES[name];
  return (
    <svg
      width={size}
      height={size}
      viewBox={`0 0 ${size} ${size}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={width}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={path} />
    </svg>
  );
}

/** Two rankings that join into one. */
export function BrandMark(): ReactNode {
  return (
    <svg
      width="28"
      height="20"
      viewBox="0 0 28 20"
      fill="none"
      strokeWidth="3"
      strokeLinecap="round"
      aria-hidden="true"
    >
      <path d="M2 3c7 0 7 7 13 7" stroke="var(--kw)" />
      <path d="M2 17c7 0 7-7 13-7" stroke="var(--vec)" />
      <path d="M17 10h9" stroke="var(--ink)" />
    </svg>
  );
}
