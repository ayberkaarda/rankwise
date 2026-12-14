import { createContext } from 'react';

/** Tells the gate that the session was closed on purpose. Without a gate there is nothing to tell. */
export const SignedOutContext = createContext<() => void>(() => undefined);
