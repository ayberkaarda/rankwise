import { useEffect, useRef, useState } from 'react';

import type { Source } from '../api/schemas';
import { FoldButton } from '../components/FoldButton';
import { Icon } from '../components/Icon';
import { Mark } from '../components/Mark';
import { Segmented } from '../components/Segmented';
import { useDraft } from '../session/drafts';
import { BalanceSlider } from './BalanceSlider';
import { RESULT_COUNTS, type SearchParams } from './params';
import type { Gesture } from './useSearchResults';

interface SearchControlsProps {
  params: SearchParams;
  sources: readonly Source[];
  onChange: (change: Partial<SearchParams>, gesture?: Gesture) => void;
}

export function SearchControls({ params, sources, onChange }: SearchControlsProps) {
  const { q, mode, fusion, alpha, source, k } = params;
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useDraft(`query after ${q}`, q);
  const [shownQuery, setShownQuery] = useState(q);
  const [open, setOpen] = useState(fusion === 'weighted');

  // The address changed from outside: the back button, or a suggested query.
  if (q !== shownQuery) {
    setShownQuery(q);
    setText(q);
  }

  useEffect(() => {
    if (input.current?.value === '') input.current.focus();
  }, []);

  /** After the first search, a changed setting also takes the text as it now stands in the box. */
  function set(change: Partial<SearchParams>, gesture?: Gesture) {
    const typed = text === q ? q : text.trim();
    onChange({ ...change, q: q && (typed || q) }, gesture);
  }

  const hybrid = mode === 'hybrid';
  const chosen = sources.find(({ id }) => id === source);
  const sourceName = chosen?.name ?? 'Unknown source';
  const summary = [
    hybrid && (fusion === 'rrf' ? 'RRF' : 'Weighted'),
    source === null ? (hybrid ? 'all sources' : 'All sources') : sourceName,
  ];

  return (
    <form
      className="ask"
      role="search"
      onSubmit={(event) => {
        event.preventDefault();
        if (text.trim()) onChange({ q: text.trim() });
        else input.current?.focus();
      }}
    >
      <div className="wrap">
        <div className="query">
          <div className="box">
            <Icon name="search" />
            <label className="vh" htmlFor="q">
              Search query
            </label>
            <input
              ref={input}
              className="input"
              id="q"
              type="text"
              enterKeyHint="search"
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              placeholder="Search by name or by meaning"
              value={text}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          </div>
          <button className="btn pri" type="submit">
            Search
          </button>
        </div>
        <div className="controls">
          <Segmented
            name="mode"
            legend="Search by"
            value={mode}
            options={[
              { value: 'keyword', label: 'Keyword', mark: <Mark of="keyword" /> },
              { value: 'vector', label: 'Vector', mark: <Mark of="vector" /> },
              { value: 'hybrid', label: 'Hybrid', mark: <Mark of="hybrid" /> },
            ]}
            onChange={(value) => {
              set({ mode: value });
            }}
          />
          <FoldButton
            label="Settings"
            summary={summary.filter(Boolean).join(', ')}
            open={open}
            controls="settings"
            onToggle={() => {
              setOpen(!open);
            }}
          />
          <div className={open ? 'more open' : 'more'} id="settings">
            {hybrid && (
              <Segmented
                name="fusion"
                legend="Combine ranks with"
                value={fusion}
                options={[
                  { value: 'rrf', label: 'RRF' },
                  { value: 'weighted', label: 'Weighted' },
                ]}
                onChange={(value) => {
                  set({ fusion: value });
                }}
              />
            )}
            {hybrid && fusion === 'weighted' && (
              <BalanceSlider
                alpha={alpha}
                onChange={(value, gesture) => {
                  set({ alpha: value }, gesture);
                }}
              />
            )}
            <div className="field source">
              <label className="label" htmlFor="source">
                Source
              </label>
              <select
                className="select"
                id="source"
                value={source ?? ''}
                onChange={(event) => {
                  set({ source: event.target.value || null });
                }}
              >
                <option value="">All sources</option>
                {source !== null && !chosen && <option value={source}>{sourceName}</option>}
                {sources.map(({ id, name }) => (
                  <option key={id} value={id}>
                    {name}
                  </option>
                ))}
              </select>
            </div>
            <div className="field count">
              <label className="label" htmlFor="count">
                Results
              </label>
              <select
                className="select"
                id="count"
                value={k}
                onChange={(event) => {
                  set({ k: Number(event.target.value) });
                }}
              >
                {RESULT_COUNTS.map((count) => (
                  <option key={count} value={count}>
                    {count}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      </div>
    </form>
  );
}
