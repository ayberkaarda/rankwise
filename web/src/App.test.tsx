import { render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

import { App } from './App';

function stubFetch(respond: () => Promise<Response>) {
  const fetchMock = vi.fn<typeof fetch>(respond);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

test('shows every part of a healthy API', async () => {
  const fetchMock = stubFetch(() =>
    Promise.resolve(
      Response.json({ status: 'ok', database: 'ok', embedder: 'ok', version: '1.2.3' }),
    ),
  );

  render(<App />);

  expect(screen.getByRole('status')).toHaveTextContent('Checking the API');
  expect(await screen.findByText('1.2.3')).toBeVisible();
  expect(screen.getAllByText('ok')).toHaveLength(3);
  expect(fetchMock).toHaveBeenCalledWith('/api/health', expect.anything());
});

test('shows which part failed when the API answers 503', async () => {
  stubFetch(() =>
    Promise.resolve(
      Response.json(
        { status: 'error', database: 'error', embedder: 'ok', version: '1.2.3' },
        { status: 503 },
      ),
    ),
  );

  render(<App />);

  expect((await screen.findByText('Database')).nextElementSibling).toHaveTextContent('error');
  expect(screen.getByText('Embedding model').nextElementSibling).toHaveTextContent('ok');
});

test('reports a proxy error that is not a health body', async () => {
  stubFetch(() => Promise.resolve(new Response('<html>Bad Gateway</html>', { status: 502 })));

  render(<App />);

  expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 502');
});

test('reports a network failure', async () => {
  stubFetch(() => Promise.reject(new TypeError('Failed to fetch')));

  render(<App />);

  expect(await screen.findByRole('alert')).toHaveTextContent('Failed to fetch');
});
