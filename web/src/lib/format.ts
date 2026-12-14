const integer = new Intl.NumberFormat('en-US');

export function formatCount(value: number): string {
  return integer.format(value);
}

export function plural(value: number, one: string, many = `${one}s`): string {
  return `${formatCount(value)} ${value === 1 ? one : many}`;
}

export function ordinal(value: number): string {
  const teen = value % 100 > 10 && value % 100 < 14;
  const suffix = teen ? 'th' : (['th', 'st', 'nd', 'rd'][value % 10] ?? 'th');
  return `${value}${suffix}`;
}

export function percent(share: number): string {
  return `${(Math.min(Math.max(share, 0), 1) * 100).toFixed(2)}%`;
}

/** A share from 0 to 1 for a label, with decimals only where a whole number would hide something. */
export function sharePercent(share: number): string {
  return `${Number((share * 100).toFixed(2))}%`;
}

const LANGUAGES: Record<string, string> = {
  python: 'Python',
  typescript: 'TypeScript',
  go: 'Go',
  java: 'Java',
  markdown: 'Markdown',
  text: 'Text',
  pdf: 'PDF',
};

export function languageName(lang: string): string {
  return LANGUAGES[lang] ?? lang;
}

const PROSE = new Set(['markdown', 'text', 'pdf']);

export function isProse(lang: string | null): boolean {
  return lang === null || PROSE.has(lang);
}

/** Languages by chunk count, with every kind of document counted as prose. */
export function languageList(languages: Record<string, number>): string {
  const totals = new Map<string, number>();
  for (const [lang, chunks] of Object.entries(languages)) {
    const name = isProse(lang) ? 'Prose' : languageName(lang);
    totals.set(name, (totals.get(name) ?? 0) + chunks);
  }
  return [...totals]
    .sort(([nameA, a], [nameB, b]) => b - a || nameA.localeCompare(nameB))
    .map(([name]) => name)
    .join(', ');
}

/** "Today, 10:42", "11 Dec, 09:02" or "11 Dec 2025, 09:02", in the reader's own time zone. */
export function formatWhen(iso: string, now = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const time = date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  if (date.toDateString() === now.toDateString()) return `Today, ${time}`;
  const month = date.toLocaleDateString('en-US', { month: 'short' });
  const year = date.getFullYear() === now.getFullYear() ? '' : ` ${date.getFullYear()}`;
  return `${date.getDate()} ${month}${year}, ${time}`;
}
