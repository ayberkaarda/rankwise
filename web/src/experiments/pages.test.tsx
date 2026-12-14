import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test } from 'vitest';

import { App } from '../App';
import { finishedExperiment, SOURCE } from '../test/experiments';
import { failure, stubFetch } from '../test/fetch';

function open(path: string) {
  window.history.replaceState(null, '', path);
  return render(<App />);
}

const address = () => window.location.pathname + window.location.search;

test('lists experiments with their state and best score', async () => {
  stubFetch();
  open('/experiments');
  const done = await screen.findByRole('row', { name: /^RRF against weighted fusion/ });
  expect(done).toHaveTextContent('Done');
  expect(done).toHaveTextContent('0.846 Hybrid 0.7');
  expect(screen.getByRole('row', { name: /^Fusion strategies/ })).toHaveTextContent('No result');
  await userEvent.click(within(done).getByRole('link'));
  expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent(
    'RRF against weighted fusion',
  );
});

test('an empty list says what an experiment is for', async () => {
  const { api } = stubFetch();
  api.experiments = [];
  open('/experiments');
  expect(
    await screen.findByRole('heading', { name: 'Find out which strategy wins' }),
  ).toBeVisible();
  expect(screen.getAllByRole('link', { name: 'New experiment' })).toHaveLength(1);
});

test('a list that does not load can be asked for again', async () => {
  let down = true;
  stubFetch((url) =>
    down && url.pathname === '/api/experiments' ? failure(500, 'internal_error', 'No') : undefined,
  );
  open('/experiments');
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('internal_error');
  down = false;
  await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('row', { name: /^First baseline/ })).toBeVisible();
});

test('shows every interval with its values and what they mean', async () => {
  stubFetch();
  open('/experiments/exp-hurts');
  const section = await screen.findByRole('region', { name: 'Is the difference real?' });
  const rows = within(section).getAllByRole('row').slice(1);
  expect(rows).toHaveLength(4);
  const variants = finishedExperiment('hurts').variants;
  for (const row of rows) {
    const label = within(row).getByRole('rowheader').querySelector('b')?.textContent;
    const comparison = variants.find((variant) => variant.label === label)?.comparison;
    const high = comparison?.ci_high ?? 0;
    expect(row).toHaveTextContent(high < 0 ? 'Worse' : 'No difference shown');
    expect(row).toHaveTextContent(`to ${high < 0 ? '−' : '+'}${Math.abs(high).toFixed(3)}`);
  }
  expect(screen.getByText(/has the highest nDCG@10/)).toHaveTextContent(/^Vector has/);
  expect(screen.queryByText('Better')).not.toBeInTheDocument();
  expect(section).toHaveTextContent(
    'Each interval stands alone and is not adjusted for comparing several variants',
  );
});

test('the query chart is one tab stop and arrow keys read each query', async () => {
  stubFetch();
  open('/experiments/exp-helps');
  const chart = await screen.findByRole('listbox');
  const options = within(chart).getAllByRole('option');
  expect(options).toHaveLength(48);
  fireEvent.focus(chart);
  fireEvent.keyDown(chart, { key: 'End' });
  expect(chart).toHaveAttribute('aria-activedescendant', options.at(-1)?.id);
  expect(options.at(-1)).toHaveAccessibleName(
    'memory grows while downloading: Hybrid 0.7 0.63, Vector 1.00, difference −0.37',
  );
  fireEvent.keyDown(chart, { key: 'ArrowLeft' });
  expect(options.at(-2)).toHaveAttribute('aria-selected', 'true');
  fireEvent.keyDown(chart, { key: 'Home' });
  expect(options[0]).toHaveAttribute('aria-selected', 'true');
});

test('the compared pair drives the chart, the tally and the order of queries', async () => {
  stubFetch();
  open('/experiments/exp-helps');
  const compare = await screen.findByRole('combobox', { name: 'Compare' });
  await userEvent.selectOptions(compare, 'Keyword');
  expect(screen.getByRole('listbox')).toHaveAccessibleName(/largest win of Keyword first/);
  expect(screen.getByText(/^Keyword higher/, { selector: 'li' })).toBeVisible();
  expect(screen.getByRole('option', { name: 'Where Keyword loses most' })).toBeInTheDocument();
  // A variant cannot be compared with itself.
  const other = screen.getByRole('combobox', { name: 'With' });
  expect(within(other).queryByRole('option', { name: 'Keyword' })).not.toBeInTheDocument();
});

test('a query opens in Search with the settings of its variant', async () => {
  stubFetch();
  open('/experiments/exp-helps');
  const row = await screen.findByRole('row', { name: /^memory grows while downloading/ });
  const href = (name: RegExp) => within(row).getByRole('link', { name }).getAttribute('href');
  expect(href(/as Hybrid 0\.7$/)).toBe(
    `/?q=memory+grows+while+downloading&fusion=weighted&alpha=0.7&source=${SOURCE}`,
  );
  expect(href(/as Keyword$/)).toContain(`&mode=keyword&source=${SOURCE}`);
  expect(screen.getByText(/opens its query in Search, in courier/)).toBeVisible();
  expect(href(/as Hybrid RRF$/)).not.toContain('fusion');
  expect(href(/^0\.30 9th first hit, search memory/)).toContain('mode=keyword');
});

test('filters and opens the table of queries', async () => {
  stubFetch();
  open('/experiments/exp-helps');
  const section = await screen.findByRole('region', { name: 'Queries' });
  const count = () => within(section).getAllByRole('row').length - 1;
  expect(count()).toBe(8);
  await userEvent.click(within(section).getByRole('button', { name: 'Show all 48 queries' }));
  expect(count()).toBe(48);
  await userEvent.selectOptions(
    within(section).getByRole('combobox', { name: 'Kind of query' }),
    'symptom',
  );
  expect(count()).toBe(12);
});

test('one variant or one kind of query leaves out what needs two', async () => {
  const { api } = stubFetch();
  const alone = finishedExperiment('helps', ['Keyword']);
  api.experiments = [{ ...alone, by_category: alone.by_category.slice(0, 1) }];
  open('/experiments/exp-helps');
  expect(await screen.findByText(/There is no other variant/)).toBeVisible();
  for (const name of ['Is the difference real?', /Which strategy/, /Wins and losses/]) {
    expect(screen.queryByRole('heading', { name })).not.toBeInTheDocument();
  }
  expect(screen.getByRole('heading', { name: 'Queries' })).toBeVisible();
});

test('follows a running experiment until its results are there', async () => {
  const { api } = stubFetch();
  open('/experiments/exp-running');
  expect(await screen.findByRole('progressbar')).toHaveAttribute('aria-valuenow', '300');
  expect(screen.getByText('300 of 720 searches')).toBeVisible();
  expect(screen.getByText(/once to score it and again to measure time/)).toBeVisible();
  api.experiments = [{ ...finishedExperiment('helps'), id: 'exp-running' }];
  expect(
    await screen.findByText(/has the highest nDCG@10/, undefined, { timeout: 4000 }),
  ).toBeVisible();
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
});

test('a failed experiment gives the reason and runs again with the same variants', async () => {
  const { fetchMock } = stubFetch();
  open('/experiments/exp-failed');
  expect(await screen.findByRole('alert')).toHaveTextContent('The source has no chunk');
  await userEvent.click(screen.getByRole('button', { name: 'Run again' }));
  expect(await screen.findByRole('heading', { name: 'Waiting for its turn' })).toBeVisible();
  expect(address()).toMatch(/^\/experiments\/exp-new-/);
  const sent = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')?.[1]?.body;
  expect(JSON.parse(sent as string)).toMatchObject({
    name: 'Candidate depth',
    eval_set_id: 'set-1',
    variants: [{ label: 'Keyword', mode: 'keyword' }, { mode: 'vector' }, { fusion: 'rrf' }],
  });
});

test('an unknown experiment is not retried', async () => {
  const { calls } = stubFetch();
  open('/experiments/nope');
  expect(await screen.findByRole('heading', { name: 'There is no such experiment' })).toBeVisible();
  expect(calls('/api/experiments/nope')).toHaveLength(1);
});

test('a finished experiment without its measurements is an error, not a page of zeros', async () => {
  const { api } = stubFetch();
  api.experiments = api.experiments.map((experiment) => ({
    ...experiment,
    variants: experiment.variants.map((variant) => ({ ...variant, metrics: null })),
  }));
  open('/experiments/exp-helps');
  expect(await screen.findByRole('alert')).toHaveTextContent('invalid_response');
});

test('builds a new experiment and opens it', async () => {
  const { fetchMock } = stubFetch();
  const user = userEvent.setup();
  open('/experiments/new');
  const name = await screen.findByRole('textbox', { name: 'Name' });
  expect(screen.getByText(/3 variants and 48 queries make 144 rankings/)).toBeVisible();

  // Nothing is sent before the form is complete, and focus goes to the first problem.
  await user.click(screen.getByRole('button', { name: 'Run experiment' }));
  expect(name).toHaveFocus();
  expect(name).toHaveAccessibleDescription('Give the experiment a name.');
  await user.type(name, 'Alpha 0.7');

  await user.click(screen.getByRole('button', { name: 'Add variant' }));
  await waitFor(() => {
    expect(document.activeElement).toHaveValue('Hybrid RRF copy');
  });
  await user.keyboard('Hybrid 0.7');
  await user.selectOptions(
    screen.getByRole('combobox', { name: 'Combine with, Hybrid 0.7' }),
    'weighted',
  );
  const alpha = screen.getByRole('textbox', { name: 'Alpha of Hybrid 0.7' });
  await user.clear(alpha);
  await user.type(alpha, '7');
  await user.tab();
  expect(alpha).toHaveAccessibleDescription('Enter a number from 0 to 1.');
  await user.clear(alpha);
  await user.type(alpha, '0.7');
  await user.click(screen.getByRole('button', { name: 'Remove Vector' }));

  await user.click(screen.getByRole('button', { name: 'Run experiment' }));
  expect(await screen.findByRole('heading', { name: 'Alpha 0.7' })).toBeVisible();
  const sent = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')?.[1]?.body;
  const body = JSON.parse(sent as string) as { variants: unknown[] };
  expect(body.variants).toHaveLength(3);
  expect(body.variants[2]).toEqual({
    label: 'Hybrid 0.7',
    mode: 'hybrid',
    fusion: 'weighted',
    alpha: 0.7,
    rrf_k: null,
    candidates: 50,
    ef_search: 100,
  });
});

test('shows why the server refused an experiment and keeps the form', async () => {
  stubFetch((_url, method) =>
    method === 'POST' ? failure(422, 'validation_error', 'Too many variants') : undefined,
  );
  open('/experiments/new');
  await userEvent.type(await screen.findByRole('textbox', { name: 'Name' }), 'Run{Enter}');
  expect(await screen.findByText('Too many variants')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('Run');
});

test('without a query set it says how to load one', async () => {
  stubFetch((url) =>
    url.pathname === '/api/eval-sets' ? { status: 200, body: { items: [] } } : undefined,
  );
  open('/experiments/new');
  expect(await screen.findByText(/rankwise load-golden/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Run experiment' })).not.toBeInTheDocument();
});
