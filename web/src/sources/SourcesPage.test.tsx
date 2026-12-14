import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';

import { Pages } from '../App';
import { failure, stubFetch } from '../test/fetch';

function open() {
  window.history.replaceState(null, '', '/sources');
  return render(<Pages />);
}

const row = (name: string) =>
  screen.findByRole('row', { name: (text) => text.startsWith(name) }, { timeout: 3000 });

test('shows progress, results and failures', async () => {
  stubFetch();
  open();
  expect(await screen.findByRole('progressbar', { name: 'Embed' })).toHaveAttribute(
    'aria-valuenow',
    '636',
  );
  expect(screen.getByText('Embedded 636 of 1,060 chunks')).toBeVisible();

  const courier = await row('courier');
  expect(courier).toHaveTextContent('1,284');
  expect(courier).toHaveTextContent('Python, Go, TypeScript, Prose');
  expect(courier).toHaveTextContent('9f3c1ab');
  expect(await row('ledgerline')).toHaveTextContent('Queued');
  expect(
    await within(await row('old-wiki')).findByText('Could not clone: repository not found.'),
  ).toBeVisible();
});

test('moves a source to the table when it is done', async () => {
  const { api } = stubFetch();
  open();
  await screen.findByRole('progressbar');
  api.finish('gatehouse');
  expect(await row('gatehouse')).toHaveTextContent('Ready');
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  expect(screen.getByText('gatehouse is ready to search.')).toBeInTheDocument();
});

test('opens the chunk counts of a source', async () => {
  stubFetch();
  open();
  const courier = await row('courier');
  await userEvent.click(within(courier).getByRole('button', { name: 'Show chunks by kind' }));
  expect(await screen.findByText('636')).toBeVisible();
  expect(within(courier).getByRole('button')).toHaveAttribute('aria-expanded', 'true');
});

test('checks the URL before it asks the server', async () => {
  const { fetchMock } = stubFetch();
  open();
  const user = userEvent.setup();
  const input = await screen.findByRole('textbox', { name: 'Repository URL' });
  await user.type(input, 'acme/courier{Enter}');
  expect(input).toBeInvalid();
  expect(input).toHaveAccessibleDescription('Enter a full URL, starting with https://');
  expect(fetchMock.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);

  await user.clear(input);
  await user.type(input, 'https://git.example.com/acme/new-one.git{Enter}');
  expect(await row('new-one')).toHaveTextContent('Queued');
  expect(input).toHaveValue('');
  expect(input).toBeValid();
});

test('shows the reason when the server refuses a repository', async () => {
  stubFetch((_url, method) =>
    method === 'POST' ? failure(422, 'validation_error', 'This host is not allowed') : undefined,
  );
  open();
  const input = await screen.findByRole('textbox', { name: 'Repository URL' });
  await userEvent.type(input, 'https://git.example.com/a.git{Enter}');
  expect(await screen.findByRole('alert')).toHaveTextContent('This host is not allowed');
  expect(input).toHaveValue('https://git.example.com/a.git');
});

test('uploads documents and refuses other files', async () => {
  const { fetchMock } = stubFetch();
  open();
  const user = userEvent.setup({ applyAccept: false });
  const input = await screen.findByLabelText('Document');
  await user.upload(input, new File(['x'], 'photo.png'));
  expect(await screen.findByRole('alert')).toHaveTextContent('photo.png is not a Markdown');

  await user.upload(input, new File(['# Notes'], 'notes.md'));
  expect(await row('notes.md')).toHaveTextContent('Uploaded document');
  const upload = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')?.[1]?.body;
  expect((upload as FormData).get('file')).toBeInstanceOf(File);
});

test('queues a failed repository again', async () => {
  stubFetch();
  open();
  await userEvent.click(
    await within(await row('old-wiki')).findByRole('button', { name: 'Try again' }),
  );
  expect(await within(await row('old-wiki')).findByText('Queued')).toBeVisible();
});

test('a list that does not load can be asked for again', async () => {
  let broken = true;
  stubFetch((url) =>
    broken && url.pathname === '/api/sources'
      ? failure(500, 'internal_error', 'Internal server error')
      : undefined,
  );
  open();
  expect(await screen.findByRole('alert')).toHaveTextContent('internal_error');
  broken = false;
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await row('courier')).toBeVisible();
});

test('a list that was asked for earlier never replaces a newer one', async () => {
  const { api, fetchMock } = stubFetch();
  open();
  await row('courier');
  const old = { items: api.sources };
  let answerOld!: (response: Response) => void;
  const reply = fetchMock.getMockImplementation();
  let held = false;
  let frozen = false;
  fetchMock.mockImplementation((input, init) => {
    if (frozen && input === '/api/sources') return new Promise(() => undefined);
    if (held || input !== '/api/sources' || init?.method === 'POST') {
      return reply?.(input, init) ?? Promise.reject(new Error('no mock'));
    }
    held = true;
    return new Promise((resolve) => {
      answerOld = resolve;
    });
  });

  // The poll sees a finished source and asks for the list. That answer is slow.
  api.finish('gatehouse');
  await waitFor(
    () => {
      expect(held).toBe(true);
    },
    { timeout: 3000 },
  );
  const input = screen.getByRole('textbox', { name: 'Repository URL' });
  await userEvent.type(input, 'https://git.example.com/acme/new-one.git{Enter}');
  expect(await row('new-one')).toBeVisible();

  // No later answer may repair the list before the check.
  frozen = true;
  await act(async () => {
    answerOld(Response.json(old));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
  expect(screen.getByRole('row', { name: /^new-one/ })).toBeVisible();
});

test('a source that is gone leaves the page', async () => {
  const { api } = stubFetch();
  open();
  await row('ledgerline');
  api.sources = api.sources.filter(({ name }) => name !== 'ledgerline');
  await waitFor(
    () => {
      expect(screen.queryByRole('row', { name: /^ledgerline/ })).not.toBeInTheDocument();
    },
    { timeout: 3000 },
  );
});

test('asks less and less often while the server fails', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let down = false;
    const { calls, api } = stubFetch((url) =>
      down && url.pathname.endsWith('/status') ? failure(500, 'internal_error', 'no') : undefined,
    );
    open();
    await row('courier');
    const path = `/api/sources/${api.sources[0]?.id ?? ''}/status`;
    down = true;
    const before = calls(path).length;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(calls(path).length - before).toBeLessThan(7);
    down = false;
    api.finish('gatehouse');
    await vi.advanceTimersByTimeAsync(31_000);
    expect(await row('gatehouse')).toHaveTextContent('Ready');
  } finally {
    vi.useRealTimers();
  }
});

test('one live region reports each event, the last one first', async () => {
  const { api } = stubFetch();
  open();
  await row('courier');
  const region = () =>
    screen.getAllByRole('status').find((element) => element.classList.contains('vh'));
  const input = screen.getByRole('textbox', { name: 'Repository URL' });
  await userEvent.type(input, 'https://git.example.com/acme/new-one.git{Enter}');
  await waitFor(() => {
    expect(region()).toHaveTextContent('https://git.example.com/acme/new-one.git was added.');
  });
  api.finish('gatehouse');
  await waitFor(
    () => {
      expect(region()).toHaveTextContent('gatehouse is ready to search.');
    },
    { timeout: 3000 },
  );
  api.fail('ledgerline');
  await waitFor(
    () => {
      expect(region()).toHaveTextContent('Indexing ledgerline failed.');
    },
    { timeout: 3000 },
  );
});

test.each([
  [429, 'queue_full', /^Too many sources are waiting/],
  [507, 'upload_store_full', /no room left for uploaded documents/],
])('%i says what to do', async (status, code, message) => {
  stubFetch((_url, method) => (method === 'POST' ? failure(status, code, 'x') : undefined));
  open();
  await userEvent.type(
    await screen.findByRole('textbox', { name: 'Repository URL' }),
    'https://git.example.com/a.git{Enter}',
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
});

test('a source that is ready in part says so and can be tried again', async () => {
  const { api } = stubFetch();
  api.finishPartly('gatehouse', '3 files could not be parsed: a.py, b.py, c.py');
  open();
  const gatehouse = await row('gatehouse');
  expect(await within(gatehouse).findByText(/3 files could not be parsed/)).toBeVisible();
  expect(gatehouse).toHaveTextContent('Ready');
  expect(gatehouse).not.toHaveTextContent('Failed');
  expect(gatehouse).toHaveTextContent('1,060');
  expect(within(gatehouse).getByRole('button', { name: 'Show chunks by kind' })).toBeVisible();

  // The other ready sources are complete and offer nothing to repeat.
  expect(
    within(await row('courier')).queryByRole('button', { name: 'Try again' }),
  ).not.toBeInTheDocument();

  await userEvent.click(within(gatehouse).getByRole('button', { name: 'Try again' }));
  expect(await within(await row('gatehouse')).findByText('Queued')).toBeVisible();
});

test('a document that is ready in part can be uploaded again', async () => {
  const { api } = stubFetch();
  api.finishPartly('http-field-guide.pdf', '2 pages have no text');
  open();
  const guide = await row('http-field-guide.pdf');
  expect(await within(guide).findByText(/2 pages have no text/)).toBeVisible();
  expect(within(guide).getByRole('link', { name: 'Upload it again' })).toBeVisible();
});

test('asks for the details of a settled source only when it is opened', async () => {
  const { api, calls } = stubFetch();
  open();
  const courier = await row('courier');
  api.finish('gatehouse');
  expect(await row('gatehouse')).toHaveTextContent('Ready');
  const path = (name: string) =>
    `/api/sources/${api.sources.find((source) => source.name === name)?.id ?? ''}/status`;
  expect(calls(path('courier'))).toHaveLength(0);
  expect(calls(path('old-wiki'))).toHaveLength(0);

  await userEvent.click(within(courier).getByRole('button', { name: 'Show chunks by kind' }));
  expect(calls(path('courier'))).toHaveLength(1);
});

test('says that a failed update left the earlier version searchable', async () => {
  const { api } = stubFetch();
  api.sources = api.sources.map((source) =>
    source.name === 'courier' ? { ...source, status: 'failed', error: 'Could not clone' } : source,
  );
  open();
  expect(await row('courier')).toHaveTextContent(
    'The update failed. Searches use the version indexed before. Could not clone',
  );
});
