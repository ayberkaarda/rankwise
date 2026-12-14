import { type ReactNode, useEffect, useRef } from 'react';
import { Link, useLocation } from 'wouter';

import { useSignOut } from '../session/useSignOut';
import { Header } from './Header';
import { Problem } from './Problem';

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
  const [path] = useLocation();
  const { busy, failed, leave } = useSignOut();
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
      <Header
        nav={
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
        }
        end={
          <button className="btn quiet" type="button" aria-disabled={busy} onClick={leave}>
            Sign out
          </button>
        }
      />
      {failed && (
        <div className="wrap still-in">
          <Problem
            id="sign-out-problem"
            message="You are still signed in, because the server did not answer. Try again in a moment."
          />
        </div>
      )}
      <main ref={main} tabIndex={-1}>
        {children}
      </main>
    </>
  );
}
