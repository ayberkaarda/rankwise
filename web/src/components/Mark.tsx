/** The sign of a retriever. Shape and colour always travel together, so colour never works alone. */
export function Mark({ of }: { of: 'keyword' | 'vector' | 'hybrid' | 'none' }) {
  return <span className={`mark mark-${of}`} aria-hidden="true" />;
}
