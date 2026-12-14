import type { ReactNode } from 'react';
import { Link } from 'wouter';

import { useTheme } from '../lib/useTheme';
import { BrandMark, Icon } from './Icon';

interface HeaderProps {
  /** The links between pages. The sign-in page has none. */
  nav?: ReactNode;
  /** What stands after the choice of theme. */
  end?: ReactNode;
}

export function Header({ nav, end }: HeaderProps) {
  const [theme, toggleTheme] = useTheme();
  return (
    <header className="top">
      <div className="wrap">
        {nav ? (
          <Link className="brand" href="/">
            <BrandMark />
            Rankwise
          </Link>
        ) : (
          // Without a session there is nowhere to go, and a link would lose the address that was asked for.
          <span className="brand">
            <BrandMark />
            Rankwise
          </span>
        )}
        {nav}
        <div className="end">
          <button className="btn quiet" type="button" onClick={toggleTheme}>
            <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
            <span>
              {theme === 'dark' ? 'Light' : 'Dark'}
              <span className="vh"> theme</span>
            </span>
          </button>
          {end}
        </div>
      </div>
    </header>
  );
}
