import '../styles/data.css';
import '../styles/experiments.css';

import { type ReactNode, useCallback, useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { Link } from 'wouter';

import { getExperiment, startProblem } from '../api/client';
import type { Experiment } from '../api/schemas';
import { ErrorPanel } from '../components/ErrorPanel';
import { Mark } from '../components/Mark';
import { Problem } from '../components/Problem';
import { Status } from '../components/Status';
import { formatCount, percent, plural } from '../lib/format';
import { useDelayed } from '../lib/useDelayed';
import { usePolled } from '../lib/usePolled';
import {
  baselineOf,
  comparedPair,
  duels as duelsOf,
  findingOf,
  type MeasuredVariant,
  measuredVariants,
  seriesPair,
  slowestTick,
} from './analysis';
import { startedText, verdictFor } from './describe';
import { QueryTable } from './QueryTable';
import { useStartExperiment } from './useStartExperiment';
import { CategoryTable, IntervalTable, MetricsTable } from './VariantTables';
import { returnToPlace, useView } from './view';
import { WinLossChart } from './WinLossChart';

const POLL_MS = 2000;

const isActive = ({ status }: Experiment) => status === 'queued' || status === 'running';

/** Every experiment has an id of this form, so nothing else needs to be asked for. */
const ID = /^[\da-f]{8}(-[\da-f]{4}){3}-[\da-f]{12}$/i;

export function ExperimentPage({ id }: { id: string }) {
  return (
    <div className="wrap page experiment" id="results" tabIndex={-1}>
      <Link className="small" href="/experiments">
        All experiments
      </Link>
      {ID.test(id) ? <LoadedExperiment id={id} /> : <Missing />}
    </div>
  );
}

function Missing() {
  useEffect(() => {
    document.title = 'Experiment - Rankwise';
  }, []);
  return (
    <div className="say after">
      <h1>There is no such experiment</h1>
      <p>It may have been deleted, or the address is mistyped.</p>
    </div>
  );
}

function LoadedExperiment({ id }: { id: string }) {
  const load = useCallback((signal: AbortSignal) => getExperiment(id, signal), [id]);
  const { value: experiment, error, retry } = usePolled(POLL_MS, load, isActive);
  const slow = useDelayed(experiment === null && error === null);

  useEffect(() => {
    document.title = `${experiment?.name ?? 'Experiment'} - Rankwise`;
  }, [experiment?.name]);

  if (!experiment && error?.status === 404) return <Missing />;

  const problem = error && (
    <div className="after">
      <ErrorPanel
        title={experiment ? 'This page is not up to date' : 'The experiment did not load'}
        message={error.message}
        code={error.code}
      >
        <button className="btn pri" type="button" onClick={retry}>
          Try again
        </button>
      </ErrorPanel>
    </div>
  );
  if (experiment) return <ExperimentView experiment={experiment} problem={problem} />;
  return (
    <>
      {problem && <h1 className="vh">Experiment</h1>}
      {problem}
      {slow && (
        <p className="after" role="status">
          Loading the experiment
        </p>
      )}
    </>
  );
}

interface ExperimentViewProps {
  experiment: Experiment;
  /** Says that the last refresh failed, above the state that is known. */
  problem: ReactNode;
}

function ExperimentView({ experiment, problem }: ExperimentViewProps) {
  const { name, status, eval_set: evalSet, created_at: createdAt } = experiment;
  const { busy, error, start } = useStartExperiment();
  const replaced = error?.status === 409;
  const runAgain = () => {
    void start({
      name,
      eval_set_id: evalSet.id,
      variants: experiment.variants.map(({ label, config }) => ({ label, ...config })),
    });
  };

  return (
    <>
      <div className="page-head">
        <div>
          <h1>{name}</h1>
          <div className="facts">
            <span role="status">
              <Status of={status} />
            </span>
            <span>
              {evalSet.name}, {plural(evalSet.query_count, 'query', 'queries')}
            </span>
            <span>{startedText(createdAt)}</span>
          </div>
        </div>
        {status === 'done' && (
          <button className="btn" type="button" aria-disabled={busy} onClick={runAgain}>
            Run again
          </button>
        )}
      </div>
      <Problem
        id="again-problem"
        message={
          replaced
            ? 'This query set was replaced by a newer version. Start a new experiment to use it.'
            : error && startProblem(error)
        }
      />
      {problem}
      {isActive(experiment) && <Progress experiment={experiment} />}
      {status === 'failed' && (
        <ErrorPanel
          title={`${name} stopped`}
          message={experiment.error ?? 'The server did not say why.'}
        >
          <button className="btn pri" type="button" aria-disabled={busy} onClick={runAgain}>
            Run again
          </button>
        </ErrorPanel>
      )}
      {status === 'done' && <Results experiment={experiment} />}
    </>
  );
}

function Progress({ experiment }: { experiment: Experiment }) {
  const { name, status, progress, variants } = experiment;
  const { done, total } = progress;
  return (
    <section className="job" aria-label={`Progress of ${name}`}>
      <h2 className="title-16">
        {status === 'queued' ? 'Waiting for its turn' : 'Searching and scoring'}
      </h2>
      {total > 0 && (
        <div>
          <div
            className="progress"
            role="progressbar"
            aria-label="Experiment progress"
            aria-valuemin={0}
            aria-valuemax={total}
            aria-valuenow={Math.min(done, total)}
          >
            <i style={{ width: percent(done / total) }} />
          </div>
          <p className="small num">
            {formatCount(done)} of {plural(total, 'search', 'searches')}
          </p>
        </div>
      )}
      <p className="small dim">
        Every variant searches each query once to score it and again to measure time. Results appear
        here when {variants.length === 1 ? 'the variant is' : `all ${variants.length} variants are`}{' '}
        done. You can leave this page.
      </p>
    </section>
  );
}

function Results({ experiment }: { experiment: Experiment }) {
  const variants = useMemo(() => measuredVariants(experiment), [experiment]);
  const { per_query: queries, by_category: categories, eval_set: evalSet } = experiment;
  const baseline = baselineOf(variants);
  const { lead, rest } = verdictFor(variants, queries.length);
  const tested = variants.some(
    ({ comparison }) => comparison && findingOf(comparison, queries.length) !== 'observed',
  );
  const page = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    returnToPlace(page.current);
  }, []);
  const sizes = categories.map(({ query_count: count }) => count);
  const [smallest, biggest] = [Math.min(...sizes), Math.max(...sizes)];

  return (
    <div ref={page}>
      <p className="verdict">
        <b>{lead}</b> {rest}
      </p>
      {baseline && (
        <section aria-labelledby="interval-title">
          <h2 id="interval-title">Is the difference real?</h2>
          <p className="lede small">
            {tested
              ? `Each line is the 95% interval, the range of differences to ${baseline.label} in mean nDCG@10 that fits these ${plural(queries.length, 'query', 'queries')}, and where it crosses zero the queries do not show which of the two is better.`
              : `The table shows the observed differences to ${baseline.label} in nDCG@10. They have no interval, so it is not known whether they would hold for others.`}
          </p>
          <IntervalTable variants={variants} queryCount={queries.length} />
          {tested && (
            <p className="small dim after">
              Each interval stands alone and is not adjusted for comparing several variants, so the
              more variants there are, the likelier one of them looks different by chance.
            </p>
          )}
        </section>
      )}
      <section aria-labelledby="metrics-title">
        <h2 id="metrics-title">Every variant, every metric</h2>
        <p className="lede small">
          Quality runs from 0 to 1 and higher is better. Time is drawn from 0 to{' '}
          {slowestTick(variants)} ms and lower is better. The highest quality score in each column
          is underlined.
        </p>
        <MetricsTable variants={variants} />
      </section>
      {categories.length > 1 && (
        <section aria-labelledby="category-title">
          <h2 id="category-title">Which strategy suits which query</h2>
          <p className="lede small">
            Mean nDCG@10 for each kind of query in the set. The highest in each row is underlined. A
            row stands for only{' '}
            {smallest === biggest
              ? plural(biggest, 'query', 'queries')
              : `${smallest} to ${biggest} queries`}
            , so read it as a hint, not as a finding.
          </p>
          <CategoryTable variants={variants} categories={categories} />
        </section>
      )}
      <QueryByQuery variants={variants} queries={queries} evalSet={evalSet} />
    </div>
  );
}

interface QueryByQueryProps {
  variants: readonly MeasuredVariant[];
  queries: Experiment['per_query'];
  evalSet: Experiment['eval_set'];
}

function QueryByQuery({ variants, queries, evalSet }: QueryByQueryProps) {
  const [view, setView] = useView();
  const [a, b] = comparedPair(variants, view.compare, view.with);
  const duels = useMemo(
    () => (a ? duelsOf(queries, a.label, b?.label ?? a.label) : []),
    [queries, a, b],
  );
  if (!a || queries.length === 0) return null;

  const count = (wanted: 'a' | 'b' | 'tie') =>
    duels.filter(({ outcome }) => outcome === wanted).length;
  const series = b && seriesPair(a, b);

  return (
    <>
      {b && series && (
        <section aria-labelledby="winloss-title">
          <h2 id="winloss-title">Wins and losses, query by query</h2>
          <p className="lede small">
            Each bar is one query, and its length is the difference in nDCG@10. It points towards
            the strategy that ranked the query better.
          </p>
          <div className="compare">
            <VariantSelect
              id="compare-a"
              label="Compare"
              value={a.label}
              options={variants.filter((variant) => variant !== b)}
              onChange={(label) => {
                setView({ compare: label, with: b.label });
              }}
            />
            <VariantSelect
              id="compare-b"
              label="With"
              value={b.label}
              options={variants.filter((variant) => variant !== a)}
              onChange={(label) => {
                setView({ compare: a.label, with: label });
              }}
            />
            <ul className="tally">
              <li>
                <Mark of={series[0]} />
                {a.label} higher <b>{count('a')}</b>
              </li>
              <li>
                <Mark of="tie" />
                Tied <b>{count('tie')}</b>
              </li>
              <li>
                <Mark of={series[1]} />
                {b.label} higher <b>{count('b')}</b>
              </li>
            </ul>
          </div>
          <WinLossChart duels={duels} a={a} b={b} />
        </section>
      )}
      <section aria-labelledby="queries-title">
        <h2 id="queries-title">Queries</h2>
        <p className="lede small">
          nDCG@10, with the position of the first relevant result. A score opens its query in
          Search, in {evalSet.source_name} and with the mode, fusion and balance of that variant.
          The query itself opens as {a.label}. Search uses its own RRF k, candidates and ef_search.
        </p>
        <QueryTable
          variants={variants}
          duels={duels}
          compared={a}
          evalSet={evalSet}
          view={view}
          onView={setView}
        />
      </section>
    </>
  );
}

function VariantSelect({
  id,
  label,
  value,
  options,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  options: readonly MeasuredVariant[];
  onChange: (label: string) => void;
}) {
  return (
    <div className="field">
      <label className="label" htmlFor={id}>
        {label}
      </label>
      <select
        className="select"
        id={id}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      >
        {options.map((option) => (
          <option key={option.label} value={option.label}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}
