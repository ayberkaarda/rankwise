export type MarkKind = 'keyword' | 'vector' | 'hybrid' | 'none' | 'other' | 'tie';

/** The sign of a retriever. Shape and colour always travel together, so colour never works alone. */
export function Mark({ of }: { of: MarkKind }) {
  return <span className={`mark mark-${of}`} aria-hidden="true" />;
}
