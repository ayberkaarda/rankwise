import type { CSSProperties, ReactNode } from 'react';

import type { Experiment } from '../api/schemas';
import { Mark } from '../components/Mark';
import { percent, plural } from '../lib/format';
import {
  baselineOf,
  byQuality,
  findingOf,
  leaders,
  type MeasuredVariant,
  type Metric,
  slowestTick,
} from './analysis';
import { capitalise, configText, FINDINGS, intervalText, milliseconds, signed } from './describe';

interface TableProps {
  variants: readonly MeasuredVariant[];
}

/** A table that scrolls sideways when it does not fit, also from the keyboard. */
function Scroll({
  label,
  columns,
  children,
}: {
  label: string;
  columns: number;
  children: ReactNode;
}) {
  return (
    <div
      className="scroll"
      tabIndex={0}
      role="region"
      aria-label={label}
      style={{ '--columns': columns } as CSSProperties}
    >
      {children}
    </div>
  );
}

function VariantName({ variant, variants }: TableProps & { variant: MeasuredVariant }) {
  return (
    <span className="variant">
      <Mark of={variant.config.mode} />
      <span>
        <b>{variant.label}</b>
        <span className="meta">
          {configText(
            variant.config,
            variants.map(({ config }) => config),
          )}
        </span>
      </span>
    </span>
  );
}

const METRICS: { key: Metric; label: string }[] = [
  { key: 'ndcg@10', label: 'nDCG@10' },
  { key: 'recall@5', label: 'Recall@5' },
  { key: 'recall@10', label: 'Recall@10' },
  { key: 'mrr@10', label: 'MRR@10' },
];

export function MetricsTable({ variants }: TableProps) {
  const best = new Map(
    METRICS.map(({ key }) => [
      key,
      leaders(variants.map(({ label, metrics }) => [label, metrics[key]])),
    ]),
  );
  const slowest = slowestTick(variants);
  return (
    <Scroll label="Every variant and metric" columns={5}>
      <table className="table middle wide metrics">
        <thead>
          <tr>
            <th scope="col">Variant</th>
            {METRICS.map(({ key, label }) => (
              <th key={key} scope="col">
                {label}
              </th>
            ))}
            <th scope="col">Time, p50 to p95</th>
          </tr>
        </thead>
        <tbody>
          {variants.map((variant) => {
            const { label, config, metrics, latency } = variant;
            return (
              <tr key={label}>
                <th scope="row">
                  <VariantName variant={variant} variants={variants} />
                </th>
                {METRICS.map(({ key }) => (
                  <td key={key}>
                    <ScoreCell
                      series={config.mode}
                      value={metrics[key]}
                      best={best.get(key)?.has(label) ?? false}
                    />
                  </td>
                ))}
                <td>
                  <div className={`cell latency of-${config.mode}`}>
                    <span className="num">
                      {milliseconds(latency.p50)} to {milliseconds(latency.p95)} ms
                    </span>
                    <span className="track">
                      <i
                        style={{
                          left: percent(latency.p50 / slowest),
                          width: percent((latency.p95 - latency.p50) / slowest),
                        }}
                      />
                    </span>
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Scroll>
  );
}

interface ScoreCellProps {
  series: MeasuredVariant['config']['mode'];
  value: number;
  best: boolean;
}

/** A score from 0 to 1 as a number and a bar. Every bar has the same scale, so all of them compare. */
function ScoreCell({ series, value, best }: ScoreCellProps) {
  return (
    <div className={`cell of-${series}${best ? ' best' : ''}`}>
      <span className="num">
        {value.toFixed(2)}
        {best && <span className="vh">, the highest</span>}
      </span>
      <span className="track">
        <i style={{ width: percent(value) }} />
      </span>
    </div>
  );
}

export function CategoryTable({
  variants,
  categories,
}: TableProps & { categories: Experiment['by_category'] }) {
  return (
    <Scroll label="nDCG@10 for each kind of query" columns={variants.length}>
      <table className="table middle wide">
        <thead>
          <tr>
            <th scope="col">Kind of query</th>
            {variants.map(({ label, config }) => (
              <th key={label} scope="col">
                <span className="keyed">
                  <Mark of={config.mode} />
                  {label}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {categories.map(({ category, query_count: count, by_variant: scores }) => {
            const best = leaders(
              variants.map(({ label }) => [label, scores.get(label)?.['ndcg@10'] ?? 0]),
            );
            return (
              <tr key={category}>
                <th scope="row">
                  <b>{capitalise(category)}</b>
                  <span className="meta">{plural(count, 'query', 'queries')}</span>
                </th>
                {variants.map(({ label, config }) => (
                  <td key={label}>
                    <ScoreCell
                      series={config.mode}
                      value={scores.get(label)?.['ndcg@10'] ?? 0}
                      best={best.has(label)}
                    />
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </Scroll>
  );
}

const INTERVAL_STEPS = [0.05, 0.1, 0.2, 0.25, 0.5, 1];

/**
 * The difference of each variant to the best single mode with its 95% interval. The scale has zero in the
 * middle, so a loss takes the same room as a win, and the numbers stand beside every line.
 */
export function IntervalTable({ variants, queryCount }: TableProps & { queryCount: number }) {
  const baseline = baselineOf(variants);
  const compared = byQuality(variants).flatMap((variant) =>
    variant.comparison ? [{ variant, comparison: variant.comparison }] : [],
  );
  if (!baseline || compared.length === 0) return null;

  const farthest = Math.max(
    ...compared.flatMap(({ comparison: { delta, ci_low: low, ci_high: high } }) =>
      [delta, low ?? 0, high ?? 0].map(Math.abs),
    ),
  );
  const limit = INTERVAL_STEPS.find((step) => farthest <= step) ?? 1;
  const at = (value: number) => percent((value + limit) / (2 * limit));

  return (
    <>
      <p className="only-narrow meta after">
        The scale runs from −{limit} to +{limit}, with zero in the middle.
      </p>
      <table className="table middle stack intervals">
        <thead>
          <tr>
            <th scope="col">Variant</th>
            <th scope="col">Difference</th>
            <th scope="col">
              <span className="vh">95% interval, drawn</span>
              <span className="scale num" aria-hidden="true">
                <span>−{limit}</span>
                <span>0</span>
                <span>+{limit}</span>
              </span>
            </th>
            <th scope="col">95% interval</th>
            <th scope="col">Against {baseline.label}</th>
          </tr>
        </thead>
        <tbody>
          {compared.map(({ variant, comparison }) => {
            const finding = findingOf(comparison, queryCount);
            const { delta, ci_low: low, ci_high: high } = comparison;
            const interval = finding !== 'observed' && low !== null && high !== null;
            return (
              <tr key={variant.label}>
                <th scope="row">
                  <VariantName variant={variant} variants={variants} />
                </th>
                <td className="num" data-label="Difference">
                  <b>{signed(delta)}</b>
                </td>
                <td className="plot">
                  <span className={`whisker of-${variant.config.mode}`} aria-hidden="true">
                    {interval && (
                      <i style={{ left: at(low), width: percent((high - low) / (2 * limit)) }} />
                    )}
                    <span style={{ left: at(delta) }}>
                      <Mark of={variant.config.mode} />
                    </span>
                  </span>
                </td>
                <td className="num" data-label="95% interval">
                  {interval ? intervalText(comparison) : <span className="dim">None</span>}
                </td>
                <td data-label={`Against ${baseline.label}`}>
                  {finding === 'unclear' || finding === 'observed' ? (
                    <span className="dim">{FINDINGS[finding]}</span>
                  ) : (
                    <b>{FINDINGS[finding]}</b>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}
