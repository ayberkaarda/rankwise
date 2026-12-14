import { useEffect, useState } from 'react';

import { fetchHealth, type Health } from './api';

type HealthState =
  { kind: 'loading' } | { kind: 'loaded'; health: Health } | { kind: 'failed'; message: string };

export function App() {
  const [state, setState] = useState<HealthState>({ kind: 'loading' });

  useEffect(() => {
    const controller = new AbortController();
    fetchHealth(controller.signal).then(
      (health) => {
        setState({ kind: 'loaded', health });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setState({
          kind: 'failed',
          message: error instanceof Error ? error.message : String(error),
        });
      },
    );
    return () => {
      controller.abort();
    };
  }, []);

  return (
    <main>
      <h1>Rankwise</h1>
      <h2>API health</h2>
      <HealthView state={state} />
    </main>
  );
}

function HealthView({ state }: { state: HealthState }) {
  if (state.kind === 'loading') return <p role="status">Checking the API...</p>;
  if (state.kind === 'failed') return <p role="alert">API unreachable: {state.message}</p>;

  const { status, database, embedder, version } = state.health;
  return (
    <dl>
      <dt>Status</dt>
      <dd>{status}</dd>
      <dt>Database</dt>
      <dd>{database}</dd>
      <dt>Embedding model</dt>
      <dd>{embedder}</dd>
      <dt>Version</dt>
      <dd>{version}</dd>
    </dl>
  );
}
