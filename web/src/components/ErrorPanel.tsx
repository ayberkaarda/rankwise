import type { ReactNode } from 'react';

import { Icon } from './Icon';

interface ErrorPanelProps {
  title: string;
  message: string;
  code?: string;
  /** The ways on, the best one first. */
  children: ReactNode;
}

export function ErrorPanel({ title, message, code, children }: ErrorPanelProps) {
  return (
    <div className="alert" role="alert">
      <h2 className="title-16">
        <Icon name="failed" />
        {title}
      </h2>
      <p>{message}</p>
      {code && <p className="meta mono">{code}</p>}
      <div className="buttons">{children}</div>
    </div>
  );
}
