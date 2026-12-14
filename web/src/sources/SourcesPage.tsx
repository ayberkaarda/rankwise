import '../styles/data.css';
import '../styles/sources.css';

import { useEffect } from 'react';

import { addRepository } from '../api/client';
import { ErrorPanel } from '../components/ErrorPanel';
import { useDelayed } from '../lib/useDelayed';
import { AddSource } from './AddSource';
import { IngestPanel } from './IngestPanel';
import { SourceTable, TableHead } from './SourceTable';
import { useSources } from './useSources';

export function SourcesPage() {
  const { sources, details, error, news, announce, reload, loadDetails } = useSources();
  const slow = useDelayed(sources === null && error === null);

  useEffect(() => {
    document.title = 'Sources - Rankwise';
  }, []);

  const running = sources?.filter(({ status }) => status === 'running') ?? [];
  const others = sources?.filter(({ status }) => status !== 'running') ?? [];

  return (
    <div className="wrap page sources" id="results" tabIndex={-1}>
      <div className="two">
        <section aria-labelledby="sources-title">
          <h1 id="sources-title">Sources</h1>
          <p className="lede">
            Code is split into functions, methods and classes. Documents are split by heading.
          </p>
          <p className="only-narrow">
            <a className="btn" href="#add">
              Add a source
            </a>
          </p>
          {/* Every event goes through this one region, and the key makes a repeated text new again. */}
          <div className="vh" role="status">
            <p key={news.id}>{news.text}</p>
          </div>
          {error && (
            <ErrorPanel title="Sources did not load" message={error.message} code={error.code}>
              <button className="btn pri" type="button" onClick={() => void reload()}>
                Try again
              </button>
            </ErrorPanel>
          )}
          {running.map((source) => (
            <IngestPanel key={source.id} source={source} progress={details[source.id]} />
          ))}
          {others.length > 0 && (
            <SourceTable
              sources={others}
              details={details}
              onOpen={loadDetails}
              onRetry={async ({ uri }) => {
                await addRepository(uri);
                await reload();
              }}
            />
          )}
          {sources?.length === 0 && (
            <div className="say">
              <h2 className="title-16">No sources yet</h2>
              <p>
                Add a Git repository or a document. Indexing runs in the background, and you can
                search a source as soon as it is ready.
              </p>
            </div>
          )}
          {slow && <LoadingTable />}
        </section>
        <aside className="rail" aria-label="Add a source">
          <AddSource
            onAdded={(name) => {
              announce(`${name} was added. Indexing starts soon.`);
              void reload();
            }}
          />
        </aside>
      </div>
    </div>
  );
}

/** The real table head with blank rows, so nothing jumps when the list arrives. */
function LoadingTable() {
  return (
    <>
      <p className="vh" role="status">
        Loading sources
      </p>
      <table className="table loading" aria-hidden="true">
        <TableHead />
        <tbody>
          {[72, 64, 70].map((width) => (
            <tr key={width}>
              <td colSpan={5}>
                <span style={{ width: `${width}%` }} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
