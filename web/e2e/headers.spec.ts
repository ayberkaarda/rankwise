import { expect, type Page, test } from '@playwright/test';

import { LIVE } from './mock';

// The headers come from nginx, which only a running stack has.
test.skip(!LIVE, 'needs RANKWISE_WEB_URL');

const policyOf = async (page: Page, path: string) => {
  const response = await page.request.get(path);
  expect(response.headers()['x-content-type-options'], path).toBe('nosniff');
  return response.headers()['content-security-policy'] ?? '';
};

test('every response is protected from sniffing and framing', async ({ page }) => {
  for (const path of ['/', '/sources', '/api/health', '/api/does-not-exist', '/api/docs']) {
    expect(await policyOf(page, path), path).toContain("frame-ancestors 'none'");
  }
  expect(await policyOf(page, '/')).not.toContain('unsafe');
  expect(await policyOf(page, '/api/health')).toBe("default-src 'none'; frame-ancestors 'none'");
});

test('the API reference runs under a policy that allows this origin only', async ({ page }) => {
  expect(await policyOf(page, '/api/docs')).toContain("script-src 'self';");
  expect(await policyOf(page, '/api/docs')).not.toMatch(/unsafe|http/);

  const problems: string[] = [];
  const origin = new URL(process.env.RANKWISE_WEB_URL ?? '').origin;
  page.on('request', (request) => {
    const url = request.url();
    if (!url.startsWith(`${origin}/`) && !url.startsWith('data:')) problems.push(url);
  });
  page.on('console', (message) => {
    if (message.type() === 'error') problems.push(message.text());
  });
  page.on('pageerror', (error) => problems.push(String(error)));

  await page.goto('/api/docs');

  // Swagger UI has read the schema and drawn it, and an operation opens.
  const search = page.locator('.opblock', { hasText: '/api/search' }).first();
  await expect(search).toBeVisible();
  await search.locator('.opblock-summary').click();
  await expect(search.getByRole('button', { name: 'Try it out' })).toBeVisible();
  // The style sheet applies.
  await expect(page.locator('.info .title')).toHaveCSS('font-family', /sans-serif/);
  expect(problems).toEqual([]);
});
