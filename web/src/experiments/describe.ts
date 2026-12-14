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
  return low === null || high === null ? 'None' : `${signed(low)} to ${signed(high)}`;
}

/** Whole milliseconds, or one decimal where that would hide the difference. */
export function milliseconds(value: number): string {
  return value < 10 && !Number.isInteger(value) ? value.toFixed(1) : value.toFixed(0);
}

export const FINDINGS: Record<Finding, string> = {
  better: 'Better',
  worse: 'Worse',
  unclear: 'No difference shown',
  observed: 'Not tested',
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

/** Why an observed difference is no finding. It follows "but" or the name of a variant. */
function reasonWithout({ ci_low: low }: Comparison, queryCount: number, subject: string): string {
  if (queryCount < 2) return `one query cannot show whether ${subject} would hold for others`;
  if (low === null) return 'there is no interval to judge it by';
  return `${subject} is the same for every query, so there is no interval to judge it by`;
}

/**
 * The result in words. It says "better" or "worse" only of a variant whose own interval excludes zero, and
 * it reads the same way whether the hybrid variants win or lose.
 */
export function verdictFor(variants: readonly MeasuredVariant[], queryCount: number): Verdict {
  const ranked = byQuality(variants);
  const [best] = ranked;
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
    const others = ranked.filter(({ label }) => !top.has(label));
    return { lead, rest: `${has}${othersText(others, queryCount, queries)}` };
  }
  const winners = ranked.filter(({ label }) => top.has(label));
  return {
    lead,
    rest:
      winners.length > 1
        ? `${has}. ${sharedLeadText(winners, baseline, queryCount, queries)}`
        : `${has}${singleLeadText(best, baseline, queryCount, queries)}`,
  };
}

/** What is known about the variants below a single mode that has the highest score. */
function othersText(
  others: readonly MeasuredVariant[],
  queryCount: number,
  queries: string,
): string {
  const having = (wanted: Finding) =>
    others.filter(({ comparison }) => comparison && findingOf(comparison, queryCount) === wanted);
  const worse = names(having('worse'));
  const unclear = names(having('unclear'));
  const observed = having('observed');

  if (observed.length > 0) {
    const sentences = worse ? [`${worse} did worse.`] : [];
    if (unclear) sentences.push(`For ${unclear}, these ${queries} do not show a difference.`);
    const [first] = observed;
    if (first?.comparison) {
      const reason = reasonWithout(first.comparison, queryCount, 'the difference');
      sentences.push(`For ${names(observed)}, ${reason}.`);
    }
    return `. ${sentences.join(' ')}`;
  }
  if (!worse && !unclear) return '.';
  if (!unclear) return `. These ${queries} show that ${worse} did worse.`;
  if (!worse) return `, but these ${queries} do not show a difference to ${unclear}.`;
  return `, and no other variant is shown to be better. ${worse} did worse. For ${unclear}, these ${queries} do not show a difference.`;
}

function singleLeadText(
  { comparison, latency }: MeasuredVariant,
  baseline: MeasuredVariant,
  queryCount: number,
  queries: string,
): string {
  if (!comparison) return '.';
  const single = `${baseline.label}, the best single mode`;
  const time = `Its p95 is ${milliseconds(latency.p95)} ms, against ${milliseconds(baseline.latency.p95)} ms for ${baseline.label}.`;
  const finding = findingOf(comparison, queryCount);
  if (finding === 'observed') {
    return `. The observed difference to ${single}, is ${signed(comparison.delta)}, but ${reasonWithout(comparison, queryCount, 'it')}. ${time}`;
  }
  const evidence = `The difference is ${signed(comparison.delta)}, with a 95% interval from ${intervalText(comparison)}.`;
  return finding === 'better'
    ? `, and is better than ${single}. ${evidence} ${time}`
    : `, but these ${queries} do not show that it is better than ${single}. ${evidence} ${time}`;
}

/** Several variants share the highest score. Each of them is judged by its own interval. */
function sharedLeadText(
  winners: readonly MeasuredVariant[],
  baseline: MeasuredVariant,
  queryCount: number,
  queries: string,
): string {
  let single = `${baseline.label}, the best single mode`;
  const sentences: string[] = [];
  const each = (wanted: Finding, say: (label: string, comparison: Comparison) => string) => {
    for (const { label, comparison } of winners) {
      if (!comparison || findingOf(comparison, queryCount) !== wanted) continue;
      sentences.push(say(label, comparison));
      single = baseline.label;
    }
  };
  each(
    'better',
    (label, comparison) =>
      `${label} is better than ${single}: the difference is ${signed(comparison.delta)}, with a 95% interval from ${intervalText(comparison)}.`,
  );
  const someBetter = sentences.length > 0;
  each('unclear', (label, comparison) =>
    someBetter
      ? `For ${label}, these ${queries} do not show that: its interval runs from ${intervalText(comparison)}.`
      : `These ${queries} do not show that ${label} is better than ${single}: the interval of the difference runs from ${intervalText(comparison)}.`,
  );
  each(
    'observed',
    (label, comparison) =>
      `The observed difference of ${label} to ${single}, is ${signed(comparison.delta)}, but ${reasonWithout(comparison, queryCount, 'it')}.`,
  );
  const times = winners.map(
    ({ label, latency }, index) =>
      `of ${label} ${index === 0 ? 'is ' : ''}${milliseconds(latency.p95)} ms`,
  );
  sentences.push(
    `The p95 ${list.format(times)}, against ${milliseconds(baseline.latency.p95)} ms for ${baseline.label}.`,
  );
  return sentences.join(' ');
}
