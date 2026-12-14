import { expect, test, vi } from 'vitest';

import { listSources } from './client';

const signal = new AbortController().signal;

function answer(response: Response) {
  vi.stubGlobal('fetch', () => Promise.resolve(response));
}

test('passes on the error of the API', async () => {
  answer(
    Response.json({ error: { code: 'not_found', message: 'No such source' } }, { status: 404 }),
  );
  await expect(listSources(signal)).rejects.toMatchObject({
    code: 'not_found',
    message: 'No such source',
    status: 404,
  });
});

test('explains a proxy page that is not JSON', async () => {
  answer(new Response('<html>Bad Gateway</html>', { status: 502 }));
  await expect(listSources(signal)).rejects.toMatchObject({ code: 'http_502' });
});

test('names the field when a body has another shape', async () => {
  answer(Response.json({ items: [{ id: 1 }] }));
  await expect(listSources(signal)).rejects.toThrow(/items\.0\.id/);
});

test('a page in place of JSON is not taken for data', async () => {
  answer(new Response('<!doctype html>', { status: 200 }));
  await expect(listSources(signal)).rejects.toMatchObject({ code: 'invalid_response' });
});
