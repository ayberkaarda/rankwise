import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';

import { Pages } from '../App';
import { finishedExperiment, IDS, relabel, SOURCE } from '../test/experiments';
import { failure, stubFetch } from '../test/fetch';

function open(path: string) {
  window.history.replaceState(null, '', path);
  return render(<Pages />);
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
  open(`/experiments/${IDS.hurts}`);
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
  open(`/experiments/${IDS.helps}`);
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
  open(`/experiments/${IDS.helps}`);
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
  open(`/experiments/${IDS.helps}`);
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
  open(`/experiments/${IDS.helps}`);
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
  const [category] = alone.by_category ?? [];
  if (!category) throw new Error('the sample has no categories');
  api.experiments = [
    {
      ...alone,
      per_query: alone.per_query?.map((query) => ({ ...query, category: category.category })),
      by_category: [{ ...category, query_count: 48 }],
    },
  ];
  open(`/experiments/${IDS.helps}`);
  expect(await screen.findByText(/There is no other variant/)).toBeVisible();
  for (const name of ['Is the difference real?', /Which strategy/, /Wins and losses/]) {
    expect(screen.queryByRole('heading', { name })).not.toBeInTheDocument();
  }
  expect(screen.getByRole('heading', { name: 'Queries' })).toBeVisible();
});

test('follows a running experiment until its results are there', async () => {
  const { api } = stubFetch();
  open(`/experiments/${IDS.running}`);
  expect(await screen.findByRole('progressbar')).toHaveAttribute('aria-valuenow', '300');
  expect(screen.getByText('300 of 720 searches')).toBeVisible();
  expect(screen.getByText(/once to score it and again to measure time/)).toBeVisible();
  api.experiments = [{ ...finishedExperiment('helps'), id: IDS.running }];
  expect(
    await screen.findByText(/has the highest nDCG@10/, undefined, { timeout: 4000 }),
  ).toBeVisible();
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
});

test('a failed experiment gives the reason and runs again with the same variants', async () => {
  const { fetchMock } = stubFetch();
  open(`/experiments/${IDS.failed}`);
  expect(await screen.findByRole('alert')).toHaveTextContent('The source has no chunk');
  await userEvent.click(screen.getByRole('button', { name: 'Run again' }));
  expect(await screen.findByRole('heading', { name: 'Waiting for its turn' })).toBeVisible();
  expect(address()).toMatch(/^\/experiments\/7d1f4a60-0000-4000-9000-/);
  const sent = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')?.[1]?.body;
  expect(JSON.parse(sent as string)).toMatchObject({
    name: 'Candidate depth',
    eval_set_id: 'set-1',
    variants: [{ label: 'Keyword', mode: 'keyword' }, { mode: 'vector' }, { fusion: 'rrf' }],
  });
});

test('an unknown experiment is not retried', async () => {
  const { calls } = stubFetch();
  open(`/experiments/${IDS.unknown}`);
  expect(await screen.findByRole('heading', { name: 'There is no such experiment' })).toBeVisible();
  expect(calls(`/api/experiments/${IDS.unknown}`)).toHaveLength(1);
});

test('a finished experiment without its measurements is an error, not a page of zeros', async () => {
  const { api } = stubFetch();
  api.experiments = api.experiments.map((experiment) => ({
    ...experiment,
    variants: experiment.variants.map((variant) => ({ ...variant, metrics: null })),
  }));
  open(`/experiments/${IDS.helps}`);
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

test('a label that names an object property keeps its scores', async () => {
  const { api } = stubFetch();
  api.experiments = [
    relabel(finishedExperiment('helps', ['Keyword', 'Vector', 'Hybrid 0.7']), {
      'Hybrid 0.7': 'constructor',
      Keyword: '__proto__',
    }),
  ];
  open(`/experiments/${IDS.helps}`);
  const row = await screen.findByRole('row', { name: /^memory grows while downloading/ });
  expect(within(row).getByRole('link', { name: /as constructor$/ })).toHaveTextContent('0.63');
  expect(within(row).getByRole('link', { name: /as __proto__$/ })).toHaveTextContent('0.30');
});

test.each([
  ['an interval without width', 0.3],
  ['no interval', null],
])('one query with %s shows its difference without a verdict', async (_name, bound) => {
  const { api } = stubFetch();
  const full = finishedExperiment('helps', ['Vector', 'Hybrid 0.7']);
  const [query] = full.per_query ?? [];
  const [category] = full.by_category ?? [];
  if (!query || !category) throw new Error('the sample is empty');
  api.experiments = [
    {
      ...full,
      eval_set: { ...full.eval_set, query_count: 1 },
      per_query: [query],
      by_category: [{ ...category, category: query.category, query_count: 1 }],
      variants: full.variants.map((variant) => ({
        ...variant,
        comparison: variant.comparison && {
          ...variant.comparison,
          delta: 0.3,
          ci_low: bound,
          ci_high: bound,
        },
      })),
    },
  ];
  open(`/experiments/${IDS.helps}`);
  const section = await screen.findByRole('region', { name: 'Is the difference real?' });
  expect(section).toHaveTextContent('+0.300');
  expect(section).toHaveTextContent('Not tested');
  expect(section).not.toHaveTextContent(/Better|Worse|95% interval, the range/);
  expect(screen.getByText(/has the highest nDCG@10/)).not.toHaveTextContent(/better|interval from/);
});

test('a query and an alpha reach the search request exactly as they were measured', async () => {
  const { calls } = stubFetch();
  open(`/experiments/${IDS.exact}`);
  await userEvent.click(await screen.findByRole('button', { name: 'Show all 48 queries' }));
  const link = await screen.findByRole('link', {
    name: /search HTTP status for %2F as Hybrid 0\.7$/,
  });
  await userEvent.click(link);
  await waitFor(() => {
    expect(calls('/api/search')).toHaveLength(1);
  });
  const sent = calls('/api/search')[0]?.searchParams;
  expect(sent?.get('q')).toBe('HTTP status for %2F');
  expect(sent?.get('alpha')).toBe('0.003');
  expect(screen.getByRole('textbox', { name: 'Search query' })).toHaveValue('HTTP status for %2F');
  // The label keeps what rounding to a whole percent would hide.
  expect(await screen.findByText(/^Vector 0\.3%/)).toBeVisible();
});

test.each([
  ['a new experiment', '/experiments/new'],
  ['another run', `/experiments/${IDS.failed}`],
])('%s does not pull the reader back from another page', async (_name, path) => {
  const { fetchMock } = stubFetch();
  const answer = fetchMock.getMockImplementation();
  let finish: (() => void) | undefined;
  fetchMock.mockImplementation(async (input, init) => {
    if (init?.method === 'POST') await new Promise<void>((resolve) => (finish = resolve));
    return answer?.(input, init) ?? Response.error();
  });
  open(path);
  if (path.endsWith('new')) {
    await userEvent.type(await screen.findByRole('textbox', { name: 'Name' }), 'Run{Enter}');
  } else {
    await userEvent.click(await screen.findByRole('button', { name: 'Run again' }));
  }
  await waitFor(() => {
    expect(finish).toBeDefined();
  });
  await userEvent.click(screen.getByRole('link', { name: 'Sources' }));
  await act(async () => {
    finish?.();
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
  expect(address()).toBe('/sources');
});

test.each([
  [404, 'not_found', false],
  [500, 'internal_error', true],
])(
  'a refresh that fails with %i is shown beside the last progress',
  async (status, code, again) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let broken = false;
      const path = `/api/experiments/${IDS.running}`;
      const { calls } = stubFetch((url) =>
        broken && url.pathname === path ? failure(status, code, 'It went wrong') : undefined,
      );
      open(`/experiments/${IDS.running}`);
      await screen.findByRole('progressbar');
      broken = true;
      await vi.advanceTimersByTimeAsync(2500);
      const alert = await screen.findByRole('alert');
      expect(alert).toHaveTextContent('It went wrong');
      expect(screen.getByRole('progressbar')).toBeVisible();

      const before = calls(path).length;
      await vi.advanceTimersByTimeAsync(20_000);
      const more = calls(path).length - before;
      if (again) expect(more).toBeGreaterThan(0);
      else expect(more).toBe(0);
      expect(more).toBeLessThan(5);

      broken = false;
      fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
      await waitFor(() => {
        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
      });
    } finally {
      vi.useRealTimers();
    }
  },
);

test('an answer that the page cannot read is not asked for again and again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const path = `/api/experiments/${IDS.running}`;
    const { calls } = stubFetch((url) =>
      url.pathname === path ? { status: 200, body: { id: 1 } } : undefined,
    );
    open(`/experiments/${IDS.running}`);
    expect(await screen.findByRole('alert')).toHaveTextContent('invalid_response');
    await vi.advanceTimersByTimeAsync(30_000);
    expect(calls(path)).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
});

test.each(['%', 'nope', '%2F', `${IDS.helps}0`])(
  'the address /experiments/%s is a missing page that can be left',
  async (slug) => {
    const { fetchMock } = stubFetch();
    open(`/experiments/${slug}`);
    expect(
      await screen.findByRole('heading', { name: 'There is no such experiment' }),
    ).toBeVisible();
    expect(fetchMock).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('link', { name: 'Search' }));
    expect(await screen.findByRole('textbox', { name: 'Search query' })).toBeVisible();
  },
);

test('a query set that was replaced is loaded again and has to be chosen', async () => {
  let replaced = false;
  const current = { id: 'set-2', name: 'courier golden set', description: '', query_count: 50 };
  const { fetchMock } = stubFetch((url, method) => {
    if (method === 'POST' && !replaced) {
      replaced = true;
      return failure(409, 'conflict', 'A newer version of this evaluation set was loaded.');
    }
    return replaced && url.pathname === '/api/eval-sets'
      ? { status: 200, body: { items: [current] } }
      : undefined;
  });
  open('/experiments/new');
  const user = userEvent.setup();
  const name = await screen.findByRole('textbox', { name: 'Name' });
  await user.type(name, 'Run');
  await user.click(screen.getByRole('button', { name: 'Remove Vector' }));
  await user.click(screen.getByRole('button', { name: 'Run experiment' }));

  const set = screen.getByRole('combobox', { name: 'Query set' });
  expect(await within(set).findByRole('option', { name: /50 queries/ })).toBeInTheDocument();
  expect(set).toHaveValue('');
  expect(set).toHaveAccessibleDescription(/newer version/);
  expect(name).toHaveValue('Run');
  expect(screen.queryByRole('button', { name: 'Remove Vector' })).not.toBeInTheDocument();

  await user.selectOptions(set, 'set-2');
  await user.click(screen.getByRole('button', { name: 'Run experiment' }));
  expect(await screen.findByRole('heading', { name: 'Waiting for its turn' })).toBeVisible();
  const posts = fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');
  expect(JSON.parse(posts.at(-1)?.[1]?.body as string)).toMatchObject({ eval_set_id: 'set-2' });
});

test('Back from Search finds the page as it was left', async () => {
  stubFetch();
  open(`/experiments/${IDS.helps}`);
  const user = userEvent.setup();
  await user.selectOptions(await screen.findByRole('combobox', { name: 'Compare' }), 'Keyword');
  await user.selectOptions(screen.getByRole('combobox', { name: 'With' }), 'Hybrid RRF');
  await user.selectOptions(screen.getByRole('combobox', { name: 'Show first' }), 'wins');
  await user.selectOptions(screen.getByRole('combobox', { name: 'Kind of query' }), 'symptom');
  await user.click(screen.getByRole('button', { name: 'Show all 12 queries' }));
  const links = () => screen.getAllByRole('link', { name: /as Hybrid 0\.5$/ });
  const left = links()[10]?.textContent;
  const scrollTo = vi.fn();
  vi.stubGlobal('scrollTo', scrollTo);
  vi.stubGlobal('scrollY', 1234);
  await user.click(links()[10] as HTMLElement);
  await screen.findByRole('textbox', { name: 'Search query' });

  act(() => {
    window.history.back();
  });
  expect(await screen.findByRole('combobox', { name: 'Compare' })).toHaveValue('Keyword');
  expect(screen.getByRole('combobox', { name: 'With' })).toHaveValue('Hybrid RRF');
  expect(screen.getByRole('combobox', { name: 'Show first' })).toHaveValue('wins');
  expect(screen.getByRole('combobox', { name: 'Kind of query' })).toHaveValue('symptom');
  expect(links()).toHaveLength(12);
  await waitFor(() => {
    expect(document.activeElement?.textContent).toBe(left);
  });
  expect(scrollTo).toHaveBeenLastCalledWith(0, 1234);
});

test('the query chart says that it runs sideways and takes every arrow key', async () => {
  stubFetch();
  open(`/experiments/${IDS.helps}`);
  const chart = await screen.findByRole('listbox');
  expect(chart).toHaveAttribute('aria-orientation', 'horizontal');
  const options = within(chart).getAllByRole('option');
  fireEvent.focus(chart);
  fireEvent.keyDown(chart, { key: 'ArrowDown' });
  expect(options[1]).toHaveAttribute('aria-selected', 'true');
  fireEvent.keyDown(chart, { key: 'ArrowUp' });
  expect(options[0]).toHaveAttribute('aria-selected', 'true');
});
