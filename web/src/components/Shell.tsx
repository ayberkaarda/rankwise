import { type ReactNode, useEffect, useRef } from 'react';
import { Link, useLocation } from 'wouter';

import { useTheme } from '../lib/useTheme';
import { BrandMark, Icon } from './Icon';

/** The pages of the app. A new page needs a line here and a route in App.tsx. */
const PAGES = [
  { href: '/', label: 'Search' },
  { href: '/experiments', label: 'Experiments' },
  { href: '/sources', label: 'Sources' },
];

function isCurrent(path: string, href: string): boolean {
  return path === href || (href !== '/' && path.startsWith(`${href}/`));
}

export function Shell({ children }: { children: ReactNode }) {
  const [theme, toggleTheme] = useTheme();
  const [path] = useLocation();
  const main = useRef<HTMLElement>(null);
  const shownPath = useRef(path);

  useEffect(() => {
    if (shownPath.current === path) return;
    shownPath.current = path;
    // A link inside the page is gone after it was followed, which would leave focus on the body.
    if (document.activeElement === document.body) main.current?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [path]);

  return (
    <>
      <a className="skip" href="#results">
        {path === '/' ? 'Skip to results' : 'Skip to content'}
      </a>
      <header className="top">
        <div className="wrap">
          <Link className="brand" href="/">
            <BrandMark />
            Rankwise
          </Link>
          <nav aria-label="Main">
            {PAGES.map(({ href, label }) => (
              <Link
                key={href}
                href={href}
                aria-current={isCurrent(path, href) ? 'page' : undefined}
              >
                {label}
              </Link>
            ))}
          </nav>
          <button className="btn quiet" type="button" onClick={toggleTheme}>
            <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
            <span>
              {theme === 'dark' ? 'Light' : 'Dark'}
              <span className="vh"> theme</span>
            </span>
          </button>
        </div>
      </header>
      <main ref={main} tabIndex={-1}>
        {children}
      </main>
    </>
  );
}
