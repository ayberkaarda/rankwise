import type { Page } from '@playwright/test';

import { MockApi } from '../src/test/mockApi';

/** With a base URL the tests run against a real stack, and nothing is mocked. */
export const LIVE = process.env.RANKWISE_WEB_URL !== undefined;

export async function mockApi(page: Page): Promise<MockApi> {
  const api = new MockApi();
  if (LIVE) return api;
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const reply = api.handle(request.method(), new URL(request.url()), request.postData());
    await route.fulfill({ status: reply.status, json: reply.body });
  });
  return api;
}
