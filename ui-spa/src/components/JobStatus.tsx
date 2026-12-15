import { useEffect, useRef, useState } from 'react';

import { getStatus } from '../api';
import { useSession } from '../session';
import { checkNotesHash } from '../review/notesHash';
import { ReviewScreen } from '../review/ReviewScreen';
import { M, fmt, statusMessage } from '../review/text';
import type { JobDrafts } from '../review/types';

/** A withheld review or unknown status is not evidence of a failed generation. */
export type ListState = 'generating' | 'checking' | 'ready' | 'complete' | 'failed' | 'expired' | 'not_shown';

export interface Generation {
  jobId: string;
  label: string;
  /** The hash this browser computed for the notes it sent; null if it could not. */
  notesSha: string | null;
  startedAt: number;
  /** Earliest expiry this tab has seen in a valid review, in milliseconds. */
  expiresAt?: number;
  state: ListState;
}

interface Props {
  generation: Generation;
  drafts: JobDrafts;
  newerAt: number | null;
  onState: (jobId: string, state: ListState, expiresAt?: number) => void;
  onReset: () => void;
}

type Phase =
  | { kind: 'pending' }
  | { kind: 'review' }
  | { kind: 'failed'; errorCode: string | null }
  | { kind: 'message'; text: string; retry?: boolean };

/**
 * One generation: polls GET /generations/{jobId} until it is terminal, then opens the
 * review.
 *
 * THE NOTES-HASH CHECK (HAZ-15; ADR-013 decision 13) runs here, for this job, BEFORE its
 * review view is fetched: the drafts are shown only if the generation's `input_sha256`
 * is the hash this browser computed for the notes it sent. A mismatch, a missing hash or
 * a hash that could not be computed all mean the drafts are not shown.
 *
 * The status endpoint's `outputs` are never read (api.ts does not keep them). A status
 * answer is used only if its `job_id` is this generation's (api.ts).
 *
 * Polling ramps from 1s to 4s. A hard ceiling of 5 minutes is enforced.
 */
export function JobStatus({ generation, drafts, newerAt, onState, onReset }: Props) {
  const session = useSession();
  const { jobId, notesSha } = generation;
  const expired = generation.state === 'expired';
  const [progress, setPhase] = useState<Phase>({ kind: 'pending' });
  const phase: Phase = expired ? { kind: 'message', text: M.review.by_status['410'].outputs_unavailable.text } : progress;
  const [poll, setPoll] = useState(0);
  const [retrying, setRetrying] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [modelVersion, setModelVersion] = useState<string | null>(null);
  const report = useRef(onState);
  report.current = onState;
  const expiry = useRef(generation.expiresAt);
  expiry.current = generation.expiresAt;
  const latestPoll = useRef(0);

  useEffect(() => {
    if (expired) return;
    const run = ++latestPoll.current;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    const startedAt = Date.now();
    const deadline = startedAt + 5 * 60_000;
    const stop = () => {
      stopped = true;
      clearTimeout(timer);
      clearTimeout(ceiling);
      window.removeEventListener('pageshow', checkTime);
      window.removeEventListener('focus', checkTime);
      document.removeEventListener('visibilitychange', checkTime);
    };
    const timedOut = () => {
      if (stopped) return;
      stop();
      report.current(jobId, 'not_shown');
      setPhase({ kind: 'message', text: M.screen.job_ceiling, retry: true });
    };
    const checkTime = () => {
      if (stopped) return false;
      if (expiry.current !== undefined && Date.now() >= expiry.current) {
        stop();
        report.current(jobId, 'expired');
        return false;
      }
      if (Date.now() < deadline) return true;
      timedOut();
      return false;
    };
    const ceiling = setTimeout(timedOut, deadline - startedAt);
    window.addEventListener('pageshow', checkTime);
    window.addEventListener('focus', checkTime);
    document.addEventListener('visibilitychange', checkTime);

    const settle = (state: 'complete' | 'failed', inputSha: string | null, errorCode: string | null) => {
      stop();
      if (state === 'complete') {
        const check = checkNotesHash(notesSha, inputSha);
        if (check === 'match') {
          report.current(jobId, 'checking');
          setPhase({ kind: 'review' });
        } else {
          report.current(jobId, 'not_shown');
          setPhase({ kind: 'message', text: check === 'mismatch' ? M.screen.hash_mismatch : M.screen.hash_unchecked });
        }
      } else {
        report.current(jobId, 'failed');
        setPhase({ kind: 'failed', errorCode });
      }
    };

    const tick = async () => {
      if (!checkTime()) return;
      const answer = await getStatus(session, jobId, checkTime);
      if (latestPoll.current !== run) return;
      // A verified expiry belongs to this job even if the clinician has
      // switched panels. getStatus checks the response job id and session.
      if ((answer.kind === 'ok' && answer.body.status === 'expired') ||
          (answer.kind === 'refused' && answer.status === 410)) {
        stop();
        report.current(jobId, 'expired');
        return;
      }
      if (!checkTime()) return;
      setElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
      if (answer.kind === 'ok') {
        setRetrying(false);
        setModelVersion(answer.body.model_version);
        if (answer.body.status === 'complete' || answer.body.status === 'failed') {
          settle(answer.body.status, answer.body.input_sha256, answer.body.error_code);
          return;                                  // terminal; stop polling
        }
      } else if (answer.kind === 'refused' && statusMessage(answer.status, answer.code) !== undefined) {
        // A refusal that ends the wait, read by its status first: a 401 is "signed out"
        // with or without a code this app knows (Codex round 1, finding 11).
        stop();
        report.current(jobId, 'failed');
        setPhase({ kind: 'message', text: statusMessage(answer.status, answer.code) as string });
        return;
      } else {
        setRetrying(true);                         // a server failure or no answer: keep polling
      }
      attempt += 1;
      timer = setTimeout(tick, Math.min(1000 + attempt * 500, 4000));
    };
    if (expiry.current !== undefined) report.current(jobId, 'checking');
    void tick();
    return stop;
  }, [jobId, notesSha, session, expired, poll]);

  const checkAgain = () => {
    setPhase({ kind: 'pending' });
    setRetrying(false);
    setElapsedSec(0);
    report.current(jobId, 'checking');
    setPoll((n) => n + 1);
  };

  return (
    <div className="card">
      <div className="job-header">
        <div>
          <h2>{M.screen.job_heading}</h2>
          <p className="muted">{fmt(M.screen.job_reference, { id: jobId })}</p>
        </div>
        <button className="secondary" onClick={onReset}>{M.buttons.another}</button>
      </div>

      {phase.kind === 'pending' && (
        <>
          <p>
            {fmt(M.screen.job_elapsed, { n: elapsedSec })}
            {modelVersion && <>{' · '}<span className="muted">{modelVersion}</span></>}
          </p>
          <p className="muted">{M.screen.job_pending}</p>
          {retrying && <p className="warn">{M.screen.job_status_retry}</p>}
        </>
      )}

      {phase.kind === 'failed' && (
        <p className="error-box" role="alert">
          {/* The code is a reference, shown only if it is a plain token (api.ts). */}
          {phase.errorCode === null ? M.screen.job_failed_no_code : fmt(M.screen.job_failed, { error_code: phase.errorCode })}
        </p>
      )}

      {phase.kind === 'message' && <p className="error-box" role="alert">{phase.text}</p>}
      {phase.kind === 'message' && phase.retry && (
        <button type="button" className="secondary" onClick={checkAgain}>{M.buttons.try_again}</button>
      )}

      {phase.kind === 'review' && (
        <ReviewScreen jobId={jobId} label={generation.label} drafts={drafts} newerAt={newerAt}
          expiresAt={generation.expiresAt} onReviewState={(state, end) => report.current(jobId, state, end)} />
      )}
    </div>
  );
}
