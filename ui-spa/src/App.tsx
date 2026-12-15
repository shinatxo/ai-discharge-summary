import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import type { AuthUser } from 'aws-amplify/auth';

import { GenerateForm } from './components/GenerateForm';
import type { Accepted } from './components/GenerateForm';
import { JobStatus } from './components/JobStatus';
import type { Generation, ListState } from './components/JobStatus';
import { announceStarted, listenForStarted } from './review/newer';
import { M, fmt, localTime } from './review/text';
import { emptyDrafts } from './review/types';
import type { JobDrafts } from './review/types';
import { SessionBoundary, useSession } from './session';

interface AppProps {
  signOut?: () => void;
  user?: AuthUser;
}

export function App({ signOut, user }: AppProps) {
  if (!user?.userId || /\s/.test(user.userId)) return <p className="error-box" role="alert">{M.screen.session_changed}</p>;
  return (
    <SessionBoundary key={user.userId} subject={user.userId}>
      <Workspace user={user} signOut={signOut} />
    </SessionBoundary>
  );
}

const STATE_WORD: Record<ListState, string> = {
  generating: M.screen.state_generating,
  checking: M.screen.state_checking,
  ready: M.screen.state_ready,
  complete: M.screen.state_complete,
  failed: M.screen.state_failed,
  expired: M.screen.state_expired,
  not_shown: M.screen.state_not_shown,
};

/**
 * The shell: the list of this tab's generations, and either the notes form or one
 * generation.
 *
 * WHAT IS HELD, AND WHERE (HAZ-15; ADR-013 decision 13). The list lives in React state:
 * it belongs to this tab and a reload clears it. For each generation it holds the job id,
 * the patient label the clinician typed, and the HASH of the notes that were sent, never
 * the notes. Nothing here is written to storage, a URL or the page title, and the label
 * is in no request. Other tabs are told a job id and a start time, nothing else.
 *
 * EDITOR STATE IS KEYED BY JOB ID (CSO ruling a5). What the clinician has typed and not
 * sent is kept per generation, and the generation's panel is keyed by its job id, so one
 * generation's unsent text, edit or attestation tick is never shown or sent under another.
 */
function Workspace({ signOut, user }: AppProps) {
  const session = useSession();
  const [generations, setGenerations] = useState<Generation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [elsewhere, setElsewhere] = useState<{ job_id: string; started_at: number }[]>([]);
  // True while POST /generate is in flight. The list cannot be used then, so that request
  // cannot be superseded by a switch (Codex round 1, finding 7).
  const [starting, setStarting] = useState(false);
  const drafts = useRef(new Map<string, JobDrafts>());
  const known = useRef(new Set<string>());

  useEffect(() => listenForStarted((started) => setElsewhere((all) => [...all, started])), []);

  const accept = ({ jobId, label, notesSha, startedAt }: Accepted) => {
    // A job id is never added twice: the second row would open the first generation under
    // another label (finding 5). The form has already refused it; this is the same rule here.
    if (known.current.has(jobId)) return;
    known.current.add(jobId);
    drafts.current.set(jobId, emptyDrafts());
    // The list is in the order the generations were STARTED: only one request can be in
    // flight (the list cannot be used meanwhile), so the order answered is the order started.
    // `startedAt` is when the clinician pressed Generate, not when the answer came.
    setGenerations((all) => [...all, { jobId, label, notesSha, startedAt, state: 'generating' }]);
    setActiveId(jobId);
    announceStarted(jobId, startedAt);
  };

  const onState = useCallback((jobId: string, state: ListState, expiresAt?: number) => {
    if (state === 'expired') {
      // Drop the contents even for an outstanding callback holding this object.
      const held = drafts.current.get(jobId);
      if (held) {
        delete held.advice;
        delete held.medicines;
        Object.assign(held, emptyDrafts());
        drafts.current.delete(jobId);
      }
    }
    setGenerations((all) => all.map((g) => {
      if (g.jobId !== jobId || g.state === 'expired') return g;
      if (state === 'expired') return { ...g, label: '', notesSha: null, state };
      const end = expiresAt === undefined ? g.expiresAt : Math.min(g.expiresAt ?? Infinity, expiresAt);
      return { ...g, state, expiresAt: end };
    }));
  }, []);

  // Expiry belongs to a job, including while another job or the form is
  // open. Recheck against wall time when background timers may have slept.
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = () => {
      clearTimeout(timer);
      const now = Date.now();
      let next = Infinity;
      for (const g of generations) {
        if (g.state === 'expired' || g.expiresAt === undefined) continue;
        if (now >= g.expiresAt) onState(g.jobId, 'expired');
        else next = Math.min(next, g.expiresAt);
      }
      if (Number.isFinite(next)) timer = setTimeout(check, Math.min(next - now, 2_147_483_647));
    };
    // Remove stale content before the session check can reveal a restored tab.
    const resume = () => flushSync(check);
    check();
    window.addEventListener('focus', resume);
    window.addEventListener('pageshow', resume);
    document.addEventListener('visibilitychange', resume);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('focus', resume);
      window.removeEventListener('pageshow', resume);
      document.removeEventListener('visibilitychange', resume);
    };
  }, [generations, onState]);

  const active = generations.find((g) => g.jobId === activeId) ?? null;
  // A newer generation, in this tab or another tab of this browser.
  const newerAt = active
    ? [...generations.filter((g) => g.jobId !== active.jobId).map((g) => g.startedAt),
       ...elsewhere.filter((e) => e.job_id !== active.jobId).map((e) => e.started_at)]
      .filter((t) => t > active.startedAt)
      .reduce<number | null>((latest, t) => (latest === null || t > latest ? t : latest), null)
    : null;

  return (
    <div className="page">
      <header className="topbar">
        <h1>AI Discharge Summary Assistant</h1>
        <div className="topbar-meta">
          <span className="who">{user?.signInDetails?.loginId ?? user?.username}</span>
          <button className="signout" onClick={() => { session.signedOut(); signOut?.(); }}>Sign out</button>
        </div>
      </header>

      <p className="banner">
        <strong>Portfolio demo — not a medical device.</strong> Use only synthetic
        data. Every output is a draft requiring clinician review and sign-off.
      </p>

      {generations.length > 0 && (
        <nav className="card session" aria-label={M.screen.session_heading}>
          <h2>{M.screen.session_heading}</h2>
          <ul>
            {generations.map((g) => (
              <li key={g.jobId}>
                <button type="button" className="link" aria-current={g.jobId === activeId} disabled={starting}
                  onClick={() => setActiveId(g.jobId)}>
                  {g.state === 'expired' ? fmt(M.screen.expired_row, { time: localTime(g.startedAt) })
                    : fmt(M.screen.session_row, { label: g.label, time: localTime(g.startedAt), state: STATE_WORD[g.state] })}
                </button>
              </li>
            ))}
          </ul>
          <p className="muted">{M.screen.session_note}</p>
        </nav>
      )}

      {active === null ? (
        <GenerateForm isKnown={(jobId) => known.current.has(jobId)} onBusy={setStarting} onJobAccepted={accept} />
      ) : (
        <JobStatus key={active.jobId} generation={active} drafts={drafts.current.get(active.jobId) ?? emptyDrafts()} newerAt={newerAt}
          onState={onState} onReset={() => setActiveId(null)} />
      )}
    </div>
  );
}
