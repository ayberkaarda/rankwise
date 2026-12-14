import { lazy, Suspense } from 'react';
import { Link, Route, Switch } from 'wouter';

import { PageBoundary } from './components/PageBoundary';
import { Shell } from './components/Shell';
import { SearchPage } from './search/SearchPage';

const SourcesPage = lazy(() =>
  import('./sources/SourcesPage').then((module) => ({ default: module.SourcesPage })),
);

export function App() {
  return (
    <Shell>
      <PageBoundary>
        <Suspense fallback={null}>
          <Switch>
            <Route path="/" component={SearchPage} />
            <Route path="/sources" component={SourcesPage} />
            <Route component={NotFound} />
          </Switch>
        </Suspense>
      </PageBoundary>
    </Shell>
  );
}

function NotFound() {
  return (
    <div className="wrap page" id="results">
      <div className="say">
        <h1>There is no page here</h1>
        <p>The address may be mistyped, or the page was moved.</p>
        <div className="buttons">
          <Link className="btn pri" href="/">
            Go to search
          </Link>
        </div>
      </div>
    </div>
  );
}
