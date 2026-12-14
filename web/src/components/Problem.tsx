import { Icon } from './Icon';

/** What is wrong with one field. Link it with `aria-describedby`. */
export function Problem({ id, message }: { id: string; message: string | null }) {
  if (!message) return null;
  return (
    <p className="problem" id={id} role="alert">
      <Icon name="failed" />
      {message}
    </p>
  );
}
