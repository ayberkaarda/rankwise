import { vi } from 'vitest';

import { MockApi, type MockReply } from './mockApi';

type Override = (
  url: URL,
  method: string,
) => MockReply | undefined | Promise<MockReply | undefined>;

/**
 * Put a mock API behind `fetch`. `override` can answer single calls in another way, also later. Such an
 * answer arrives even when nobody waits for it any more, as one does that is already on its way.
 */
export function stubFetch(override?: Override) {
  const api = new MockApi();
  // The code under test only ever passes a path.
  const parse = (input: RequestInfo | URL) => new URL(input as string, 'http://localhost');
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    init?.signal?.throwIfAborted();
    const method = init?.method ?? 'GET';
    const body = typeof init?.body === 'string' ? init.body : null;
    const reply =
      (await override?.(parse(input), method)) ?? api.handle(method, parse(input), body);
    const { status, headers } = reply;
    return status === 204
      ? new Response(null, { status })
      : Response.json(reply.body, { status, ...(headers && { headers }) });
  });
  vi.stubGlobal('fetch', fetchMock);
  const calls = (path: string) =>
    fetchMock.mock.calls.map(([input]) => parse(input)).filter((url) => url.pathname === path);
  return { api, calls, fetchMock };
}

export function failure(status: number, code: string, message: string): MockReply {
  return { status, body: { error: { code, message } } };
}
