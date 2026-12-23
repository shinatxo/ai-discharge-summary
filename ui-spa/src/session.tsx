import { fetchAuthSession } from 'aws-amplify/auth';
import { Hub } from 'aws-amplify/utils';
import { createContext, useContext, useLayoutEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { authUserStorageKey } from './amplify-config';
import { before } from './deadline';
import { M } from './review/text';

interface Grant {
  authorization: string;
  current: () => boolean;
}

export interface Session {
  authorize: () => Promise<Grant | null>;
  signedOut: () => void;
}

const CurrentSession = createContext<Session | null>(null);

export function useSession(): Session {
  const session = useContext(CurrentSession);
  if (!session) throw new Error('Missing session boundary');
  return session;
}

/**
 * Authenticator's userId and the ID token's sub must agree at both ends of a
 * request and immediately before a local release. Amplify can refresh a token or
 * see a different sign-in from another tab while a request is in flight.
 *
 * Each keyed workspace owns its guard. Ending it invalidates outstanding grants
 * synchronously, unmounts all patient state and leaves any new sign-in alone.
 */
function makeGuard(subject: string, close: (message: string) => void) {
  let mounted = false;
  let ended = false;
  let revision = 0;
  const active = () => mounted && !ended;
  const stop = (message: string) => {
    if (!active()) return;
    ended = true;
    close(message);
  };
  const changed = () => stop(M.screen.session_changed);
  const signedOut = () => stop(M.review.by_status['401'].unauthenticated.text);

  const authorize = async (): Promise<Grant | null> => {
    const deadline = Date.now() + 15_000;
    // A focus/storage event can overtake an auth read. Re-read only the session,
    // never a clinical request, if the earlier check has been superseded.
    while (active()) {
      const at = revision;
      try {
        const token = (await before(deadline, () => fetchAuthSession())).tokens?.idToken;
        if (!active()) return null;
        if (at !== revision) continue;
        const expires = token?.payload.exp;
        if (token?.payload.sub === subject && typeof expires === 'number' && expires * 1000 > Date.now()) {
          const jwt = token.toString();
          if (jwt) return {
            authorization: `Bearer ${jwt}`,
            current: () => active() && at === revision && expires * 1000 > Date.now(),
          };
        }
      } catch {
        // No session, or a refresh that could not be verified. Never display the SDK error.
      }
      changed();
      return null;
    }
    return null;
  };

  const mount = (host: HTMLDivElement) => {
    mounted = true;
    const suspend = () => {
      revision += 1;
      host.hidden = true;
    };
    const recheck = () => {
      suspend();
      void authorize().then((grant) => {
        if (grant?.current() && !document.hidden) host.hidden = false;
      });
    };
    const visibility = () => document.hidden ? suspend() : recheck();
    const storage = (event: StorageEvent) => {
      if (event.key === null || event.key === authUserStorageKey) changed();
      else recheck();
    };
    const unlisten = Hub.listen('auth', ({ payload }) => {
      if (payload.event === 'signedOut') signedOut();
      if (payload.event === 'tokenRefresh_failure' ||
          (payload.event === 'signedIn' && payload.data.userId !== subject)) changed();
    });
    window.addEventListener('storage', storage);
    window.addEventListener('focus', recheck);
    window.addEventListener('pagehide', suspend);
    window.addEventListener('pageshow', recheck);
    document.addEventListener('visibilitychange', visibility);
    return () => {
      mounted = false;
      revision += 1;
      unlisten();
      window.removeEventListener('storage', storage);
      window.removeEventListener('focus', recheck);
      window.removeEventListener('pagehide', suspend);
      window.removeEventListener('pageshow', recheck);
      document.removeEventListener('visibilitychange', visibility);
    };
  };
  return { authorize, signedOut, mount };
}

export function SessionBoundary({ subject, children }: { subject: string; children: ReactNode }) {
  const host = useRef<HTMLDivElement>(null);
  const [closed, setClosed] = useState<string | null>(null);
  const [session] = useState(() => makeGuard(subject, (message) => {
    if (host.current) host.current.hidden = true;
    setClosed(message);
  }));
  useLayoutEffect(() => {
    if (host.current) return session.mount(host.current);
  }, [session, closed]);
  if (closed) return <p className="error-box" role="alert">{closed}</p>;
  return (
    <CurrentSession.Provider value={session}>
      <div ref={host}>{children}</div>
    </CurrentSession.Provider>
  );
}
