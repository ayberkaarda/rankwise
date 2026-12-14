const MOVE_MS = 240;
const FADE_MS = 120;
const EASE = 'cubic-bezier(0.2, 0, 0, 1)';

interface Snapshot {
  tops: Map<string, number>;
  /** Copies of the visible results, to fade out those that the next ranking leaves out. */
  copies: Map<string, { node: HTMLElement; top: number }>;
}

/**
 * Slides results from their old place to the new one when the order changes. `capture` runs right before
 * React updates the list and `play` right after. Captured positions include a slide that is still
 * running, so a quick second change continues from where things are on screen.
 */
export class RerankMotion {
  private list: HTMLElement | null = null;
  private ghosts: HTMLElement | null = null;
  private before: Snapshot | null = null;

  attach(list: HTMLElement | null, ghosts: HTMLElement | null): void {
    this.list = list;
    this.ghosts = ghosts;
    this.before = null;
  }

  readonly capture = (): void => {
    if (!this.list || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const origin = this.list.getBoundingClientRect().top;
    const snapshot: Snapshot = { tops: new Map(), copies: new Map() };
    for (const [key, item] of this.items()) {
      const box = item.getBoundingClientRect();
      snapshot.tops.set(key, box.top - origin);
      if (box.bottom > 0 && box.top < window.innerHeight) {
        const node = item.cloneNode(true) as HTMLElement;
        for (const named of [node, ...node.querySelectorAll('[id]')]) named.removeAttribute('id');
        snapshot.copies.set(key, { node, top: box.top - origin });
      }
    }
    this.before = snapshot;
  };

  play(animate: boolean): void {
    const { list, ghosts, before } = this;
    this.before = null;
    if (!list || !ghosts || !before) return;

    const items = this.items();
    for (const [, item] of items) for (const running of item.getAnimations()) running.cancel();
    if (!animate) return;

    const origin = list.getBoundingClientRect().top;
    // Every position is read before the first animation starts, so the browser lays out once.
    const moves = items.map(([key, item]) => {
      const from = before.tops.get(key);
      const distance =
        from === undefined ? null : from - (item.getBoundingClientRect().top - origin);
      return { key, item, distance };
    });
    for (const { key, item, distance } of moves) {
      before.copies.delete(key);
      if (distance === null) {
        item.animate({ opacity: [0, 1] }, { duration: FADE_MS });
      } else if (Math.abs(distance) >= 1) {
        item.animate(
          { transform: [`translateY(${distance}px)`, 'none'] },
          { duration: MOVE_MS, easing: EASE },
        );
      }
    }
    for (const { node, top } of before.copies.values()) {
      node.style.top = `${top}px`;
      ghosts.append(node);
      const fade = node.animate({ opacity: [1, 0] }, { duration: FADE_MS });
      fade.addEventListener('finish', () => {
        node.remove();
      });
    }
  }

  private items(): [string, HTMLElement][] {
    const children = this.list ? [...this.list.children] : [];
    return children.flatMap((child): [string, HTMLElement][] =>
      child instanceof HTMLElement && child.dataset.key !== undefined
        ? [[child.dataset.key, child]]
        : [],
    );
  }
}
