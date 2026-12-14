import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';

import { App } from '../App';
import { failure, stubFetch } from '../test/fetch';

function open() {
  window.history.replaceState(null, '', '/sources');
  return render(<App />);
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
  expect(screen.getByText('A source is ready to search.')).toBeInTheDocument();
});

test('opens the chunk counts of a source on demand', async () => {
  const { api, calls } = stubFetch();
  open();
  const courier = await row('courier');
  const id = api.sources.find(({ name }) => name === 'courier')?.id ?? '';
  expect(calls(`/api/sources/${id}/status`)).toHaveLength(0);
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
