import { createContext, type Dispatch, type SetStateAction, use, useEffect, useState } from 'react';

/**
 * What a person typed and did not send. It is all that outlives a page whose session ended, because
 * everything else on the page came from the server.
 */
export class Drafts {
  private readonly open = new Map<string, unknown>();
  private kept = new Map<string, unknown>();

  /** Set aside what is in the fields now, before their page goes. */
  keep(): void {
    this.kept = new Map(this.open);
  }

  forget(): void {
    this.kept.clear();
  }

  keptFor(key: string): unknown {
    return this.kept.get(key);
  }

  write(key: string, value: unknown): void {
    this.open.set(key, value);
    // The field has it back, so it does not come up a second time.
    this.kept.delete(key);
  }

  drop(key: string): void {
    this.open.delete(key);
  }
}

export const DraftsContext = createContext(new Drafts());

/** State for something that is typed. `key` names the field and always goes with the same type. */
export function useDraft<Value>(
  key: string,
  initial: Value,
): [Value, Dispatch<SetStateAction<Value>>] {
  const drafts = use(DraftsContext);
  const [value, setValue] = useState(() => (drafts.keptFor(key) as Value | undefined) ?? initial);
  useEffect(() => {
    drafts.write(key, value);
    return () => {
      drafts.drop(key);
    };
  }, [drafts, key, value]);
  return [value, setValue];
}

/**
 * Whether the session ended before the server answered to something that was sent. It may have arrived or
 * not. `busy` is true while an answer is awaited.
 */
export function useInterrupted(key: string, busy: boolean): boolean {
  const drafts = use(DraftsContext);
  const [interrupted] = useState(() => drafts.keptFor(key) === true);
  useEffect(() => {
    drafts.write(key, busy);
    return () => {
      drafts.drop(key);
    };
  }, [drafts, key, busy]);
  return interrupted;
}
