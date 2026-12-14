import { lazy, Suspense } from 'react';
import { Link, Route, Switch, useLocation } from 'wouter';

import { PageBoundary } from './components/PageBoundary';
import { Shell } from './components/Shell';
import { SearchPage } from './search/SearchPage';
import { SessionGate } from './session/SessionGate';

const ExperimentsPage = lazy(() =>
  import('./experiments/ExperimentsPage').then((module) => ({ default: module.ExperimentsPage })),
);
const NewExperimentPage = lazy(() =>
  import('./experiments/NewExperimentPage').then((module) => ({
    default: module.NewExperimentPage,
  })),
);
const ExperimentPage = lazy(() =>
  import('./experiments/ExperimentPage').then((module) => ({ default: module.ExperimentPage })),
);
const SourcesPage = lazy(() =>
  import('./sources/SourcesPage').then((module) => ({ default: module.SourcesPage })),
);

export function App() {
  return (
    <SessionGate>
      <Pages />
    </SessionGate>
  );
}

/** The app behind the sign-in page. */
export function Pages() {
  const [path] = useLocation();
  return (
    <Shell>
      {/* The key gives the next page a fresh start after one that could not be drawn. */}
      <PageBoundary key={path}>
        <Suspense fallback={null}>
          <Switch>
            <Route path="/" component={SearchPage} />
            <Route path="/experiments" component={ExperimentsPage} />
            <Route path="/experiments/new" component={NewExperimentPage} />
            <Route path="/experiments/:id">{({ id }) => <ExperimentPage key={id} id={id} />}</Route>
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
