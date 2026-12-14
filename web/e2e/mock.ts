import { type Page, test } from '@playwright/test';

import { MockApi, TOKEN } from '../src/test/mockApi';

/** With a base URL the tests run against a real stack, and nothing is mocked. */
export const LIVE = process.env.RANKWISE_WEB_URL !== undefined;

/**
 * Get a page ready for a test about the pages behind the sign-in: with a mocked API that has a session, or
 * with a real session on a running stack.
 */
export async function mockApi(page: Page): Promise<MockApi> {
  const api = new MockApi();
  if (LIVE) {
    await openSession(page);
    return api;
  }
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const reply = api.handle(request.method(), new URL(request.url()), request.postData());
    const { status, headers } = reply;
    await route.fulfill(
      status === 204 ? { status } : { status, json: reply.body, ...(headers && { headers }) },
    );
  });
  return api;
}

/** The token of the tested stack. The mock has one of its own. */
export function accessToken(): string {
  if (!LIVE) return TOKEN;
  const token = process.env.RANKWISE_ACCESS_TOKEN;
  if (!token) throw new Error('Set RANKWISE_ACCESS_TOKEN to the token of the running stack.');
  // The configuration records nothing, but an option of the command line wins over it.
  const { trace, video } = test.info().project.use;
  for (const recording of [trace, video]) {
    const mode = typeof recording === 'object' ? recording.mode : recording;
    if (mode !== undefined && mode !== 'off') {
      throw new Error('A trace or video would hold the real token. Run without --trace and video.');
    }
  }
  return token;
}

/** Send the sign-in form with the right token. */
export async function submitToken(page: Page): Promise<void> {
  const field = page.getByLabel('Access token');
  if (!LIVE) {
    await field.fill(accessToken());
    await field.press('Enter');
    return;
  }
  // Playwright writes typed text into its steps and errors, and the fields of a page into its report of a
  // failure. So the real token is passed as an argument, and the field is empty again at once.
  await field.evaluate((input: HTMLInputElement, token) => {
    input.value = token;
    input.form?.requestSubmit();
    input.value = '';
  }, accessToken());
}

async function openSession(page: Page): Promise<void> {
  const data = { token: accessToken() };
  const response = await page.request.post('/api/session', { data }).catch(() => {
    // Without the original error, which can list the headers of the answer and so the session.
    throw new Error('The stack did not answer to the sign-in.');
  });
  if (response.status() !== 204) {
    throw new Error(`The stack refused RANKWISE_ACCESS_TOKEN with HTTP ${response.status()}.`);
  }
}
