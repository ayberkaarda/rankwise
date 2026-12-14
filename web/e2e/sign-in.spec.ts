import { expect, test } from '@playwright/test';

import { expectSound } from './checks';
import { accessToken, LIVE, mockApi, submitToken } from './mock';

const ASKED = '/?q=retry+with+exponential+backoff&mode=keyword';

test('sign in, land on the address that was asked for, and sign out', async ({ page }) => {
  const api = await mockApi(page);
  api.signedIn = false;
  await page.context().clearCookies();

  await page.goto(ASKED);
  const token = page.getByLabel('Access token');
  await expect(token).toBeFocused();
  await expect(page.getByRole('navigation')).toHaveCount(0);
  await submitToken(page);

  await expect(page.getByRole('heading', { name: /^\d+ results$/ })).toBeVisible();
  await expect(page).toHaveURL((url) => url.pathname + url.search === ASKED);
  // The session is a cookie that no script can read, and the token is nowhere on the page.
  const readable = await page.evaluate(() =>
    JSON.stringify([
      document.cookie,
      document.documentElement.outerHTML,
      Object.entries(localStorage),
      Object.entries(sessionStorage),
      location.href,
    ]),
  );
  expect(readable.includes(accessToken())).toBe(false);
  expect(readable.includes('rankwise_session')).toBe(false);

  await page.reload();
  await expect(page.getByRole('heading', { name: /^\d+ results$/ })).toBeVisible();

  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(page.getByText('You are signed out.')).toBeVisible();
  await page.goto('/sources');
  await expect(token).toBeVisible();
});

test('signing out in one tab empties the others', async ({ page, context }) => {
  await mockApi(page);
  await page.goto(ASKED);
  const other = await context.newPage();
  await mockApi(other);
  await other.goto(ASKED);
  const results = other.getByRole('heading', { name: /^\d+ results$/ });
  await expect(results).toBeVisible();
  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(other.getByText('You are signed out.')).toBeVisible();
  await expect(other.locator('.hit')).toHaveCount(0);
});

test('results are gone when their session ends, and are loaded again', async ({ page }) => {
  const api = await mockApi(page);
  await page.goto(ASKED);
  const results = page.getByRole('heading', { name: /^\d+ results$/ });
  await expect(results).toBeVisible();
  await page.getByRole('textbox', { name: 'Search query' }).fill('typed but not sent');

  api.signedIn = false;
  await page.context().clearCookies();
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  await expect(page.getByText(/^Your session ended/)).toBeVisible();
  await expect(page.locator('.hit, nav, .map')).toHaveCount(0);

  await submitToken(page);
  await expect(results).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Search query' })).toHaveValue(
    'typed but not sent',
  );
  await expect(page).toHaveURL((url) => url.pathname + url.search === ASKED);
});

test('a session that ends in the middle of work leads back to it', async ({ page }) => {
  const api = await mockApi(page);
  await page.goto('/experiments/new');
  await page.getByRole('textbox', { name: 'Name' }).fill('Half a day of work');

  api.signedIn = false;
  await page.context().clearCookies();
  await page.getByRole('button', { name: 'Run experiment' }).click();
  await expect(page.getByText(/^Your session ended/)).toBeVisible();
  await expect(page.getByRole('textbox', { name: 'Name' })).toHaveCount(0);

  await submitToken(page);
  await expect(page.getByRole('textbox', { name: 'Name' })).toHaveValue('Half a day of work');
  await expect(page).toHaveURL(/\/experiments\/new$/);
});

test('nothing of the app is drawn before the session is known', async ({ page }) => {
  test.skip(LIVE, 'needs a slow answer');
  await mockApi(page);
  let answer: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    answer = resolve;
  });
  await page.route('**/api/session', async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto('/sources');
  await expect(page.getByText('Checking your session')).toBeVisible();
  await expect(page.getByRole('navigation')).toHaveCount(0);
  await expect(page.getByLabel('Access token')).toHaveCount(0);
  answer();
  await expect(page.getByRole('heading', { name: 'Sources', level: 1 })).toBeVisible();
});

for (const theme of ['dark', 'light'] as const) {
  for (const width of [1440, 390, 320]) {
    test(`the sign-in page is accessible, ${theme}, ${width} px`, async ({ page }) => {
      // Wrong tokens are counted for the whole stack, so only the mock gets any.
      test.skip(LIVE, 'sends wrong tokens');
      const api = await mockApi(page);
      api.signedIn = false;
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await page.goto('/');
      const token = page.getByLabel('Access token');
      await expect(token).toBeVisible();
      await expectSound(page);

      for (let attempt = 0; attempt < 10; attempt += 1) {
        await token.fill('wrong');
        await page.keyboard.press('Enter');
        await expect(token).toHaveValue('');
      }
      await expect(page.getByRole('alert')).toContainText('not the right token');
      await expectSound(page);
      await token.fill('wrong');
      await page.keyboard.press('Enter');
      await expect(page.getByRole('alert')).toContainText('The right one still works');
      await expectSound(page);

      api.signedIn = true;
      await page.goto('/sources');
      await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible();
      await expect(page.getByRole('row', { name: /^courier/ })).toBeVisible();
      await expectSound(page);
    });
  }
}
