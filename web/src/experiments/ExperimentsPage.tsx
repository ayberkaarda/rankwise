import '../styles/data.css';
import '../styles/experiments.css';

import { useEffect } from 'react';
import { Link } from 'wouter';

import { listExperiments } from '../api/client';
import type { ExperimentSummary } from '../api/schemas';
import { ErrorPanel } from '../components/ErrorPanel';
import { Status } from '../components/Status';
import { formatWhen } from '../lib/format';
import { useDelayed } from '../lib/useDelayed';
import { usePolled } from '../lib/usePolled';

const POLL_MS = 3000;

const anyActive = (experiments: readonly ExperimentSummary[]) =>
  experiments.some(({ status }) => status === 'queued' || status === 'running');

export function ExperimentsPage() {
  const { value: experiments, error, retry } = usePolled(POLL_MS, listExperiments, anyActive);
  const slow = useDelayed(experiments === null && error === null);

  useEffect(() => {
    document.title = 'Experiments - Rankwise';
  }, []);

  return (
    <div className="wrap page experiments" id="results" tabIndex={-1}>
      <div className="page-head">
        <div>
          <h1>Experiments</h1>
          <p className="lede">
            Run the same queries through several strategies and compare what each one finds.
          </p>
        </div>
        {experiments?.length !== 0 && (
          <Link className="btn pri" href="/experiments/new">
            New experiment
          </Link>
        )}
      </div>
      {error && (
        <ErrorPanel title="Experiments did not load" message={error.message} code={error.code}>
          <button className="btn pri" type="button" onClick={retry}>
            Try again
          </button>
        </ErrorPanel>
      )}
      {experiments && experiments.length > 0 && <ExperimentTable experiments={experiments} />}
      {experiments?.length === 0 && (
        <div className="say">
          <h2 className="title-16">Find out which strategy wins</h2>
          <p>
            An experiment runs one set of queries through several strategies and scores each one.
            Start with keyword, vector and hybrid.
          </p>
          <div className="buttons">
            <Link className="btn pri" href="/experiments/new">
              New experiment
            </Link>
          </div>
        </div>
      )}
      {slow && (
        <>
          <p className="vh" role="status">
            Loading experiments
          </p>
          <table className="table list loading" aria-hidden="true">
            <TableHead />
            <tbody>
              {[72, 64, 70].map((width) => (
                <tr key={width}>
                  <td colSpan={6}>
                    <span style={{ width: `${width}%` }} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

function TableHead() {
  return (
    <thead>
      <tr>
        <th scope="col">Name</th>
        <th scope="col">Status</th>
        <th scope="col">Variants</th>
        <th scope="col">Best nDCG@10</th>
        <th scope="col">Query set</th>
        <th scope="col">Started</th>
      </tr>
    </thead>
  );
}

function ExperimentTable({ experiments }: { experiments: readonly ExperimentSummary[] }) {
  return (
    <table className="table list stack">
      <TableHead />
      <tbody>
        {experiments.map((experiment) => {
          const { id, name, status, best } = experiment;
          return (
            <tr key={id}>
              <th scope="row">
                <Link className="name" href={`/experiments/${encodeURIComponent(id)}`}>
                  {name}
                </Link>
              </th>
              <td data-label="Status">
                <Status of={status} />
              </td>
              <td data-label="Variants">
                <span className="dim">{experiment.variant_labels.join(', ')}</span>
              </td>
              <td data-label="Best nDCG@10">
                {best ? (
                  <span className="num">
                    <b>{best['ndcg@10'].toFixed(3)}</b> {best.label}
                  </span>
                ) : (
                  <span className="dim">No result</span>
                )}
              </td>
              <td data-label="Query set">
                <span>{experiment.eval_set_name}</span>
              </td>
              <td data-label="Started">
                <time className="num" dateTime={experiment.created_at}>
                  {formatWhen(experiment.created_at)}
                </time>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
