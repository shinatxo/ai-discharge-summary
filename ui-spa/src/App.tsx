import { useCallback, useEffect, useRef, useState } from 'react';
import type { AuthUser } from 'aws-amplify/auth';

import { GenerateForm } from './components/GenerateForm';
import type { Accepted } from './components/GenerateForm';
import { JobStatus } from './components/JobStatus';
import type { Generation, ListState } from './components/JobStatus';
import { announceStarted, listenForStarted } from './review/newer';
import { M, fmt, localTime } from './review/text';
import { emptyDrafts } from './review/types';
import type { JobDrafts } from './review/types';

interface AppProps {
  signOut?: () => void;
  user?: AuthUser;
}

const STATE_WORD: Record<ListState, string> = {
  generating: M.screen.state_generating,
  ready: M.screen.state_ready,
  complete: M.screen.state_complete,
  failed: M.screen.state_failed,
  expired: M.screen.state_expired,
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
export function App({ signOut, user }: AppProps) {
  const [generations, setGenerations] = useState<Generation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [elsewhere, setElsewhere] = useState<{ job_id: string; started_at: number }[]>([]);
  const drafts = useRef(new Map<string, JobDrafts>());

  useEffect(() => listenForStarted((started) => setElsewhere((all) => [...all, started])), []);

  const accept = ({ jobId, label, notesSha }: Accepted) => {
    const startedAt = Date.now();
    drafts.current.set(jobId, emptyDrafts());
    setGenerations((all) => [...all, { jobId, label, notesSha, startedAt, state: 'generating' }]);
    setActiveId(jobId);
    announceStarted(jobId, startedAt);
  };

  const onState = useCallback((jobId: string, state: ListState) => {
    setGenerations((all) => all.map((g) => (g.jobId === jobId && g.state !== state ? { ...g, state } : g)));
  }, []);

  const active = generations.find((g) => g.jobId === activeId) ?? null;
  const draftsOf = (jobId: string): JobDrafts => {
    let mine = drafts.current.get(jobId);
    if (!mine) {
      mine = emptyDrafts();
      drafts.current.set(jobId, mine);
    }
    return mine;
  };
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
          <button className="signout" onClick={signOut}>Sign out</button>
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
                <button type="button" className="link" aria-current={g.jobId === activeId}
                  onClick={() => setActiveId(g.jobId)}>
                  {fmt(M.screen.session_row, { label: g.label, time: localTime(g.startedAt), state: STATE_WORD[g.state] })}
                </button>
              </li>
            ))}
          </ul>
          <p className="muted">{M.screen.session_note}</p>
        </nav>
      )}

      {active === null ? (
        <GenerateForm onJobAccepted={accept} />
      ) : (
        <JobStatus key={active.jobId} generation={active} drafts={draftsOf(active.jobId)} newerAt={newerAt}
          onState={onState} onReset={() => setActiveId(null)} />
      )}

      <footer className="footer">
        Slice 4b · async 202&nbsp;+&nbsp;poll · region eu-west-2 · single-region by ADR-003
      </footer>
    </div>
  );
}
