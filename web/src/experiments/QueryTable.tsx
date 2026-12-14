import { type ReactNode, useMemo } from 'react';
import { Link } from 'wouter';

import type { Experiment } from '../api/schemas';
import { ordinal, percent, plural } from '../lib/format';
import { searchHref } from '../search/params';
import { type Duel, leaders, type MeasuredVariant, misses, type QueryScores } from './analysis';
import { capitalise } from './describe';
import { type Order, rememberPlace, type View } from './view';

const FIRST_ROWS = 8;

interface QueryTableProps {
  variants: readonly MeasuredVariant[];
  /** Every query, the largest win of the compared variant first. */
  duels: readonly Duel[];
  /** The variant that the order is about, and whose settings a query opens with. */
  compared: MeasuredVariant;
  evalSet: Experiment['eval_set'];
  view: View;
  onView: (change: Partial<View>) => void;
}

export function QueryTable({ variants, duels, compared, evalSet, view, onView }: QueryTableProps) {
  const { first: order, all } = view;

  const categories = useMemo(
    () => [...new Set(duels.map(({ query }) => query.category))].sort(),
    [duels],
  );
  // A kind that the address names but the experiment does not have would leave the table empty.
  const category = categories.includes(view.kind) ? view.kind : '';
  const rows = useMemo(() => {
    const queries = duels
      .map(({ query }) => query)
      .filter((query) => !category || query.category === category);
    if (order === 'loses') queries.reverse();
    if (order === 'missed') queries.sort((a, b) => misses(b) - misses(a));
    return queries;
  }, [duels, order, category]);
  const shown = all ? rows : rows.slice(0, FIRST_ROWS);

  const hrefFor = ({ query }: QueryScores, { config }: MeasuredVariant) =>
    searchHref({
      q: query,
      k: 10,
      mode: config.mode,
      fusion: config.fusion ?? 'rrf',
      alpha: config.alpha ?? 0.5,
      source: evalSet.source_id,
    });

  return (
    <>
      <div className="filters">
        <div className="field order">
          <label className="label" htmlFor="order">
            Show first
          </label>
          <select
            className="select"
            id="order"
            value={order}
            onChange={(event) => {
              onView({ first: event.target.value as Order });
            }}
          >
            <option value="loses">Where {compared.label} loses most</option>
            <option value="wins">Where {compared.label} wins most</option>
            <option value="missed">Missed by most variants</option>
          </select>
        </div>
        {categories.length > 1 && (
          <div className="field">
            <label className="label" htmlFor="category">
              Kind of query
            </label>
            <select
              className="select"
              id="category"
              value={category}
              onChange={(event) => {
                onView({ kind: event.target.value });
              }}
            >
              <option value="">All kinds</option>
              {categories.map((name) => (
                <option key={name} value={name}>
                  {capitalise(name)}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>
      <div className="query-scroll">
        <table
          className="table middle stack queries"
          style={{ '--columns': variants.length } as React.CSSProperties}
        >
          <thead>
            <tr>
              <th scope="col">Query</th>
              <th scope="col">Kind</th>
              {variants.map(({ label }) => (
                <th key={label} scope="col">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((query) => {
              const best = leaders(
                variants.map(({ label }) => [label, query.by_variant.get(label)?.['ndcg@10'] ?? 0]),
              );
              return (
                <tr key={query.query_id}>
                  <th scope="row">
                    <PlacedLink href={hrefFor(query, compared)} place={query.query_id}>
                      {query.query}
                    </PlacedLink>
                  </th>
                  <td className="kind">{capitalise(query.category)}</td>
                  {variants.map((variant) => (
                    <td key={variant.label} data-label={variant.label}>
                      <QueryCell
                        query={query}
                        variant={variant}
                        best={best.has(variant.label)}
                        href={hrefFor(query, variant)}
                      />
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {rows.length > FIRST_ROWS && (
        <p className="after">
          <button
            className="btn"
            type="button"
            aria-expanded={all}
            onClick={() => {
              onView({ all: !all });
            }}
          >
            {all
              ? `Show the first ${FIRST_ROWS}`
              : `Show all ${plural(rows.length, 'query', 'queries')}`}
          </button>
        </p>
      )}
    </>
  );
}

interface QueryCellProps {
  query: QueryScores;
  variant: MeasuredVariant;
  best: boolean;
  href: string;
}

function QueryCell({ query, variant, best, href }: QueryCellProps) {
  const { 'ndcg@10': score = 0, first_relevant_rank: rank = null } =
    query.by_variant.get(variant.label) ?? {};
  const place = rank === null ? 'missed' : ordinal(rank);
  return (
    <PlacedLink
      place={`${query.query_id} ${variant.label}`}
      className={`query-cell of-${variant.config.mode}${best && score > 0 ? ' best' : ''}`}
      href={href}
    >
      <span className="num">{score.toFixed(2)}</span> <span className="dim">{place}</span>{' '}
      <span className="vh">
        {rank === null ? '' : 'first hit, '}search {query.query} as {variant.label}
      </span>
      <span className="track">
        <i style={{ width: percent(score) }} />
      </span>
    </PlacedLink>
  );
}

interface PlacedLinkProps {
  href: string;
  /** Names this link on the page, so that Back can return to it. */
  place: string;
  className?: string;
  children: ReactNode;
}

function PlacedLink({ href, place, className, children }: PlacedLinkProps) {
  return (
    <Link
      href={href}
      className={className}
      data-place={place}
      onClick={() => {
        rememberPlace(place);
      }}
    >
      {children}
    </Link>
  );
}
