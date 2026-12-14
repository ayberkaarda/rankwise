const LONGEST_PAUSE_MS = 30_000;

/**
 * Call `step` now and then again after each pause for as long as it returns true. A step that throws is
 * tried again, with a pause that doubles every time so that a server in trouble is left in peace.
 * Returns a function that stops it and aborts the step that is running.
 */
export function poll(pauseMs: number, step: (signal: AbortSignal) => Promise<boolean>): () => void {
  const controller = new AbortController();
  const { signal } = controller;
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function run(pause: number) {
    let next: number | null;
    try {
      next = (await step(signal)) ? pauseMs : null;
    } catch {
      next = Math.min(pause * 2, LONGEST_PAUSE_MS);
    }
    if (next === null || signal.aborted) return;
    const wait = next;
    timer = setTimeout(() => void run(wait), wait);
  }

  void run(pauseMs);
  return () => {
    controller.abort();
    clearTimeout(timer);
  };
}
