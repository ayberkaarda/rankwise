import type { VariantConfig } from '../api/schemas';
import { formatWhen } from '../lib/format';
import {
  baselineOf,
  byQuality,
  type Comparison,
  type Finding,
  findingOf,
  leaders,
  type MeasuredVariant,
} from './analysis';

const MINUS = '−';

/** Three decimals, or more when fewer would turn a small difference into none. */
function precise(value: number): string {
  const size = Math.abs(value);
  if (size === 0 || size >= 0.0005) return size.toFixed(3);
  return size >= 0.00005 ? size.toFixed(4) : size.toPrecision(1);
}

export function signed(value: number): string {
  if (value === 0) return '0.000';
  return `${value > 0 ? '+' : MINUS}${precise(value)}`;
}

export function signedShort(value: number): string {
  const text = Math.abs(value).toFixed(2);
  if (Number(text) === 0) return '0.00';
  return `${value > 0 ? '+' : MINUS}${text}`;
}

export function intervalText({ ci_low: low, ci_high: high }: Comparison): string {
  return `${signed(low)} to ${signed(high)}`;
}

/** Whole milliseconds, or one decimal where that would hide the difference. */
export function milliseconds(value: number): string {
  return value < 10 && !Number.isInteger(value) ? value.toFixed(1) : value.toFixed(0);
}

export const FINDINGS: Record<Finding, string> = {
  better: 'Better',
  worse: 'Worse',
  unclear: 'No difference shown',
};

export function capitalise(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function startedText(iso: string): string {
  const when = formatWhen(iso);
  return `Started ${when.startsWith('Today') ? when.replace('Today', 'today') : when}`;
}

const varies = (values: readonly (number | null)[]) =>
  new Set(values.filter((value) => value !== null)).size > 1;

/**
 * The settings of a variant in a few words. Candidates and ef_search are named only when the experiment
 * varies them, because otherwise they say nothing about the difference between two rows.
 */
export function configText(config: VariantConfig, all: readonly VariantConfig[]): string {
  const { mode, fusion, alpha, rrf_k: rrfK, candidates, ef_search: efSearch } = config;
  let text = `${mode} only`;
  if (mode === 'hybrid') {
    text = fusion === 'rrf' ? 'RRF' : `weighted, alpha ${alpha ?? '?'}`;
    if (fusion === 'rrf' && rrfK !== null) text += `, k ${rrfK}`;
  }
  const parts = [text];
  if (candidates !== null && varies(all.map((other) => other.candidates))) {
    parts.push(`${candidates} candidates`);
  }
  const efVaries = varies(all.map((other) => other.ef_search));
  if (mode !== 'keyword' && efSearch !== null && (efVaries || mode === 'vector')) {
    parts.push(`ef_search ${efSearch}`);
  }
  return parts.join(', ');
}

const list = new Intl.ListFormat('en');

const names = (variants: readonly MeasuredVariant[]) =>
  list.format(variants.map(({ label }) => label));

export interface Verdict {
  /** The best variant, or all of them when they share the highest score. */
  lead: string;
  rest: string;
}

/**
 * The result in words. It says "better" or "worse" only for an interval that excludes zero, and it reads
 * the same way whether the hybrid variants win or lose.
 */
export function verdictFor(variants: readonly MeasuredVariant[], queryCount: number): Verdict {
  const ranked = byQuality(variants);
  const best = ranked[0];
  if (!best) return { lead: '', rest: 'This experiment has no variants.' };

  const score = best.metrics['ndcg@10'].toFixed(3);
  const queries = `${queryCount} ${queryCount === 1 ? 'query' : 'queries'}`;
  if (ranked.length === 1) {
    return {
      lead: best.label,
      rest: `has an nDCG@10 of ${score} over ${queries}. There is no other variant to compare it with.`,
    };
  }

  const top = leaders(ranked.map(({ label, metrics }) => [label, metrics['ndcg@10']]));
  const lead = list.format(top);
  const has = `${top.size > 1 ? 'share' : 'has'} the highest nDCG@10, ${score}`;

  const baseline = baselineOf(variants);
  if (!baseline) {
    return {
      lead,
      rest: `${has}. Without a keyword or vector variant to compare with, no difference was tested.`,
    };
  }

  if (top.has(baseline.label)) {
    const having = (wanted: Finding) =>
      ranked.filter(
        ({ label, comparison }) =>
          !top.has(label) && comparison && findingOf(comparison) === wanted,
      );
    const worse = names(having('worse'));
    const unclear = names(having('unclear'));
    if (!worse && !unclear) return { lead, rest: `${has}.` };
    if (!unclear) return { lead, rest: `${has}. These ${queries} show that ${worse} did worse.` };
    if (!worse) {
      return { lead, rest: `${has}, but these ${queries} do not show a difference to ${unclear}.` };
    }
    return {
      lead,
      rest: `${has}, and no other variant is shown to be better. ${worse} did worse. For ${unclear}, these ${queries} do not show a difference.`,
    };
  }

  const comparison = best.comparison;
  if (!comparison) return { lead, rest: `${has}.` };
  const evidence = `The difference is ${signed(comparison.delta)}, with a 95% interval from ${signed(comparison.ci_low)} to ${signed(comparison.ci_high)}.`;
  const time = `Its p95 is ${milliseconds(best.latency.p95)} ms, against ${milliseconds(baseline.latency.p95)} ms for ${baseline.label}.`;
  const single = `${baseline.label}, the best single mode`;
  if (findingOf(comparison) === 'better') {
    return { lead, rest: `${has}, and is better than ${single}. ${evidence} ${time}` };
  }
  return {
    lead,
    rest: `${has}, but these ${queries} do not show that it is better than ${single}. ${evidence} ${time}`,
  };
}
