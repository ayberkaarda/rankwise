import '../styles/data.css';
import '../styles/experiments.css';

import { type SyntheticEvent, useEffect, useRef, useState } from 'react';
import { Link } from 'wouter';

import { listEvalSets, startProblem } from '../api/client';
import type { EvalSetSummary } from '../api/schemas';
import { ErrorPanel } from '../components/ErrorPanel';
import { Icon } from '../components/Icon';
import { Problem } from '../components/Problem';
import { formatCount, plural } from '../lib/format';
import { useDelayed } from '../lib/useDelayed';
import { usePolled } from '../lib/usePolled';
import { useDraft, useInterrupted } from '../session/drafts';
import {
  FIRST_VARIANTS,
  isUsed,
  nextVariant,
  type NumberField,
  problemsOf,
  toVariants,
  type VariantDraft,
} from './draft';
import { useStartExperiment } from './useStartExperiment';

/** Only for another try after a failure. The list itself does not change while the form is open. */
const POLL_MS = 3000;

export function NewExperimentPage() {
  const { value: evalSets, error, retry } = usePolled(POLL_MS, listEvalSets, () => false);
  const slow = useDelayed(evalSets === null && error === null);

  useEffect(() => {
    document.title = 'New experiment - Rankwise';
  }, []);

  return (
    <div className="wrap page experiment" id="results" tabIndex={-1}>
      <Link className="small" href="/experiments">
        All experiments
      </Link>
      <h1>New experiment</h1>
      {slow && (
        <p className="after" role="status">
          Loading the query sets
        </p>
      )}
      {error && !evalSets && (
        <div className="after">
          <ErrorPanel title="Query sets did not load" message={error.message} code={error.code}>
            <button className="btn pri" type="button" onClick={retry}>
              Try again
            </button>
          </ErrorPanel>
        </div>
      )}
      {evalSets?.length === 0 && (
        <div className="say after">
          <h2 className="title-16">There is no query set yet</h2>
          <p>
            An experiment needs queries whose right answers are known. Load a file of them on the
            server:
          </p>
          <p className="mono small">rankwise load-golden FILE --source NAME</p>
        </div>
      )}
      {evalSets && evalSets.length > 0 && <ExperimentForm evalSets={evalSets} onStale={retry} />}
    </div>
  );
}

interface ExperimentFormProps {
  evalSets: readonly EvalSetSummary[];
  /** The server no longer takes a set from this list. */
  onStale: () => void;
}

function ExperimentForm({ evalSets, onStale }: ExperimentFormProps) {
  const { busy, error, start } = useStartExperiment();
  const form = useRef<HTMLFormElement>(null);
  const interrupted = useInterrupted('sending experiment', busy);
  const [name, setName] = useDraft('experiment name', '');
  const [chosenSet, setChosenSet] = useDraft('experiment query set', evalSets[0]?.id ?? '');
  const [variants, setVariants] = useDraft('experiment variants', FIRST_VARIANTS);
  const [left, setLeft] = useState<ReadonlySet<string>>(new Set());
  const [submitted, setSubmitted] = useState(false);
  const [replaced, setReplaced] = useState<string | null>(null);

  const current = evalSets.filter(({ id }) => id !== replaced);
  // A form that comes back after a sign-in can name a set that was replaced in the meantime.
  const evalSetId = current.some(({ id }) => id === chosenSet) ? chosenSet : '';
  const problems = problemsOf(name, variants);
  if (!evalSetId) {
    problems.set(
      'eval-set',
      'A newer version of this query set was loaded. Choose it, then run again.',
    );
  }
  let failure: string | null = null;
  if (error && evalSetId) failure = startProblem(error);
  else if (interrupted && !busy) {
    failure =
      'Your session ended while this was being sent. If it is not among the experiments, run it again.';
  }
  // A field is judged once it was left, and all of them once the form was sent.
  const problemOf = (id: string) => (submitted || left.has(id) ? (problems.get(id) ?? null) : null);
  const leave = (id: string) => {
    setLeft((previous) => new Set(previous).add(id));
  };

  const queries = current.find(({ id }) => id === evalSetId)?.query_count ?? 0;

  async function submit(event: SyntheticEvent) {
    event.preventDefault();
    if (busy) return;
    setSubmitted(true);
    const [first] = problems.keys();
    if (first !== undefined) {
      form.current?.querySelector<HTMLElement>(`#${first}`)?.focus();
      return;
    }
    const refused = await start({
      name: name.trim(),
      eval_set_id: evalSetId,
      variants: toVariants(variants),
    });
    if (refused?.status === 409) {
      // Everything else in the form is still good. Only the set has to be chosen again.
      setReplaced(evalSetId);
      setChosenSet('');
      onStale();
      form.current?.querySelector<HTMLElement>('#eval-set')?.focus();
    }
  }

  function change(key: number, update: Partial<VariantDraft>) {
    setVariants((previous) =>
      previous.map((variant) => (variant.key === key ? { ...variant, ...update } : variant)),
    );
  }

  function add() {
    const variant = nextVariant(variants);
    setVariants([...variants, variant]);
    // The new row is drawn after this event.
    requestAnimationFrame(() => {
      const input = form.current?.querySelector<HTMLInputElement>(`#label-${variant.key}`);
      input?.focus();
      input?.select();
    });
  }

  function remove(key: number) {
    setVariants(variants.filter((variant) => variant.key !== key));
    form.current?.querySelector<HTMLElement>('#add-variant')?.focus();
  }

  return (
    <form ref={form} noValidate onSubmit={(event) => void submit(event)}>
      <div className="basics">
        <div className="field">
          <label className="label" htmlFor="name">
            Name
          </label>
          <input
            className="input"
            id="name"
            type="text"
            autoComplete="off"
            value={name}
            aria-invalid={problemOf('name') !== null}
            aria-describedby={problemOf('name') ? 'name-problem' : undefined}
            onChange={(event) => {
              setName(event.target.value);
            }}
            onBlur={() => {
              if (name) leave('name');
            }}
          />
          <Problem id="name-problem" message={problemOf('name')} />
        </div>
        <div className="field">
          <label className="label" htmlFor="eval-set">
            Query set
          </label>
          <select
            className="select"
            id="eval-set"
            value={evalSetId}
            aria-invalid={problemOf('eval-set') !== null}
            aria-describedby={problemOf('eval-set') ? 'eval-set-problem' : undefined}
            onChange={(event) => {
              setChosenSet(event.target.value);
            }}
          >
            {!evalSetId && <option value="">Choose a query set</option>}
            {current.map(({ id, name: setName, query_count: count }) => (
              <option key={id} value={id}>
                {setName}, {plural(count, 'query', 'queries')}
              </option>
            ))}
          </select>
          <Problem id="eval-set-problem" message={problemOf('eval-set')} />
        </div>
      </div>
      <section aria-labelledby="variants-title">
        <h2 id="variants-title">Variants</h2>
        <p className="lede small">
          Every variant answers every query. Change one setting at a time to see what it does.
        </p>
        <table className="table middle stack builder">
          <thead>
            <tr>
              <th scope="col">Label</th>
              <th scope="col">Search by</th>
              <th scope="col">Combine with</th>
              <th scope="col">Alpha</th>
              <th scope="col">RRF k</th>
              <th scope="col">Candidates</th>
              <th scope="col">ef_search</th>
              <th scope="col">
                <span className="vh">Remove</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {variants.map((variant) => (
              <VariantRow
                key={variant.key}
                variant={variant}
                only={variants.length === 1}
                problemOf={problemOf}
                onLeave={leave}
                onChange={(update) => {
                  change(variant.key, update);
                }}
                onRemove={() => {
                  remove(variant.key);
                }}
              />
            ))}
          </tbody>
        </table>
        <p className="after">
          <button className="btn" type="button" id="add-variant" onClick={add}>
            Add variant
          </button>
        </p>
      </section>
      <Problem id="failure" message={failure} />
      <div className="send">
        <button className="btn pri" type="submit" aria-disabled={busy}>
          {busy ? 'Starting' : 'Run experiment'}
        </button>
        <p className="small dim">
          {plural(variants.length, 'variant')} and {plural(queries, 'query', 'queries')} make{' '}
          {formatCount(variants.length * queries)} rankings to score. They are repeated to measure
          time.
        </p>
      </div>
    </form>
  );
}

interface VariantRowProps {
  variant: VariantDraft;
  /** The last row cannot be removed, because an experiment needs one. */
  only: boolean;
  problemOf: (id: string) => string | null;
  onLeave: (id: string) => void;
  onChange: (update: Partial<VariantDraft>) => void;
  onRemove: () => void;
}

function VariantRow({ variant, only, problemOf, onLeave, onChange, onRemove }: VariantRowProps) {
  const { key, label, mode, fusion } = variant;

  const input = (field: NumberField | 'label', text: string) => {
    const id = `${field}-${key}`;
    const problem = problemOf(id);
    return (
      <>
        <input
          className={field === 'label' ? 'input' : 'input num'}
          id={id}
          type="text"
          inputMode={field === 'label' ? undefined : field === 'alpha' ? 'decimal' : 'numeric'}
          autoComplete="off"
          aria-label={field === 'label' ? 'Label' : `${text} of ${label || 'this variant'}`}
          value={variant[field]}
          aria-invalid={problem !== null}
          aria-describedby={problem ? `${id}-problem` : undefined}
          onChange={(event) => {
            onChange({ [field]: event.target.value });
          }}
          onBlur={() => {
            onLeave(id);
          }}
        />
        <Problem id={`${id}-problem`} message={problem} />
      </>
    );
  };
  const cell = (field: NumberField, text: string) =>
    isUsed(field, variant) ? (
      <td data-label={text}>{input(field, text)}</td>
    ) : (
      <td className="unused">Not used</td>
    );

  return (
    <tr>
      <th scope="row">{input('label', 'Label')}</th>
      <td data-label="Search by">
        <select
          className="select"
          aria-label={`Search by, ${label || 'this variant'}`}
          value={mode}
          onChange={(event) => {
            onChange({ mode: event.target.value as VariantDraft['mode'] });
          }}
        >
          <option value="keyword">Keyword</option>
          <option value="vector">Vector</option>
          <option value="hybrid">Hybrid</option>
        </select>
      </td>
      {isUsed('fusion', variant) ? (
        <td data-label="Combine with">
          <select
            className="select"
            aria-label={`Combine with, ${label || 'this variant'}`}
            value={fusion}
            onChange={(event) => {
              onChange({ fusion: event.target.value as VariantDraft['fusion'] });
            }}
          >
            <option value="rrf">RRF</option>
            <option value="weighted">Weighted</option>
          </select>
        </td>
      ) : (
        <td className="unused">Not used</td>
      )}
      {cell('alpha', 'Alpha')}
      {cell('rrfK', 'RRF k')}
      {cell('candidates', 'Candidates')}
      {cell('efSearch', 'ef_search')}
      <td className="remove">
        <button
          className="btn quiet"
          type="button"
          aria-label={`Remove ${label || 'this variant'}`}
          disabled={only}
          onClick={onRemove}
        >
          <Icon name="remove" />
          <span className="only-narrow">Remove</span>
        </button>
      </td>
    </tr>
  );
}
