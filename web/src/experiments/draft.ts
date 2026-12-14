import type { NewExperiment } from '../api/client';

/** A row of the form. Numbers stay text until the form is sent, so that a half-typed one is kept. */
export interface VariantDraft {
  key: number;
  label: string;
  mode: 'keyword' | 'vector' | 'hybrid';
  fusion: 'rrf' | 'weighted';
  alpha: string;
  rrfK: string;
  candidates: string;
  efSearch: string;
}

export type NumberField = 'alpha' | 'rrfK' | 'candidates' | 'efSearch';

const DEFAULTS = {
  mode: 'hybrid',
  fusion: 'rrf',
  alpha: '0.5',
  rrfK: '60',
  candidates: '50',
  efSearch: '100',
} as const;

export const FIRST_VARIANTS: readonly VariantDraft[] = [
  { ...DEFAULTS, key: 1, label: 'Keyword', mode: 'keyword' },
  { ...DEFAULTS, key: 2, label: 'Vector', mode: 'vector' },
  { ...DEFAULTS, key: 3, label: 'Hybrid RRF' },
];

/** Settings that the chosen mode does not read are shown as "Not used" and sent as null. */
export function isUsed(field: NumberField | 'fusion', { mode, fusion }: VariantDraft): boolean {
  switch (field) {
    case 'candidates':
      return true;
    case 'efSearch':
      return mode !== 'keyword';
    case 'fusion':
      return mode === 'hybrid';
    case 'alpha':
      return mode === 'hybrid' && fusion === 'weighted';
    case 'rrfK':
      return mode === 'hybrid' && fusion === 'rrf';
  }
}

/** A copy of the last row, because an experiment is clearest when variants differ in one setting. */
export function nextVariant(variants: readonly VariantDraft[]): VariantDraft {
  const last = variants.at(-1) ?? { ...DEFAULTS, key: 0, label: 'Hybrid' };
  const base = last.label.trim().replace(/ copy( \d+)?$/, '') || 'Variant';
  const taken = new Set(variants.map(({ label }) => label.trim()));
  let label = `${base} copy`;
  for (let number = 2; taken.has(label); number += 1) label = `${base} copy ${number}`;
  return { ...last, key: Math.max(0, ...variants.map(({ key }) => key)) + 1, label };
}

function wholeNumber(text: string, low: number, high: number): boolean {
  return /^\d+$/.test(text.trim()) && Number(text) >= low && Number(text) <= high;
}

/** What is wrong with each field, by the id of its input. Empty when the form can be sent. */
export function problemsOf(name: string, variants: readonly VariantDraft[]): Map<string, string> {
  const problems = new Map<string, string>();
  if (!name.trim()) problems.set('name', 'Give the experiment a name.');
  const labels = variants.map(({ label }) => label.trim());

  for (const variant of variants) {
    const { key, label, alpha, rrfK, candidates, efSearch } = variant;
    const id = (field: string) => `${field}-${key}`;
    if (!label.trim()) problems.set(id('label'), 'Give the variant a label.');
    else if (labels.filter((other) => other === label.trim()).length > 1) {
      problems.set(id('label'), 'Another variant has this label.');
    }
    if (isUsed('alpha', variant)) {
      const value = Number(alpha);
      if (!alpha.trim() || !(value >= 0 && value <= 1)) {
        problems.set(id('alpha'), 'Enter a number from 0 to 1.');
      }
    }
    if (isUsed('rrfK', variant) && !wholeNumber(rrfK, 1, 10_000)) {
      problems.set(id('rrfK'), 'Enter a whole number from 1.');
    }
    // The metrics read the first 10 results, so fewer candidates would only cut them off.
    if (!wholeNumber(candidates, 10, 1000)) {
      problems.set(id('candidates'), 'Enter a whole number from 10 to 1000.');
    }
    if (isUsed('efSearch', variant)) {
      if (!wholeNumber(efSearch, 1, 1000)) {
        problems.set(id('efSearch'), 'Enter a whole number up to 1000.');
      } else if (Number(efSearch) < Number(candidates)) {
        problems.set(id('efSearch'), 'Must not be smaller than candidates.');
      }
    }
  }
  return problems;
}

export function toVariants(variants: readonly VariantDraft[]): NewExperiment['variants'] {
  return variants.map((variant) => {
    const number = (field: NumberField) => (isUsed(field, variant) ? Number(variant[field]) : null);
    return {
      label: variant.label.trim(),
      mode: variant.mode,
      fusion: isUsed('fusion', variant) ? variant.fusion : null,
      alpha: number('alpha'),
      rrf_k: number('rrfK'),
      candidates: number('candidates'),
      ef_search: number('efSearch'),
    };
  });
}
