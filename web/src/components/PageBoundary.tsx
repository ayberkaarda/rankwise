import { Component, type ReactNode } from 'react';

import { ErrorPanel } from './ErrorPanel';

/** Catches a page that cannot be drawn, above all one whose script file is gone after an update. */
export class PageBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="wrap page" id="results">
        <h1 className="vh">Rankwise</h1>
        <ErrorPanel
          title="This page did not load"
          message="Reload it to fetch the current version."
          code="page_error"
        >
          <button
            className="btn pri"
            type="button"
            onClick={() => {
              window.location.reload();
            }}
          >
            Reload
          </button>
        </ErrorPanel>
      </div>
    );
  }
}
