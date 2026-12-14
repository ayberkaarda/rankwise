type Status = 'ok' | 'error';

export interface Health {
  status: Status;
  database: Status;
  embedder: Status;
  version: string;
}

function isHealth(body: unknown): body is Health {
  return (
    typeof body === 'object' &&
    body !== null &&
    'status' in body &&
    'database' in body &&
    'embedder' in body &&
    'version' in body
  );
}

/** A degraded API answers 503 with a health body, so only a missing body counts as a failure. */
export async function fetchHealth(signal: AbortSignal): Promise<Health> {
  const response = await fetch('/api/health', { signal });
  const body: unknown = await response.json().catch(() => null);
  if (!isHealth(body)) throw new Error(`API answered with HTTP ${String(response.status)}`);
  return body;
}
