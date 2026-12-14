import { use, useState } from 'react';

import { signOut, toApiError } from '../api/client';
import { SignedOutContext } from './context';

/** Close the session. `failed` says that the server could not be told, so the session still exists. */
export function useSignOut() {
  const onSignedOut = use(SignedOutContext);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function leave() {
    if (busy) return;
    setBusy(true);
    setFailed(false);
    try {
      await signOut();
      onSignedOut();
    } catch (reason) {
      // Only the server can remove the cookie. A session that is over already is as good as closed.
      if (toApiError(reason).status === 401) onSignedOut();
      else setFailed(true);
    }
    setBusy(false);
  }

  return { busy, failed, leave: () => void leave() };
}
