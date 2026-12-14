import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';

import { Pages } from '../App';
import { failure, stubFetch } from '../test/fetch';
import { searchResponse } from '../test/mockApi';

const QUERY = 'retry with exponential backoff';
const SEARCHED = '/?q=retry+with+exponential+backoff';

function open(path: string) {
  window.history.replaceState(null, '', path);
  return render(<Pages />);
}

const pause = (ms: number) => act(() => new Promise((resolve) => setTimeout(resolve, ms)));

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
  expect(screen.queryByText(/added more|Both sides agree|only\./)).not.toBeInTheDocument();
});

test('keyword search without a match offers vector search', async () => {
  stubFetch();
  open('/?q=zookeeper+quorum&mode=keyword');
  expect(await screen.findByRole('heading', { name: /^No keyword results for/ })).toBeVisible();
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

test.each(['queued', 'running', 'failed'] as const)(
  'a source with chunks can be searched while its update is %s',
  async (status) => {
    const { api } = stubFetch();
    api.sources = api.sources
      .filter(({ name }) => name === 'courier')
      .map((source) => ({ ...source, status }));
    open(SEARCHED);
    expect(await screen.findByRole('heading', { name: '10 results' })).toBeVisible();
    expect(
      await screen.findByRole('option', { name: 'courier', hidden: true }),
    ).toBeInTheDocument();
  },
);

test('the same file in two sources makes two results that do not share anything', async () => {
  const other = '0b6f3c52-5f0e-4d53-9a39-8d4f6ad0c0ff';
  stubFetch((url) => {
    if (url.pathname !== '/api/search') return undefined;
    const response = searchResponse(url.searchParams);
    const [first] = response.results;
    if (!first) return undefined;
    const fork = { ...first, source_id: other, source_name: 'courier-fork' };
    const weighted = response.fusion === 'weighted';
    const results = weighted ? [fork, first] : [first, fork];
    return {
      status: 200,
      body: { ...response, results: results.map((result, i) => ({ ...result, rank: i + 1 })) },
    };
  });
  const { container } = open(SEARCHED);
  await screen.findByRole('heading', { name: '2 results' });
  fireEvent.focus(screen.getByRole('link', { name: /^Result 1,/ }));
  expect(container.querySelectorAll('.map g.faded')).toHaveLength(2);

  fireEvent.click(screen.getByRole('radio', { name: 'Weighted' }));
  expect(await screen.findByText('was 2')).toBeVisible();
  expect(screen.getByText('was 1')).toBeVisible();
});

test('going back cancels a slider change that has not run yet', async () => {
  stubFetch();
  open(`${SEARCHED}&fusion=weighted`);
  await screen.findByRole('heading', { name: '10 results' });
  const user = userEvent.setup();
  await user.clear(screen.getByRole('textbox'));
  await user.type(screen.getByRole('textbox'), 'backoff{Enter}');
  expect(address()).toBe('/?q=backoff&fusion=weighted');

  const slider = screen.getByRole('slider', { name: 'Balance' });
  fireEvent.change(slider, { target: { value: '0.9' } });
  act(() => {
    window.history.back();
  });
  await waitFor(() => {
    expect(address()).toBe(`${SEARCHED}&fusion=weighted`);
  });
  await pause(200);
  expect(address()).toBe(`${SEARCHED}&fusion=weighted`);
  expect(slider).toHaveAttribute('aria-valuetext', 'Vector 50%, keyword 50%');
});

test('a finished slider change is a step in the history, a drag is one step', async () => {
  stubFetch();
  open(`${SEARCHED}&fusion=weighted`);
  await screen.findByRole('heading', { name: '10 results' });
  const slider = screen.getByRole('slider', { name: 'Balance' });
  // A new entry cuts off what earlier tests left ahead in the history.
  fireEvent.change(slider, { target: { value: '0.3' } });
  await waitFor(() => {
    expect(address()).toContain('alpha=0.7');
  });
  const steps = window.history.length;

  fireEvent.change(slider, { target: { value: '0.6' } });
  await waitFor(() => {
    expect(address()).toContain('alpha=0.4');
  });
  expect(window.history.length).toBe(steps + 1);

  fireEvent.pointerDown(slider);
  fireEvent.change(slider, { target: { value: '0.7' } });
  await waitFor(() => {
    expect(address()).toContain('alpha=0.3');
  });
  fireEvent.change(slider, { target: { value: '0.8' } });
  fireEvent.pointerUp(slider);
  expect(address()).toContain('alpha=0.2');
  expect(window.history.length).toBe(steps + 2);
});

test('a setting that changes right after the slider keeps both', async () => {
  stubFetch();
  open(`${SEARCHED}&fusion=weighted`);
  await screen.findByRole('heading', { name: '10 results' });
  fireEvent.change(screen.getByRole('slider'), { target: { value: '0.9' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Results' }), { target: { value: '20' } });
  await pause(200);
  expect(address()).toBe(`${SEARCHED}&fusion=weighted&alpha=0.1&k=20`);
});

test('an empty answer is never blamed on the next query', async () => {
  const { fetchMock } = stubFetch();
  open('/?q=zookeeper&mode=keyword');
  expect(await screen.findByRole('heading', { name: /^No keyword results for/ })).toBeVisible();
  fetchMock.mockImplementation(() => new Promise(() => undefined));
  const user = userEvent.setup();
  await user.clear(screen.getByRole('textbox'));
  await user.type(screen.getByRole('textbox'), 'backoff{Enter}');
  expect(screen.queryByText(/No keyword results/)).not.toBeInTheDocument();
  expect(await screen.findByRole('heading', { name: /^Searching/ })).toBeVisible();
});

test('an empty answer to a quoted phrase offers the words without quotes', async () => {
  stubFetch((url) =>
    url.searchParams.get('q')?.includes('"')
      ? { status: 200, body: { ...searchResponse(url.searchParams), results: [] } }
      : undefined,
  );
  open(`/?q=${encodeURIComponent('"backoff retry"')}&mode=keyword`);
  expect(await screen.findByText(/quoted phrase has to occur word for word/)).toBeVisible();
  // Vector search is bound to the phrase too, so it would be a dead end.
  expect(screen.queryByRole('button', { name: 'Search by vector' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Search without quotes' }));
  expect(await screen.findByRole('heading', { name: '8 results' })).toBeVisible();
  expect(address()).toBe('/?q=backoff+retry&mode=keyword');
});

test('the list of sources stays fresh while one is being indexed', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let fail = false;
    const { api } = stubFetch((url) =>
      fail && url.pathname === '/api/sources' ? failure(500, 'internal_error', 'no') : undefined,
    );
    open('/');
    expect(await screen.findByRole('option', { name: 'courier' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'gatehouse' })).not.toBeInTheDocument();
    fail = true;
    await vi.advanceTimersByTimeAsync(4000);
    fail = false;
    api.finish('gatehouse');
    await vi.advanceTimersByTimeAsync(10_000);
    expect(await screen.findByRole('option', { name: 'gatehouse' })).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

test('the time panel shows the explain stage and says only what the numbers show', async () => {
  stubFetch();
  open(SEARCHED);
  const panel = (await screen.findByRole('heading', { name: 'Time' })).closest('section');
  expect(within(panel as HTMLElement).getByText('Explain').parentElement).toHaveTextContent(
    '1.1 ms',
  );
  expect(panel).toHaveTextContent(
    'Keyword runs at the same time as Embed and Vector, so the stages add up to more than the total.',
  );

  await userEvent.click(screen.getByRole('radio', { name: 'Keyword' }));
  await screen.findByRole('heading', { name: '8 results' });
  expect(screen.queryByText(/at the same time/)).not.toBeInTheDocument();
  expect(
    screen.getByText(
      'Total is the whole search on the server, including waiting and work between the stages.',
    ),
  ).toBeInTheDocument();
});

test.each([
  ['service_unavailable', 'Only keyword mode works', 'Search by keyword'],
  ['search_timeout', 'canceling statement due to statement timeout', 'Try again'],
])('%s has a way on', async (code, message, wayOn) => {
  stubFetch((url) => (url.pathname === '/api/search' ? failure(503, code, message) : undefined));
  open(SEARCHED);
  const alert = await screen.findByRole('alert');
  expect(within(alert).getAllByRole('button')[0]).toHaveTextContent(wayOn);
  if (code === 'search_timeout') {
    expect(alert).toHaveTextContent(/took too long/);
    expect(alert).not.toHaveTextContent(message);
  }
});
