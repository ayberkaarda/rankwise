import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';

import { App } from '../App';
import { failure, stubFetch } from '../test/fetch';
import { TOKEN } from '../test/mockApi';

const ASKED = '/?q=backoff&mode=keyword&k=20';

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

test('too many attempts count down and then let in again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let blocked = true;
    const { calls } = signedOut((url, method) =>
      blocked && method === 'POST' && url.pathname === '/api/session'
        ? {
            ...failure(429, 'too_many_attempts', 'Too many wrong tokens'),
            headers: { 'Retry-After': '65' },
          }
        : undefined,
    );
    open('/');
    const token = await field();
    fireEvent.change(token, { target: { value: TOKEN } });
    const button = screen.getByRole('button', { name: 'Sign in' });
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again in 1 min 5 s.');
    expect(button).toHaveAttribute('aria-disabled', 'true');
    const sent = calls('/api/session').length;
    fireEvent.click(button);
    expect(calls('/api/session')).toHaveLength(sent);

    await act(() => vi.advanceTimersByTimeAsync(23_000));
    expect(screen.getByText(/^4[12] s$/)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(43_000));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('You can try again now.')).toBeInTheDocument();
    expect(button).toHaveAttribute('aria-disabled', 'false');

    // The token was never judged, so it is still there.
    expect(token).toHaveValue(TOKEN);
    blocked = false;
    fireEvent.click(button);
    expect(await screen.findByRole('navigation')).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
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

test('a session that ends in the middle of work keeps the address and what was typed', async () => {
  const { api, calls } = stubFetch();
  open(ASKED);
  await screen.findByRole('heading', { name: /^\d+ results$/ });
  await userEvent.type(screen.getByRole('textbox', { name: 'Search query' }), ' retry');
  const before = calls('/api/search').length;
  const scrollTo = vi.fn();
  vi.stubGlobal('scrollTo', scrollTo);
  vi.stubGlobal('scrollY', 700);

  api.signedIn = false;
  await userEvent.click(screen.getByRole('radio', { name: 'Vector' }));
  expect(await screen.findByText(/^Your session ended/)).toBeVisible();
  expect(screen.queryByRole('textbox', { name: 'Search query' })).not.toBeInTheDocument();
  expect(address()).toBe('/?q=backoff+retry&mode=vector&k=20');

  await userEvent.type(await field(), `${TOKEN}{Enter}`);
  expect(await screen.findByRole('textbox', { name: 'Search query' })).toHaveValue('backoff retry');
  expect(await screen.findByText(/for backoff retry, ranked by vector/)).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(calls('/api/search').length).toBe(before + 2);
  expect(scrollTo).toHaveBeenLastCalledWith(0, 700);
});

test('a form that could not be sent is still there after signing in again', async () => {
  const { api } = stubFetch();
  open('/experiments/new');
  await userEvent.type(await screen.findByRole('textbox', { name: 'Name' }), 'Half a day of work');
  api.signedIn = false;
  await userEvent.click(screen.getByRole('button', { name: 'Run experiment' }));
  await userEvent.type(await field(), `${TOKEN}{Enter}`);

  expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('Half a day of work');
  expect(screen.getByRole('alert')).toHaveTextContent('Your session had ended');
  await userEvent.click(screen.getByRole('button', { name: 'Run experiment' }));
  expect(await screen.findByRole('heading', { name: 'Half a day of work' })).toBeVisible();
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
