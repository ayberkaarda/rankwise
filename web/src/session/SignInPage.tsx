import '../styles/sign-in.css';

import { Fragment, type SyntheticEvent, useLayoutEffect, useRef, useState } from 'react';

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

  // Before the first paint, so that no key that is typed at once gets lost.
  useLayoutEffect(() => {
    document.title = 'Sign in - Rankwise';
    input.current?.focus();
  }, []);

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    const field = input.current;
    if (!field || busy) return;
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
      // A wrong token is of no more use. After any other failure it may still be the right one.
      if (isWrongToken(problem)) field.value = '';
      field.focus();
    }
    setBusy(false);
  }

  const wrong = empty || (error !== null && isWrongToken(error));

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
                  setError(null);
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
            <Problem id="token-problem" message={messageFor(error, empty)} />
          </div>
          <button className="btn pri" type="submit" aria-disabled={busy}>
            {busy ? 'Checking' : 'Sign in'}
          </button>
          <p className="meta">You stay signed in here for 12 hours.</p>
        </form>
      </main>
    </>
  );
}

/**
 * Whether the server judged the token. The limit after many wrong ones holds for further wrong ones only,
 * so there is nothing to wait for with the right one.
 */
function isWrongToken({ code, status }: ApiError): boolean {
  return status === 401 || status === 422 || code === 'too_many_attempts';
}

function messageFor(error: ApiError | null, empty: boolean): string | null {
  if (empty) return 'Paste the token first.';
  if (!error) return null;
  if (error.code === 'too_many_attempts') {
    return 'Too many wrong tokens. The right one still works: copy it again and paste all of it.';
  }
  if (isWrongToken(error)) {
    return 'This is not the right token. Copy it again and paste all of it.';
  }
  if (error.code === 'network_error') return 'The server did not answer. Try again in a moment.';
  return error.message;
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
