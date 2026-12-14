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

test('the API docs run under their own policy', async ({ page }) => {
  // The page takes its script from a public CDN. A stand-in keeps the test offline, and the browser
  // still applies the policy to the address.
  await page.route(/^https:/, (route) =>
    route.fulfill({
      contentType: route.request().resourceType() === 'script' ? 'text/javascript' : 'text/css',
      body:
        route.request().resourceType() === 'script'
          ? `window.SwaggerUIBundle = () => { document.title = 'docs ran'; return {}; };
             SwaggerUIBundle.presets = {}; SwaggerUIBundle.SwaggerUIStandalonePreset = {};`
          : '',
    }),
  );
  const blocked: string[] = [];
  page.on('console', (message) => {
    if (message.text().includes('Content Security Policy')) blocked.push(message.text());
  });
  await page.goto('/api/docs');
  await expect(page).toHaveTitle('docs ran');
  expect(blocked).toEqual([]);
});
