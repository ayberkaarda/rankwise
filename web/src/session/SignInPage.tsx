import '../styles/sign-in.css';

import { Fragment, type SyntheticEvent, useEffect, useRef, useState } from 'react';

import { type ApiError, signIn, toApiError } from '../api/client';
import { Header } from '../components/Header';
import { Icon } from '../components/Icon';
import { Problem } from '../components/Problem';

/** Prints the token of the Compose stack. The README names the same command. */
const TOKEN_COMMAND = 'docker compose -f deploy/docker-compose.yml run --rm -T roles access-token';

interface SignInPageProps {
  /** Why a person who had a session sees this page, or null for one who comes to it first. */
  reason: 'closed' | 'ended' | null;
  onSignedIn: () => void;
}

export function SignInPage({ reason, onSignedIn }: SignInPageProps) {
  // The field is read when the form is sent and the token is never copied into the state of the page.
  const input = useRef<HTMLInputElement>(null);
  const [visible, setVisible] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [empty, setEmpty] = useState(false);
  const [wait, setWait] = useWait();

  useEffect(() => {
    document.title = 'Sign in - Rankwise';
    input.current?.focus();
  }, []);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    const field = input.current;
    if (!field || busy || wait !== null) return;
    // A copied line often brings its line break or a space along.
    const token = field.value.trim();
    setEmpty(!token);
    setError(null);
    if (!token) {
      field.focus();
      return;
    }
    setBusy(true);
    setVisible(false);
    try {
      await signIn(token);
      field.value = '';
      onSignedIn();
    } catch (reason) {
      const problem = toApiError(reason);
      setError(problem);
      if (problem.code === 'too_many_attempts') setWait(problem.retryAfter);
      // A wrong token is of no more use. After any other failure it may still be the right one.
      if (problem.status === 401 || problem.status === 422) field.value = '';
      field.focus();
    }
    setBusy(false);
  }

  const wrong = empty || error?.status === 401 || error?.status === 422;
  const limited = error?.code === 'too_many_attempts';

  return (
    <>
      <Header />
      <main className="door">
        <form className="sign-in" onSubmit={(event) => void submit(event)}>
          <div className="intro">
            <h1>Sign in</h1>
            {reason && (
              <p className="notice" role="status">
                <Icon name={reason === 'closed' ? 'done' : 'waiting'} />
                {reason === 'closed'
                  ? 'You are signed out.'
                  : 'Your session ended. Sign in to go on where you were.'}
              </p>
            )}
            <p className="lede">Paste the access token. On the server, this command prints it:</p>
            <code>
              {/* A line may end between the words, but not at a hyphen within a name. */}
              {TOKEN_COMMAND.split(' ').map((word, index) => (
                <Fragment key={word}>
                  {index > 0 && ' '}
                  <span>{word}</span>
                </Fragment>
              ))}
            </code>
          </div>
          {/* There are no accounts, but a password manager files a token under a name. */}
          <input
            className="vh"
            type="text"
            name="username"
            autoComplete="username"
            value="rankwise"
            readOnly
            tabIndex={-1}
            aria-hidden="true"
          />
          <div className="field">
            <label className="label" htmlFor="token">
              Access token
            </label>
            <div className="secret">
              <Lines />
              <input
                ref={input}
                className="input"
                id="token"
                name="password"
                type={visible ? 'text' : 'password'}
                autoComplete="current-password"
                autoCapitalize="none"
                spellCheck={false}
                readOnly={busy}
                aria-invalid={wrong}
                aria-describedby={wrong || error ? 'token-problem' : undefined}
                onInput={() => {
                  setEmpty(false);
                  if (!limited) setError(null);
                }}
              />
              <button
                className="txt"
                type="button"
                aria-label={visible ? 'Hide the token' : 'Show the token'}
                onClick={() => {
                  setVisible(!visible);
                }}
              >
                {visible ? 'Hide' : 'Show'}
              </button>
            </div>
            {limited && wait !== null ? (
              <Countdown seconds={wait} />
            ) : (
              <Problem id="token-problem" message={messageFor(error, empty)} />
            )}
            <p className="vh" role="status">
              {limited && wait === null && error.retryAfter !== null && 'You can try again now.'}
            </p>
          </div>
          <button className="btn pri" type="submit" aria-disabled={busy || wait !== null}>
            {busy ? 'Checking' : 'Sign in'}
          </button>
          <p className="meta">You stay signed in here for 12 hours.</p>
        </form>
      </main>
    </>
  );
}

function messageFor(error: ApiError | null, empty: boolean): string | null {
  if (empty) return 'Paste the token first.';
  if (!error) return null;
  if (error.status === 401 || error.status === 422) {
    return 'This is not the right token. Copy it again and paste all of it.';
  }
  if (error.code === 'too_many_attempts') {
    return error.retryAfter === null ? 'Too many wrong tokens. Try again in a minute.' : null;
  }
  if (error.code === 'network_error') return 'The server did not answer. Try again in a moment.';
  return error.message;
}

/**
 * Seconds that are left to wait, or null. It counts towards a point in time, because a tab in the
 * background runs its timers late.
 */
function useWait(): [number | null, (seconds: number | null) => void] {
  const [end, setEnd] = useState<number | null>(null);
  const [left, setLeft] = useState<number | null>(null);

  useEffect(() => {
    if (end === null) return;
    const timer = setInterval(() => {
      const seconds = Math.ceil((end - Date.now()) / 1000);
      setLeft(seconds > 0 ? seconds : null);
      if (seconds <= 0) setEnd(null);
    }, 250);
    return () => {
      clearInterval(timer);
    };
  }, [end]);

  return [
    left,
    (seconds) => {
      const waits = seconds !== null && seconds > 0;
      setEnd(waits ? Date.now() + seconds * 1000 : null);
      setLeft(waits ? seconds : null);
    },
  ];
}

/** The time is read out once. After that it only changes for the eye. */
function Countdown({ seconds }: { seconds: number }) {
  const [first] = useState(seconds);
  return (
    <div id="token-problem">
      <p className="vh" role="alert">
        Too many wrong tokens. Try again in {duration(first)}.
      </p>
      <p className="problem" aria-hidden="true">
        <Icon name="failed" />
        <span>
          Too many wrong tokens. Try again in <b className="num">{duration(seconds)}</b>.
        </span>
      </p>
    </div>
  );
}

function duration(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return [minutes > 0 && `${minutes} min`, (rest > 0 || minutes === 0) && `${rest} s`]
    .filter(Boolean)
    .join(' ');
}

/** The two rankings of the brand mark come in from the edge of the page and lead to the field as one. */
function Lines() {
  return (
    <svg className="lines" viewBox="0 0 520 300" preserveAspectRatio="none" aria-hidden="true">
      <path d="M0 12C250 12 250 150 440 150" stroke="var(--kw)" />
      <path d="M0 288C250 288 250 150 440 150" stroke="var(--vec)" />
      <path d="M440 150H520" stroke="var(--ink)" />
    </svg>
  );
}
