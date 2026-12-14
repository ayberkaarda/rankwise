import { expect, test } from '@playwright/test';

import type { ExperimentBody } from '../src/api/schemas';
import { IDS } from '../src/test/experiments';
import { expectSound } from './checks';
import { LIVE, mockApi } from './mock';

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

test.beforeEach(async ({ page }) => {
  await mockApi(page);
});

test('open a finished experiment, read it and follow a query into Search', async ({ page }) => {
  await page.goto('/');
  await page.getByRole('navigation').getByRole('link', { name: 'Experiments' }).click();
  await page.getByRole('row').filter({ hasText: 'Done' }).first().getByRole('link').click();

  await expect(page.getByText(/(has|share) the highest nDCG@10, 0\.\d{3}/)).toBeVisible();
  const intervals = page.getByRole('region', { name: 'Is the difference real?' });
  await expect(intervals.getByRole('row').nth(1)).toContainText(
    /[+−]?0\.\d+ to [+−]?0\.\d+(Better|Worse|No difference shown)$/,
  );

  // The chart is one tab stop. The arrow keys move through the queries and the tip follows.
  const chart = page.getByRole('listbox');
  await chart.focus();
  await page.keyboard.press('End');
  const last = chart.getByRole('option').last();
  await expect(last).toHaveAttribute('aria-selected', 'true');
  const query = ((await last.getAttribute('aria-label')) ?? '').split(': ')[0] ?? '';
  await expect(page.locator('.tip')).toContainText(query);
});

test('a score opens the very search that was measured, and Back returns to it', async ({
  page,
}) => {
  // The mock has a query with a percent escape and an alpha that rounding would lose. A running stack
  // has the seeded experiment, whose own numbers are compared.
  const answer = page.waitForResponse(/\/api\/experiments\/[^/]+$/);
  if (LIVE) {
    await page.goto('/experiments');
    await page.getByRole('row').filter({ hasText: 'Done' }).first().getByRole('link').click();
  } else {
    await page.goto(`/experiments/${IDS.exact}`);
  }
  const experiment = (await (await answer).json()) as ExperimentBody;
  const variant = experiment.variants.find(({ config }) => config.fusion === 'weighted');
  const query = experiment.per_query?.find(({ query: text }) => LIVE || text.includes('%2F'));
  if (!variant || !query) throw new Error('the experiment has no weighted variant or no queries');

  await page.getByRole('combobox', { name: 'Show first' }).selectOption('wins');
  await page.getByRole('button', { name: /^Show all/ }).click();
  const score = page.getByRole('link', {
    name: new RegExp(`search ${escape(`${query.query} as ${variant.label}`)}$`),
  });
  await score.scrollIntoViewIfNeeded();
  const top = await page.evaluate(() => window.scrollY);
  expect(top).toBeGreaterThan(300);

  const searched = page.waitForRequest(/\/api\/search\?/);
  await score.click();
  const sent = new URL((await searched).url()).searchParams;
  expect(Object.fromEntries(sent)).toEqual({
    q: query.query,
    k: '10',
    mode: 'hybrid',
    fusion: 'weighted',
    alpha: String(variant.config.alpha),
    source: experiment.eval_set.source_id,
  });
  const results = page.getByRole('region', { name: 'Results' });
  await expect(results.getByRole('img', { name: /^Fused score/ }).first()).toBeVisible();

  await page.goBack();
  await expect(score).toBeFocused();
  await expect(page.getByRole('combobox', { name: 'Show first' })).toHaveValue('wins');
  await expect(page.getByRole('button', { name: 'Show the first 8' })).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeCloseTo(top, -1);
});

test('start an experiment and wait for it', async ({ page }) => {
  // A running stack keeps its data. Only the mock takes a new experiment.
  test.skip(LIVE, 'changes data');
  await page.goto('/experiments/new');
  await page.getByRole('textbox', { name: 'Name' }).fill('Alpha 0.7');
  await page.getByRole('button', { name: 'Add variant' }).click();
  await expect(page.getByRole('textbox', { name: 'Label' }).last()).toBeFocused();
  await page.keyboard.type('Hybrid 0.7');
  await page.getByRole('combobox', { name: 'Combine with, Hybrid 0.7' }).selectOption('weighted');
  await page.getByRole('textbox', { name: 'Alpha of Hybrid 0.7' }).fill('0.7');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Waiting for its turn' })).toBeVisible();
  await expect(page.getByText('0 of 960 searches')).toBeVisible();
});

for (const theme of ['dark', 'light'] as const) {
  for (const width of [1440, 390]) {
    test(`experiments are accessible, ${theme}, ${width} px`, async ({ page }) => {
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await page.goto('/experiments');
      await expect(page.getByRole('link', { name: 'New experiment' })).toBeVisible();
      await expectSound(page);

      await page.getByRole('row').filter({ hasText: 'Done' }).first().getByRole('link').click();
      await expect(page.getByRole('listbox')).toBeVisible();
      await page.getByRole('listbox').focus();
      await expectSound(page);

      await page.goto('/experiments/new');
      await page.getByRole('button', { name: 'Run experiment' }).click();
      await expect(page.getByText('Give the experiment a name.')).toBeVisible();
      await expectSound(page);

      if (LIVE) return;
      for (const id of [IDS.running, IDS.failed, 'nope']) {
        await page.goto(`/experiments/${id}`);
        await expect(page.getByRole('navigation')).toBeVisible();
        await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
        await expectSound(page);
      }
    });
  }
}
