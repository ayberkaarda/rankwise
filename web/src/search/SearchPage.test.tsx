import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';

import { App } from '../App';
import { failure, stubFetch } from '../test/fetch';

const QUERY = 'retry with exponential backoff';
const SEARCHED = '/?q=retry+with+exponential+backoff';

function open(path: string) {
  window.history.replaceState(null, '', path);
  return render(<App />);
}

const address = () => window.location.pathname + window.location.search;

const titles = () =>
  within(screen.getByRole('region', { name: 'Results' }))
    .getAllByRole('heading', { level: 3 })
    .map((heading) => heading.textContent);

test('starts in the box and searches on Enter', async () => {
  const { calls } = stubFetch();
  const user = userEvent.setup();
  open('/');
  expect(screen.getByRole('textbox', { name: 'Search query' })).toHaveFocus();
  expect(calls('/api/search')).toHaveLength(0);

  await user.keyboard(`${QUERY}{Enter}`);
  expect(await screen.findByRole('heading', { name: '10 results' })).toBeVisible();
  expect(address()).toBe(SEARCHED);
  expect(titles()[0]).toBe('RetryPolicy.next_delay');
  expect(screen.getByText(`10 results for ${QUERY}, ranked by RRF`)).toHaveRole('status');
  expect(document.title).toBe(`${QUERY} - Rankwise`);
});

test('offers one real query of each category before the first search', async () => {
  stubFetch();
  open('/');
  await userEvent.click(await screen.findByRole('button', { name: 'ConnectionPool' }));
  expect(address()).toBe('/?q=ConnectionPool');
  expect(screen.getByRole('textbox')).toHaveValue('ConnectionPool');
});

test('reads every setting from the address', async () => {
  const { calls } = stubFetch();
  open(`${SEARCHED}&fusion=weighted&alpha=0.7&k=20`);
  await screen.findByRole('heading', { name: '12 results' });
  expect(screen.getByRole('radio', { name: 'Weighted' })).toBeChecked();
  expect(screen.getByRole('slider', { name: 'Balance' })).toHaveAttribute(
    'aria-valuetext',
    'Vector 70%, keyword 30%',
  );
  expect(Object.fromEntries(calls('/api/search')[0]?.searchParams ?? [])).toEqual({
    q: QUERY,
    k: '20',
    mode: 'hybrid',
    fusion: 'weighted',
    alpha: '0.7',
  });
});

test('ranks again when a setting changes and shows where each result was', async () => {
  stubFetch();
  const user = userEvent.setup();
  open(SEARCHED);
  await screen.findByRole('heading', { name: '10 results' });
  expect(screen.queryByText(/^was /)).not.toBeInTheDocument();
  const before = titles();

  await user.click(screen.getByRole('radio', { name: 'Weighted' }));
  const notes = await screen.findAllByText(/^was \d+$/);
  expect(address()).toBe(`${SEARCHED}&fusion=weighted`);
  expect(titles()).not.toEqual(before);
  for (const note of notes) {
    const title = note.closest('li')?.querySelector('h3')?.textContent ?? '';
    expect(note).toHaveTextContent(`was ${before.indexOf(title) + 1}`);
  }

  // A new query starts over.
  await user.clear(screen.getByRole('textbox'));
  await user.type(screen.getByRole('textbox'), 'backoff{Enter}');
  await waitFor(() => {
    expect(screen.queryByText(/^was /)).not.toBeInTheDocument();
  });
});

test('the slider gives keyword more weight to the right and waits for a pause', async () => {
  const { calls } = stubFetch();
  open(`${SEARCHED}&fusion=weighted`);
  await screen.findByRole('heading', { name: '10 results' });
  const slider = screen.getByRole('slider', { name: 'Balance' });
  for (const value of ['0.55', '0.6', '0.65']) fireEvent.change(slider, { target: { value } });
  expect(slider).toHaveAttribute('aria-valuetext', 'Vector 35%, keyword 65%');
  await waitFor(() => {
    expect(address()).toBe(`${SEARCHED}&fusion=weighted&alpha=0.35`);
  });
  expect(calls('/api/search').map((url) => url.searchParams.get('alpha'))).toEqual(['0.5', '0.35']);
});

test('a drag of the slider is one change: "was" names the order before it', async () => {
  stubFetch();
  open(`${SEARCHED}&fusion=weighted&alpha=0.1`);
  await screen.findByRole('heading', { name: '10 results' });
  const before = titles();
  const slider = screen.getByRole('slider', { name: 'Balance' });

  fireEvent.pointerDown(slider);
  fireEvent.change(slider, { target: { value: '0.6' } });
  await waitFor(() => {
    expect(address()).toContain('alpha=0.4');
  });
  await screen.findAllByText(/^was /);
  fireEvent.change(slider, { target: { value: '0.1' } });
  fireEvent.pointerUp(slider);
  // Let go means now: there is no wait for a pause.
  expect(address()).toContain('alpha=0.9');
  await screen.findByText(/vector 90%/);

  for (const note of screen.getAllByText(/^was \d+$/)) {
    const title = note.closest('li')?.querySelector('h3')?.textContent ?? '';
    expect(note).toHaveTextContent(`was ${before.indexOf(title) + 1}`);
  }
});

test.each([
  ['Keyword', '8 results', 'Keyword score 0.512'],
  ['Vector', '10 results', 'Vector similarity 0.842'],
])('%s mode has no fusion controls, reasons or map', async (mode, count, best) => {
  stubFetch();
  open(SEARCHED);
  await screen.findByRole('heading', { name: 'Rank map' });
  await userEvent.click(screen.getByRole('radio', { name: mode }));
  expect(await screen.findByRole('img', { name: best })).toBeVisible();
  expect(screen.getByRole('heading', { name: count })).toBeVisible();
  expect(screen.queryByRole('radio', { name: 'RRF' })).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Rank map' })).not.toBeInTheDocument();
  expect(screen.queryByText(/pulled it up|Both sides agree|only\./)).not.toBeInTheDocument();
});

test('keyword search without a match offers vector search', async () => {
  stubFetch();
  open('/?q=zookeeper+quorum&mode=keyword');
  expect(await screen.findByRole('heading', { name: /No chunk contains/ })).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: 'Search by vector' }));
  expect(await screen.findByRole('heading', { name: '10 results' })).toBeVisible();
  expect(address()).toBe('/?q=zookeeper+quorum&mode=vector');
});

test('a missing embedding model offers keyword search, which does not need it', async () => {
  stubFetch((url) =>
    url.pathname === '/api/search' && url.searchParams.get('mode') !== 'keyword'
      ? failure(503, 'embedder_unavailable', 'embedder is not loaded')
      : undefined,
  );
  open(SEARCHED);
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('embedder_unavailable');
  await userEvent.click(within(alert).getByRole('button', { name: 'Search by keyword' }));
  expect(await screen.findByRole('heading', { name: '8 results' })).toBeVisible();
});

test('a server that does not answer can be asked again', async () => {
  let down = true;
  stubFetch((url) => {
    if (url.pathname === '/api/search' && down) throw new TypeError('Failed to fetch');
    return undefined;
  });
  open(SEARCHED);
  expect(await screen.findByRole('alert')).toHaveTextContent('network_error');
  down = false;
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('heading', { name: '10 results' })).toBeVisible();
});

test('a late answer never replaces a newer one', async () => {
  const { api, fetchMock } = stubFetch();
  open(SEARCHED);
  await screen.findByRole('heading', { name: '10 results' });

  let answerLate!: (response: Response) => void;
  const late = new Promise<Response>((resolve) => {
    answerLate = resolve;
  });
  fetchMock.mockImplementationOnce(() => late);
  fireEvent.click(screen.getByRole('radio', { name: 'Vector' }));
  fireEvent.click(screen.getByRole('radio', { name: 'Keyword' }));
  await screen.findByRole('heading', { name: '8 results' });

  const { body } = api.handle('GET', new URL('http://localhost/api/search?q=retry&mode=vector'));
  answerLate(Response.json(body));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.getByRole('heading', { name: '8 results' })).toBeVisible();
});

test('says what to do when nothing is indexed', async () => {
  stubFetch((url) =>
    url.pathname === '/api/sources' ? { status: 200, body: { items: [] } } : undefined,
  );
  open('/');
  expect(await screen.findByRole('link', { name: 'Add a source' })).toHaveAttribute(
    'href',
    '/sources',
  );
});

test('opens by itself when the first source is ready', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const { api } = stubFetch();
    api.sources = api.sources.filter(({ status }) => status === 'running');
    open('/');
    expect(await screen.findByText(/gatehouse will/)).toBeVisible();
    api.finish('gatehouse');
    await vi.advanceTimersByTimeAsync(3000);
    expect(await screen.findByText(/Try one of these/)).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
});
