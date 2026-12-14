import { navigate, useSearch } from 'wouter/use-browser-location';

export type Order = 'loses' | 'wins' | 'missed';

/** What the reader chose on the page of an experiment. It lives in the address, so Back brings it back. */
export interface View {
  /** Labels of the compared variants. Null for the pair that the page starts with. */
  compare: string | null;
  with: string | null;
  first: Order;
  /** A kind of query, or empty for all of them. */
  kind: string;
  all: boolean;
}

export function parseView(search: string): View {
  const query = new URLSearchParams(search);
  const first = query.get('first');
  return {
    compare: query.get('compare'),
    with: query.get('with'),
    first: first === 'wins' || first === 'missed' ? first : 'loses',
    kind: query.get('kind') ?? '',
    all: query.has('all'),
  };
}

export function viewSearch(view: View): string {
  const query = new URLSearchParams();
  if (view.compare !== null) query.set('compare', view.compare);
  if (view.with !== null) query.set('with', view.with);
  if (view.first !== 'loses') query.set('first', view.first);
  if (view.kind) query.set('kind', view.kind);
  if (view.all) query.set('all', '1');
  const text = query.toString();
  return text ? `?${text}` : '';
}

export function useView(): [View, (change: Partial<View>) => void] {
  const view = parseView(useSearch());
  return [
    view,
    (change) => {
      const search = viewSearch({ ...view, ...change });
      // A choice on the page is no step in the history. Back leaves the page.
      navigate(`${window.location.pathname}${search}`, { replace: true });
    },
  ];
}

interface Place {
  link: string;
  top: number;
}

function placeIn(state: unknown): Place | null {
  if (typeof state !== 'object' || state === null || !('place' in state)) return null;
  const { place } = state;
  const valid =
    typeof place === 'object' &&
    place !== null &&
    'link' in place &&
    typeof place.link === 'string' &&
    'top' in place &&
    typeof place.top === 'number';
  return valid ? (place as Place) : null;
}

/** Note in the history entry which link is being followed and how far the page is scrolled. */
export function rememberPlace(link: string): void {
  const place: Place = { link, top: window.scrollY };
  window.history.replaceState({ place }, '');
}

/** After Back: focus the link that was followed and scroll to where the page was. Works once. */
export function returnToPlace(page: HTMLElement | null): void {
  const place = placeIn(window.history.state);
  if (!page || !place) return;
  window.history.replaceState(null, '');
  const links = page.querySelectorAll<HTMLElement>('[data-place]');
  [...links].find(({ dataset }) => dataset.place === place.link)?.focus({ preventScroll: true });
  window.scrollTo(0, place.top);
}
