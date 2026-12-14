import { useSyncExternalStore } from 'react';

export type Theme = 'dark' | 'light';

// public/theme.js reads the same key and sets the attribute before the first paint.
const STORAGE_KEY = 'rankwise-theme';

function readChoice(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY);
  } catch {
    return null;
  }
}

// The attribute on <html> is the one place that holds the theme, so every header shows the same one.
function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
}

const listeners = new Set<() => void>();

function setTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  const query = window.matchMedia('(prefers-color-scheme: light)');
  const follow = () => {
    if (readChoice() === null) setTheme(query.matches ? 'light' : 'dark');
  };
  query.addEventListener('change', follow);
  return () => {
    listeners.delete(listener);
    query.removeEventListener('change', follow);
  };
}

function toggleTheme(): void {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  setTheme(next);
  try {
    localStorage.setItem(STORAGE_KEY, next);
  } catch {
    // Storage can be blocked. The choice then lasts until the page is closed.
  }
}

export function useTheme(): [Theme, () => void] {
  return [useSyncExternalStore(subscribe, currentTheme), toggleTheme];
}
