import { AxeBuilder } from '@axe-core/playwright';
import { expect, type Page, test } from '@playwright/test';

import { LIVE, mockApi } from './mock';

const QUERY = 'retry with exponential backoff';

const results = (page: Page) => page.getByRole('region', { name: 'Results' });
const titles = (page: Page) => results(page).getByRole('heading', { level: 3 }).allTextContents();

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).analyze();
  const summary = violations.map(
    ({ id, impact, nodes }) => `${impact ?? '?'} ${id}: ${nodes[0]?.html ?? ''}`,
  );
  expect(summary).toEqual([]);
}

let foreign: string[];

test.beforeEach(async ({ page, baseURL }) => {
  await mockApi(page);
  foreign = [];
  page.on('request', (request) => {
    if (!request.url().startsWith(baseURL ?? '')) foreign.push(request.url());
  });
});

test.afterEach(() => {
  // The demo must work offline, so nothing may be asked from another host.
  expect(foreign).toEqual([]);
});

test('search, read the explanation, rank again and follow a result from the map', async ({
  page,
}) => {
  await page.goto('/');
  await expect(page.getByRole('textbox', { name: 'Search query' })).toBeFocused();
  await page.keyboard.type(QUERY);
  await page.keyboard.press('Enter');

  await expect(page.getByRole('heading', { name: '10 results' })).toBeVisible();
  await expect(page).toHaveURL(/\?q=retry\+with\+exponential\+backoff$/);
  const first = results(page).getByRole('listitem').first();
  await expect(first).toContainText(/Both sides|added more|whole score|only\./);
  await expect(first.getByRole('img', { name: /^Fused score 0\.0\d+: keyword/ })).toBeVisible();
  await expect(first.getByText(/^(0|1\/\(60 \+ \d+\)) \+ .* [=≈] 0\.\d{4}$/)).toBeVisible();
  await expect(results(page).locator('mark').first()).toBeVisible();
  const byRrf = await titles(page);

  // Weighted fusion, then more keyword from the keyboard. The whole choice is in the address.
  await page.getByRole('radio', { name: 'RRF' }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(page).toHaveURL(/fusion=weighted$/);
  await expect(results(page)).toContainText('Bars are drawn against 1.000');
  const slider = page.getByRole('slider', { name: 'Balance' });
  await slider.focus();
  for (let step = 0; step < 6; step += 1) await page.keyboard.press('ArrowRight');
  await expect(slider).toHaveAttribute('aria-valuetext', 'Vector 20%, keyword 80%');
  await expect(page).toHaveURL(/fusion=weighted&alpha=0.2$/);
  await expect(page.getByRole('status')).toContainText('vector 20%');
  expect(await titles(page)).not.toEqual(byRrf);
  await expect(
    results(page)
      .getByText(/^was \d+$/)
      .first(),
  ).toBeVisible();

  // The address alone brings the same ranking back.
  const byWeight = await titles(page);
  await page.reload();
  await expect(page.getByRole('heading', { name: '10 results' })).toBeVisible();
  expect(await titles(page)).toEqual(byWeight);

  const link = page.getByRole('link', { name: /^Result 7,/ });
  await link.focus();
  await page.keyboard.press('Enter');
  await expect(page.locator('#r7')).toBeInViewport();

  await page.getByRole('radio', { name: 'Keyword' }).focus();
  await page.keyboard.press('Space');
  await expect(page.getByRole('img', { name: /^Keyword score/ }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Rank map' })).toBeHidden();
});

test('the first tab stop skips to the results', async ({ page }) => {
  await page.goto(`/?q=${encodeURIComponent(QUERY)}`);
  await expect(page.getByRole('heading', { name: '10 results' })).toBeVisible();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('link', { name: 'Skip to results' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.locator('#results')).toBeFocused();
});

test('a re-rank slides results from their old place', async ({ page }) => {
  await page.goto(`/?q=${encodeURIComponent(QUERY)}`);
  await expect(page.getByRole('heading', { name: '10 results' })).toBeVisible();
  const running = page.evaluate(
    () =>
      new Promise<string[]>((resolve) => {
        const list = document.querySelector('.hits ol');
        if (!list) throw new Error('no result list');
        new MutationObserver((_changes, observer) => {
          const moves = [...list.children].flatMap((item) => item.getAnimations());
          if (moves.length === 0) return;
          observer.disconnect();
          resolve(
            moves.map((move) =>
              Object.keys((move.effect as KeyframeEffect).getKeyframes()[0] ?? {})
                .filter((key) => key === 'transform' || key === 'opacity' || key === 'top')
                .join(),
            ),
          );
        }).observe(list, { subtree: true, childList: true, attributes: true, characterData: true });
      }),
  );
  await page.getByText('Weighted', { exact: true }).click();
  expect(await running).toContain('transform');
});

test('sources: progress, chunk counts and a new repository', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('navigation').getByRole('link', { name: 'Sources' }).click();
  await expect(page.getByRole('heading', { name: 'Sources', level: 1 })).toBeVisible();
  await page.getByRole('button', { name: 'Show chunks by kind' }).first().click();
  await expect(page.locator('.table .kinds')).toContainText('Function');

  // A running stack keeps its data. Only the mock takes a new source.
  if (LIVE) return;
  await expect(page.getByRole('progressbar', { name: 'Embed' })).toBeVisible();
  await page.getByLabel('Repository URL').fill('https://git.example.com/acme/new-one.git');
  await page.getByRole('button', { name: 'Index repository' }).click();
  await expect(page.getByRole('row', { name: /^new-one/ })).toContainText('Queued');
});

for (const theme of ['dark', 'light'] as const) {
  for (const width of [1440, 390]) {
    test(`accessible and no sideways scroll, ${theme}, ${width} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      for (const path of [
        '/',
        `/?q=${encodeURIComponent(QUERY)}&fusion=weighted`,
        `/?q=${encodeURIComponent(QUERY)}&mode=vector`,
        '/sources',
      ]) {
        await page.goto(path);
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
        await page.waitForLoadState('networkidle');
        const folded = page.locator('.rail .fold');
        for (const button of await folded.all()) if (await button.isVisible()) await button.click();
        await expectAccessible(page);
        const overflow = await page.evaluate(
          () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
        );
        expect(overflow, path).toBe(0);
      }
    });
  }
}

test('the theme choice survives a reload', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.goto('/');
  await page.getByRole('button', { name: 'Light theme' }).click();
  await page.reload();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
  await expect(page.getByRole('button', { name: 'Dark theme' })).toBeVisible();
});
