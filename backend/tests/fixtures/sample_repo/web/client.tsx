// Detached comment.

/** Options of a client. */
export interface Options {
  retries: number;
  /** Called after an error. */
  onError(error: Error): void;
}

export type Alias = string;

export enum Mode {
  Fast = "fast",
}

export const DEFAULTS = { retries: 3 };

/** Waits for a while. */
export const wait = async (ms: number): Promise<void> => {
  const inner = () => ms;
  inner();
};

@sealed
export abstract class Client<T> implements Options {
  retries = 1;

  constructor(private readonly url: string) {}

  get address(): string {
    return this.url;
  }

  send(body: string): void;
  send(body: string, mode: Mode): void;
  send(body: string, mode?: Mode): void {}

  onError = (error: Error) => {};

  protected abstract close(): void;
}

export default function App() {
  return <div>{DEFAULTS.retries}</div>;
}
