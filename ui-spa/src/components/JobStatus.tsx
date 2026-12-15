import { useEffect, useRef, useState } from 'react';

import { getStatus } from '../api';
import { useSession } from '../session';
import type { JobState } from '../api';
import { checkNotesHash } from '../review/notesHash';
import { ReviewScreen } from '../review/ReviewScreen';
import { M, fmt, statusMessage } from '../review/text';
import type { JobDrafts } from '../review/types';

/** `not_shown`: the generation completed and was held back by the notes-hash check. That is
 *  not a failure of the generation (CSO ruling 5, 5 Dec 2026). */
export type ListState = 'generating' | 'ready' | 'complete' | 'failed' | 'expired' | 'not_shown';

export interface Generation {
  jobId: string;
  label: string;
  /** The hash this browser computed for the notes it sent; null if it could not. */
  notesSha: string | null;
  startedAt: number;
  state: ListState;
}

interface Props {
  generation: Generation;
  drafts: JobDrafts;
  newerAt: number | null;
  onState: (jobId: string, state: ListState) => void;
  onReset: () => void;
}

type Phase =
  | { kind: 'pending' }
  | { kind: 'review' }
  | { kind: 'failed'; errorCode: string | null }
  | { kind: 'message'; text: string };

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
  const [phase, setPhase] = useState<Phase>({ kind: 'pending' });
  const [retrying, setRetrying] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [modelVersion, setModelVersion] = useState<string | null>(null);
  const report = useRef(onState);
  report.current = onState;

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let attempt = 0;
    const startedAt = Date.now();
    const HARD_CEILING_MS = 5 * 60 * 1000;

    const settle = (state: JobState, inputSha: string | null, errorCode: string | null) => {
      if (state === 'complete') {
        const check = checkNotesHash(notesSha, inputSha);
        if (check === 'match') {
          report.current(jobId, 'ready');
          setPhase({ kind: 'review' });
        } else {
          report.current(jobId, 'not_shown');
          setPhase({ kind: 'message', text: check === 'mismatch' ? M.screen.hash_mismatch : M.screen.hash_unchecked });
        }
      } else if (state === 'failed') {
        report.current(jobId, 'failed');
        setPhase({ kind: 'failed', errorCode });
      } else {
        report.current(jobId, 'expired');
        setPhase({ kind: 'message', text: M.review.by_status['410'].outputs_unavailable.text });
      }
    };

    const tick = async () => {
      if (cancelled) return;
      const answer = await getStatus(session, jobId);
      if (cancelled) return;
      setElapsedSec(Math.floor((Date.now() - startedAt) / 1000));
      if (answer.kind === 'ok') {
        setRetrying(false);
        setModelVersion(answer.body.model_version);
        if (answer.body.status !== 'pending') {
          settle(answer.body.status, answer.body.input_sha256, answer.body.error_code);
          return;                                  // terminal; stop polling
        }
      } else if (answer.kind === 'refused' && statusMessage(answer.status, answer.code) !== undefined) {
        // A refusal that ends the wait, read by its status first: a 401 is "signed out"
        // with or without a code this app knows (Codex round 1, finding 11).
        report.current(jobId, 'failed');
        setPhase({ kind: 'message', text: statusMessage(answer.status, answer.code) as string });
        return;
      } else {
        setRetrying(true);                         // a server failure or no answer: keep polling
      }
      if (Date.now() - startedAt > HARD_CEILING_MS) {
        report.current(jobId, 'failed');
        setPhase({ kind: 'message', text: M.screen.job_ceiling });
        return;
      }
      attempt += 1;
      timer = setTimeout(tick, Math.min(1000 + attempt * 500, 4000));
    };
    void tick();
    return () => {
      cancelled = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [jobId, notesSha, session]);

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

      {phase.kind === 'review' && (
        <ReviewScreen jobId={jobId} label={generation.label} drafts={drafts} newerAt={newerAt}
          onFinalised={() => report.current(jobId, 'complete')} />
      )}
    </div>
  );
}
