import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';

import { App } from '../App';
import { failure, stubFetch } from '../test/fetch';
import { type MockReply, TOKEN } from '../test/mockApi';

const ASKED = '/?q=backoff&mode=keyword&k=20';
const REPOSITORY = 'https://github.com/example/courier-next';

function open(path: string) {
  window.history.replaceState(null, '', path);
  return render(<App />);
}

const address = () => window.location.pathname + window.location.search;
const field = () => screen.findByLabelText('Access token');

function signedOut(...stub: Parameters<typeof stubFetch>) {
  const stubbed = stubFetch(...stub);
  stubbed.api.signedIn = false;
  return stubbed;
}

test('asks for the token first and then shows the address that was asked for', async () => {
  const { calls, fetchMock } = signedOut();
  open(ASKED);
  const token = await field();
  expect(token).toHaveFocus();
  expect(document.title).toBe('Sign in - Rankwise');
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  // Nothing behind the page is asked for without a session.
  expect(fetchMock.mock.calls.map(([input]) => input)).toEqual(['/api/session']);

  await userEvent.type(token, `${TOKEN}{Enter}`);
  expect(await screen.findByRole('heading', { name: /^\d+ results$/ })).toBeVisible();
  expect(address()).toBe(ASKED);
  expect(calls('/api/search')[0]?.searchParams.get('k')).toBe('20');
});

test('a browser with a session never sees the sign-in page', async () => {
  stubFetch();
  open('/sources');
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Access token')).not.toBeInTheDocument();
  expect(await screen.findByRole('navigation')).toBeVisible();
});

test('the token goes to the session endpoint and nowhere else', async () => {
  const { fetchMock } = signedOut();
  const log = vi.spyOn(console, 'log');
  const logError = vi.spyOn(console, 'error');
  const { container } = open(ASKED);
  // A copied line brings spaces and a line break along.
  fireEvent.change(await field(), { target: { value: ` ${TOKEN} ` } });
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
  await screen.findByRole('navigation');

  const withToken = fetchMock.mock.calls.filter(([input, init]) =>
    JSON.stringify([input, init?.headers, init?.body]).includes(TOKEN),
  );
  expect(withToken).toHaveLength(1);
  expect(withToken[0]?.[0]).toBe('/api/session');
  expect(withToken[0]?.[1]).toMatchObject({
    method: 'POST',
    body: JSON.stringify({ token: TOKEN }),
  });
  for (const call of fetchMock.mock.calls) {
    expect(new Headers(call[1]?.headers).has('Authorization')).toBe(false);
  }
  expect(container.innerHTML).not.toContain(TOKEN);
  expect(
    JSON.stringify([
      Object.entries(localStorage),
      Object.entries(sessionStorage),
      window.history.state,
    ]),
  ).not.toContain(TOKEN);
  expect(window.location.href).not.toContain(TOKEN);
  expect(JSON.stringify([log.mock.calls, logError.mock.calls])).not.toContain(TOKEN);
});

test('a password manager finds a name and a password', async () => {
  signedOut();
  const { container } = open('/');
  const token = await field();
  expect(token).toHaveAttribute('type', 'password');
  expect(token).toHaveAttribute('autocomplete', 'current-password');
  expect(container.querySelector('form [autocomplete="username"]')).toHaveValue('rankwise');

  await userEvent.click(screen.getByRole('button', { name: 'Show the token' }));
  expect(token).toHaveAttribute('type', 'text');
  await userEvent.click(screen.getByRole('button', { name: 'Hide the token' }));
  expect(token).toHaveAttribute('type', 'password');
});

test('a wrong token empties the field for the next try', async () => {
  signedOut();
  open('/');
  const token = await field();
  await userEvent.type(token, 'wrong{Enter}');
  expect(await screen.findByRole('alert')).toHaveTextContent('This is not the right token.');
  expect(token).toHaveValue('');
  expect(token).toHaveFocus();
  expect(token).toBeInvalid();
  expect(token).toHaveAccessibleDescription(/not the right token/);

  await userEvent.type(token, TOKEN);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  await userEvent.keyboard('{Enter}');
  expect(await screen.findByRole('navigation')).toBeVisible();
});

test('an empty field is not sent', async () => {
  const { calls } = signedOut();
  open('/');
  await field();
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
  expect(screen.getByRole('alert')).toHaveTextContent('Paste the token first.');
  expect(calls('/api/session')).toHaveLength(1);
});

test('after too many wrong tokens the right one can be sent at once', async () => {
  const { calls } = signedOut();
  open('/');
  const token = await field();
  for (let attempt = 0; attempt < 11; attempt += 1) {
    fireEvent.change(token, { target: { value: 'wrong' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => {
      expect(token).toHaveValue('');
    });
  }
  expect(screen.getByRole('alert')).toHaveTextContent(/^Too many wrong tokens/);
  expect(screen.getByRole('alert')).toHaveTextContent('The right one still works');
  expect(token).toHaveFocus();
  expect(token).toBeInvalid();
  const button = screen.getByRole('button', { name: 'Sign in' });
  expect(button).toHaveAttribute('aria-disabled', 'false');

  const sent = calls('/api/session').length;
  await userEvent.type(token, `${TOKEN}{Enter}`);
  expect(await screen.findByRole('navigation')).toBeVisible();
  expect(calls('/api/session')).toHaveLength(sent + 1);
});

test('a server that does not answer keeps the token in the field', async () => {
  signedOut((_url, method) => {
    if (method === 'POST') throw new TypeError('Failed to fetch');
    return undefined;
  });
  open('/');
  const token = await field();
  await userEvent.type(token, `${TOKEN}{Enter}`);
  expect(await screen.findByRole('alert')).toHaveTextContent('The server did not answer.');
  expect(token).toHaveValue(TOKEN);
  expect(token).toBeValid();
});

test('without an answer about the session there is no form, and the page tries again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let down = true;
    stubFetch((url) => {
      if (down && url.pathname === '/api/session') throw new TypeError('Failed to fetch');
      return undefined;
    });
    open('/');
    expect(await screen.findByRole('alert')).toHaveTextContent('Rankwise does not answer');
    expect(screen.queryByLabelText('Access token')).not.toBeInTheDocument();
    down = false;
    await act(() => vi.advanceTimersByTimeAsync(4000));
    expect(await screen.findByRole('navigation')).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
});

test('Sign out closes the session and leaves nothing of the page behind', async () => {
  const { api } = stubFetch();
  const { container } = open(ASKED);
  await screen.findByRole('heading', { name: /^\d+ results$/ });
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  expect(await screen.findByText('You are signed out.')).toBeVisible();
  expect(api.signedIn).toBe(false);
  expect(container.querySelector('.hit, nav')).toBeNull();
});

test('Sign out that does not reach the server says that the session is still there', async () => {
  stubFetch((_url, method) => {
    if (method === 'DELETE') throw new TypeError('Failed to fetch');
    return undefined;
  });
  open('/sources');
  await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('You are still signed in');
  expect(screen.getByRole('navigation')).toBeVisible();
});

const becomeVisible = () => fireEvent(document, new Event('visibilitychange'));

async function signInAgain() {
  await userEvent.type(await field(), `${TOKEN}{Enter}`);
  await screen.findByRole('navigation');
}

test('a session that ends in the middle of work keeps the address and loads the results again', async () => {
  const { api, calls } = stubFetch();
  const { container } = open(ASKED);
  await screen.findByRole('heading', { name: /^\d+ results$/ });
  await userEvent.type(screen.getByRole('textbox', { name: 'Search query' }), ' retry');
  const before = calls('/api/search').length;

  api.signedIn = false;
  await userEvent.click(screen.getByRole('radio', { name: 'Vector' }));
  expect(await screen.findByText(/^Your session ended/)).toBeVisible();
  expect(address()).toBe('/?q=backoff+retry&mode=vector&k=20');
  // Nothing that the server returned is left, not even out of sight.
  expect(container.querySelector('.hit, nav, .map, option')).toBeNull();
  expect(container.innerHTML).not.toMatch(/next_delay|courier/);

  await signInAgain();
  expect(await screen.findByRole('textbox', { name: 'Search query' })).toHaveValue('backoff retry');
  expect(await screen.findByText(/for backoff retry, ranked by vector/)).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(calls('/api/search').length).toBe(before + 2);
});

test('a query that was typed but not sent is still in the box', async () => {
  const { api, calls } = stubFetch();
  open(ASKED);
  await screen.findByRole('heading', { name: /^\d+ results$/ });
  await userEvent.type(screen.getByRole('textbox', { name: 'Search query' }), ' with jitter');
  api.signedIn = false;
  becomeVisible();
  await signInAgain();
  expect(screen.getByRole('textbox', { name: 'Search query' })).toHaveValue('backoff with jitter');
  expect(await screen.findByRole('heading', { name: /^\d+ results$/ })).toBeVisible();
  expect(calls('/api/search').at(-1)?.searchParams.get('q')).toBe('backoff');
});

test('a form that could not be sent is still there after signing in again', async () => {
  const { api } = stubFetch();
  open('/experiments/new');
  await userEvent.type(await screen.findByRole('textbox', { name: 'Name' }), 'Half a day of work');
  await userEvent.click(screen.getByRole('button', { name: 'Add variant' }));
  api.signedIn = false;
  await userEvent.click(screen.getByRole('button', { name: 'Run experiment' }));
  await signInAgain();

  expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('Half a day of work');
  expect(screen.getByDisplayValue('Hybrid RRF copy')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Your session ended while this was being sent',
  );
  await userEvent.click(screen.getByRole('button', { name: 'Run experiment' }));
  expect(await screen.findByRole('heading', { name: 'Half a day of work' })).toBeVisible();
});

test('a repository that could not be added is still in its field', async () => {
  const { api } = stubFetch();
  const { container } = open('/sources');
  await screen.findByRole('row', { name: /^courier/ });
  await userEvent.type(screen.getByRole('textbox', { name: 'Repository URL' }), REPOSITORY);
  api.signedIn = false;
  await userEvent.click(screen.getByRole('button', { name: 'Index repository' }));
  await screen.findByText(/^Your session ended/);
  expect(container.innerHTML).not.toContain('src/courier');

  await signInAgain();
  expect(await screen.findByRole('textbox', { name: 'Repository URL' })).toHaveValue(REPOSITORY);
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Your session ended while this was being sent',
  );
});

test('what was typed comes back once, and not after signing out', async () => {
  const { api } = stubFetch();
  open('/sources');
  const type = async (text: string) => {
    await userEvent.type(await screen.findByRole('textbox', { name: 'Repository URL' }), text);
  };
  await type('https://one');
  api.signedIn = false;
  becomeVisible();
  await signInAgain();
  expect(await screen.findByRole('textbox', { name: 'Repository URL' })).toHaveValue('https://one');
  await userEvent.click(screen.getByRole('link', { name: 'Search' }));
  await userEvent.click(screen.getByRole('link', { name: 'Sources' }));
  expect(await screen.findByRole('textbox', { name: 'Repository URL' })).toHaveValue('');

  await type('https://two');
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  await signInAgain();
  expect(await screen.findByRole('textbox', { name: 'Repository URL' })).toHaveValue('');
});

/** A single answer that arrives when the test says so. */
function late() {
  let send: (reply: MockReply) => void = () => undefined;
  const reply = new Promise<MockReply>((resolve) => {
    send = resolve;
  });
  return {
    reply,
    send: (value: MockReply) =>
      act(async () => {
        send(value);
        await new Promise((resolve) => setTimeout(resolve, 30));
      }),
  };
}

const UNAUTHENTICATED = failure(401, 'unauthenticated', 'Sign in first');

test('a 401 of an earlier session does not end a newer one', async () => {
  const old = late();
  const { api } = stubFetch((_url, method) =>
    method === 'POST' && _url.pathname === '/api/experiments' ? old.reply : undefined,
  );
  open('/experiments/new');
  await userEvent.type(await screen.findByRole('textbox', { name: 'Name' }), 'Half a day of work');
  await userEvent.click(screen.getByRole('button', { name: 'Run experiment' }));
  api.signedIn = false;
  becomeVisible();
  await signInAgain();

  await old.send(UNAUTHENTICATED);
  expect(screen.getByRole('navigation')).toBeVisible();
  expect(screen.queryByLabelText('Access token')).not.toBeInTheDocument();
  expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('Half a day of work');
});

test('a search of an earlier session that is refused late does not end a newer one', async () => {
  const old = late();
  let first = true;
  stubFetch((url) => {
    if (url.pathname !== '/api/search' || !first) return undefined;
    first = false;
    return old.reply;
  });
  open(ASKED);
  await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
  await signInAgain();
  expect(await screen.findByRole('heading', { name: /^\d+ results$/ })).toBeVisible();
  await old.send(UNAUTHENTICATED);
  expect(screen.getByRole('heading', { name: /^\d+ results$/ })).toBeVisible();
});

test('a late answer about an earlier session changes nothing in a newer one', async () => {
  const old = late();
  let hold = false;
  stubFetch((url, method) => {
    if (!hold || method !== 'GET' || url.pathname !== '/api/session') return undefined;
    hold = false;
    return old.reply;
  });
  open('/sources');
  await screen.findByRole('navigation');
  hold = true;
  becomeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  await signInAgain();
  await old.send({ status: 200, body: { signed_in: false } });
  expect(screen.getByRole('navigation')).toBeVisible();
});

test('a late answer that there was a session does not undo a sign-out', async () => {
  const old = late();
  let hold = false;
  stubFetch((url, method) =>
    hold && method === 'GET' && url.pathname === '/api/session' ? old.reply : undefined,
  );
  open('/sources');
  await screen.findByRole('navigation');
  hold = true;
  becomeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  expect(await screen.findByText('You are signed out.')).toBeVisible();
  await old.send({ status: 200, body: { signed_in: true } });
  expect(screen.getByText('You are signed out.')).toBeVisible();
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
});

test('a late sign-out of an earlier session does not close a newer one', async () => {
  const old = late();
  const { api } = stubFetch((_url, method) => (method === 'DELETE' ? old.reply : undefined));
  open('/sources');
  await userEvent.click(await screen.findByRole('button', { name: 'Sign out' }));
  api.signedIn = false;
  becomeVisible();
  await signInAgain();
  await old.send({ status: 204, body: null });
  expect(screen.getByRole('navigation')).toBeVisible();
});

test('pages behind the sign-in page ask for nothing', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const { api, fetchMock } = stubFetch();
    open('/sources');
    await screen.findByRole('progressbar');
    api.signedIn = false;
    await screen.findByText(/^Your session ended/, undefined, { timeout: 3000 });
    const before = fetchMock.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(fetchMock.mock.calls).toHaveLength(before);
  } finally {
    vi.useRealTimers();
  }
});

test('signing in from another tab opens this one too', async () => {
  const { api } = signedOut();
  open('/sources');
  await field();
  api.signedIn = true;
  fireEvent(document, new Event('visibilitychange'));
  expect(await screen.findByRole('heading', { name: 'Sources' })).toBeVisible();
});

test('the theme that is chosen on the sign-in page stays', async () => {
  signedOut();
  document.documentElement.dataset.theme = 'dark';
  open('/');
  const token = await field();
  await userEvent.click(screen.getByRole('button', { name: /^Light/ }));
  await userEvent.type(token, `${TOKEN}{Enter}`);
  const header = await screen.findByRole('banner');
  await waitFor(() => {
    expect(within(header).getByRole('button', { name: /^Dark/ })).toBeVisible();
  });
  expect(document.documentElement).toHaveAttribute('data-theme', 'light');
});

test('a proxy without an API behind it counts as no answer, not as signed out', async () => {
  let down = true;
  stubFetch((url) =>
    down && url.pathname === '/api/session' ? { status: 502, body: 'Bad Gateway' } : undefined,
  );
  open('/sources');
  expect(await screen.findByRole('alert')).toHaveTextContent('The API is not reachable right now.');
  expect(screen.queryByLabelText('Access token')).not.toBeInTheDocument();
  down = false;
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('navigation')).toBeVisible();
});

test('a tab that is looked at again notices that its session ran out, and keeps what was typed', async () => {
  const { api } = stubFetch();
  open('/experiments/new');
  await userEvent.type(await screen.findByRole('textbox', { name: 'Name' }), 'Half a day of work');
  api.signedIn = false;
  becomeVisible();
  expect(await screen.findByText(/^Your session ended/)).toBeVisible();
  expect(screen.queryByRole('navigation')).not.toBeInTheDocument();

  await userEvent.type(await field(), `${TOKEN}{Enter}`);
  expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('Half a day of work');
});

test('a tab that is looked at again stays as it is with a session or without an answer', async () => {
  let down = false;
  const { calls } = stubFetch((url) => {
    if (down && url.pathname === '/api/session') throw new TypeError('Failed to fetch');
    return undefined;
  });
  open('/experiments/new');
  await screen.findByRole('textbox', { name: 'Name' });
  for (const asked of [2, 3]) {
    becomeVisible();
    await waitFor(() => {
      expect(calls('/api/session')).toHaveLength(asked);
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(screen.getByRole('textbox', { name: 'Name' })).toBeVisible();
    down = true;
  }
});

test('Sign out removes the page from the other tabs at once', async () => {
  const { calls } = stubFetch();
  const here = open(ASKED);
  const there = render(<App />);
  const tab = within(there.container);
  await within(here.container).findByRole('heading', { name: /^\d+ results$/ });
  await tab.findByRole('heading', { name: /^\d+ results$/ });
  const heard = vi.fn();
  const channel = new BroadcastChannel('rankwise-session');
  channel.addEventListener('message', (event) => {
    heard(event.data);
  });

  const before = calls('/api/session').length;
  await userEvent.click(within(here.container).getByRole('button', { name: 'Sign out' }));
  expect(await tab.findByText('You are signed out.')).toBeVisible();
  expect(there.container.querySelector('.hit, nav')).toBeNull();
  // It was told. It did not have to ask.
  expect(calls('/api/session')).toHaveLength(before + 1);
  expect(heard.mock.calls).toEqual([['signed-out']]);
  channel.close();
});

test('Sign out elsewhere also counts for a tab whose session ended', async () => {
  const { api } = stubFetch();
  const { container } = open(ASKED);
  await screen.findByRole('heading', { name: /^\d+ results$/ });
  api.signedIn = false;
  becomeVisible();
  await screen.findByText(/^Your session ended/);

  const other = new BroadcastChannel('rankwise-session');
  other.postMessage('signed-out');
  expect(await screen.findByText('You are signed out.')).toBeVisible();
  expect(container.querySelector('.hit, nav')).toBeNull();
  other.close();
});
