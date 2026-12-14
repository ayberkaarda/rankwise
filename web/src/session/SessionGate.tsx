import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { type ApiError, dropRequests, isSignedIn, onSessionEnd, toApiError } from '../api/client';
import { ErrorPanel } from '../components/ErrorPanel';
import { Header } from '../components/Header';
import { poll } from '../lib/poll';
import { useDelayed } from '../lib/useDelayed';
import { SignedOutContext } from './context';
import { Drafts, DraftsContext } from './drafts';
import { SignInPage } from './SignInPage';

const RETRY_MS = 1500;
/** All that the tabs tell each other. */
const SIGNED_OUT = 'signed-out';

/** `out` is a session that was never there or was closed on purpose, `ended` one that ran out. */
type Session = 'unknown' | 'in' | 'out' | 'closed' | 'ended';

/**
 * Shows the pages only to a browser with a session, and the sign-in page in their place otherwise. The
 * address never changes, so signing in leads to what was asked for, with its query. A page whose session
 * ended is gone with all that the server returned, and only what was typed comes back.
 */
export function SessionGate({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session>('unknown');
  const [error, setError] = useState<ApiError | null>(null);
  const [attempt, setAttempt] = useState(0);

  const [drafts] = useState(() => new Drafts());

  // Known at once, while the state follows with the next render. An answer can arrive in between.
  const now = useRef<Session>('unknown');
  const change = useCallback(
    (next: Session) => {
      if (now.current === next) return;
      if (next === 'ended') drafts.keep();
      if (next === 'closed') drafts.forget();
      now.current = next;
      dropRequests();
      setSession(next);
    },
    [drafts],
  );
  const end = useCallback(() => {
    if (now.current === 'in') change('ended');
  }, [change]);

  useEffect(() => {
    if (session !== 'unknown') return;
    return poll(RETRY_MS, async (signal) => {
      try {
        change((await isSignedIn(signal)) ? 'in' : 'out');
        setError(null);
        return false;
      } catch (reason) {
        if (!signal.aborted) setError(toApiError(reason));
        throw reason;
      }
    });
  }, [session, attempt, change]);

  useEffect(() => onSessionEnd(end), [end]);

  // Other tabs share the session, so it can start or end while this one is in the background.
  useEffect(() => {
    if (session === 'unknown') return;
    const controller = new AbortController();
    const look = () => {
      if (document.visibilityState !== 'visible') return;
      isSignedIn(controller.signal).then(
        (signedIn) => {
          if (signedIn) change('in');
          else end();
        },
        () => {
          // Nothing is known then. The next request or the form reports a server that does not answer.
        },
      );
    };
    document.addEventListener('visibilitychange', look);
    return () => {
      document.removeEventListener('visibilitychange', look);
      controller.abort();
    };
  }, [session, change, end]);

  // Signing out on purpose in one tab empties all of them at once, without waiting to be looked at.
  const tabs = useRef<BroadcastChannel>(null);
  useEffect(() => {
    const channel = new BroadcastChannel('rankwise-session');
    channel.addEventListener('message', ({ data }) => {
      if (data === SIGNED_OUT) change('closed');
    });
    tabs.current = channel;
    return () => {
      channel.close();
    };
  }, [change]);

  const isOut = session === 'out' || session === 'closed' || session === 'ended';
  const wasOut = useRef(false);
  useLayoutEffect(() => {
    // The form had the focus and is gone.
    if (session === 'in' && wasOut.current && document.activeElement === document.body) {
      document.querySelector('main')?.focus({ preventScroll: true });
    }
    wasOut.current = isOut;
  }, [session, isOut]);

  const onSignedIn = useCallback(() => {
    change('in');
  }, [change]);
  const onSignedOut = useCallback(() => {
    change('closed');
    tabs.current?.postMessage(SIGNED_OUT);
  }, [change]);

  if (session === 'unknown') {
    return (
      <Waiting
        error={error}
        onRetry={() => {
          setAttempt((count) => count + 1);
        }}
      />
    );
  }
  if (isOut) {
    return <SignInPage reason={session === 'out' ? null : session} onSignedIn={onSignedIn} />;
  }
  return (
    <SignedOutContext value={onSignedOut}>
      <DraftsContext value={drafts}>{children}</DraftsContext>
    </SignedOutContext>
  );
}

/** Before the session is known: the header alone, so that nothing flashes that may not be shown. */
function Waiting({ error, onRetry }: { error: ApiError | null; onRetry: () => void }) {
  const slow = useDelayed(error === null);
  return (
    <>
      <Header />
      <main className="wrap page">
        <h1 className="vh">Rankwise</h1>
        {slow && (
          <p className="dim" role="status">
            Checking your session
          </p>
        )}
        {error && (
          <ErrorPanel title="Rankwise does not answer" message={error.message} code={error.code}>
            <button className="btn pri" type="button" onClick={onRetry}>
              Try again
            </button>
          </ErrorPanel>
        )}
      </main>
    </>
  );
}
