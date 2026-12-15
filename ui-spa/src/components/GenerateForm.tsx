import { useEffect, useRef, useState } from 'react';

import { postGenerate, newIdempotencyKey } from '../api';
import { before } from '../deadline';
import { useSession } from '../session';
import { isWellFormed, notesSha256, pyStrip } from '../review/notesHash';
import { hasDirectionControl } from '../review/hidden';
import { M, dispatchMessage } from '../review/text';

export interface Accepted {
  jobId: string;
  label: string;
  /** The hash this browser computed for the notes it sent. */
  notesSha: string;
  /** When the clinician pressed Generate: the order generations were STARTED in. */
  startedAt: number;
}

interface Props {
  /** Is this job id already in this tab's list? */
  isKnown: (jobId: string) => boolean;
  /** True while POST /generate is in flight. */
  onBusy: (busy: boolean) => void;
  onJobAccepted: (accepted: Accepted) => void;
}

/** What the Idempotency-Key was made for: the hash of the notes and the label, never the
 *  notes themselves (Codex round 1, finding 10); and when Generate was FIRST pressed with
 *  it. Only an actual replay keeps that first time. If the original request never
 *  arrived, or its receipt expired, a retry can start a new generation. */
interface KeyFor { value: string; notesSha: string; label: string; firstPressedAt: number }

/**
 * The patient label, the notes and submit.
 *
 *  - THE LABEL is typed by the clinician and stays in this tab's memory. It is never
 *    sent, stored or put in a URL, so it reaches no model, trace, audit item or log
 *    (HAZ-15; ADR-013 decision 13).
 *  - THE NOTES are hashed here, exactly as the dispatcher will hash them, before they are
 *    sent. Only the hash is kept; the drafts are shown only if the generation's own
 *    `input_sha256` matches it. If the hash cannot be computed, nothing is sent.
 *  - THE IDEMPOTENCY KEY is bound to the notes AND the label (ADR-013 decision 13; CSO
 *    ruling of 5 Dec 2026). It is kept only where the SPA does not know whether the
 *    request reached the server: no answer came back, or a 2xx came back that cannot be
 *    used. A retry with the same key, notes and label reopens the same generation
 *    while its receipt is valid. Any change to the notes or the label gives
 *    a new key and takes that sentence down: under a new label the same key would open
 *    the first generation as another patient's. After any answered refusal the next
 *    attempt gets a new key.
 *  - A JOB ID from the server is used only if it is a ULID and is not already in this
 *    tab's list (finding 5). Something that is not a ULID is an answer that cannot be
 *    used; an id the list already holds is an answered anomaly.
 *  - NOTHING CHANGES WHILE THE POST IS IN FLIGHT (re-check 1, finding 6). The button, the
 *    label and the notes are disabled, and a change that still reaches them is ignored:
 *    otherwise the answer would come back to inputs other than the ones that were sent,
 *    and the sentence about a retry could be untrue.
 */
export function GenerateForm({ isKnown, onBusy, onJobAccepted }: Props) {
  const session = useSession();
  const [label, setLabelState] = useState('');
  const [notes, setNotesState] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef<KeyFor | null>(null);
  const alive = useRef(true);
  const inFlight = useRef(false);
  const busy = useRef(onBusy);
  busy.current = onBusy;

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;           // an answer that arrives after this changes nothing
      busy.current(false);
    };
  }, []);

  /** Any change to the notes or the label: a new request. */
  const changed = () => {
    key.current = null;
    setError(null);
  };
  const setLabel = (value: string) => { if (!inFlight.current) { setLabelState(value); changed(); } };
  const setNotes = (value: string) => { if (!inFlight.current) { setNotesState(value); changed(); } };

  const unsafeDirection = hasDirectionControl(label) || hasDirectionControl(notes);
  const ready = !unsafeDirection && label.trim().length > 0 && pyStrip(notes).length > 0;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (submitting || !ready) return;
    setError(null);
    if (!isWellFormed(notes)) {
      setError(M.screen.notes_malformed);
      return;
    }
    const finish = (message: string) => {
      inFlight.current = false;
      setError(message);
      setSubmitting(false);
      busy.current(false);
    };
    inFlight.current = true;
    setSubmitting(true);
    busy.current(true);
    const pressedAt = Date.now();
    const sentLabel = label.trim();
    // A generation whose drafts could never be shown is spend for nothing: without the
    // hash there is no check, so nothing is sent (CSO ruling 12, 5 Dec 2026).
    const notesSha = await before(pressedAt + 15_000, () => notesSha256(notes)).catch(() => null);
    if (!alive.current) return;
    if (notesSha === null) {
      finish(M.screen.no_hash);
      return;
    }
    if (!key.current || key.current.notesSha !== notesSha || key.current.label !== sentLabel) {
      key.current = { value: newIdempotencyKey(), notesSha, label: sentLabel, firstPressedAt: pressedAt };
    }
    const answer = await postGenerate(session, notes, key.current.value);
    if (!alive.current) return;
    if (answer.kind === 'ok' && !isKnown(answer.body.job_id)) {
      // The dispatcher answers 200 for a replay, 202 for a new generation.
      const startedAt = answer.status === 200 ? key.current.firstPressedAt : pressedAt;
      key.current = null;
      inFlight.current = false;
      busy.current(false);
      onJobAccepted({ jobId: answer.body.job_id, label: sentLabel, notesSha, startedAt });
      return;
    }
    if (answer.kind === 'network') {
      // No answer: the first attempt may have reached the server, so keep the key.
      finish(M.dispatch.no_answer);
    } else if (answer.kind === 'ok') {
      // A job id this tab already holds. It cannot be a lost first attempt's generation:
      // that one was never added to the list. So it is an answered anomaly, and the next
      // attempt is a new request (CSO ruling 11 of 5 Dec 2026).
      key.current = null;
      finish(M.dispatch.fallback);
    } else if (answer.status >= 200 && answer.status < 300) {
      // A 2xx that cannot be used (cut short, not JSON, no usable job id). The worker may
      // have started: nothing is claimed, and the key is kept.
      finish(M.dispatch.unreadable);
    } else {
      key.current = null;                  // any answered refusal: the next attempt is a new request
      finish(dispatchMessage(answer.status, answer.code));
    }
  };

  return (
    <form className="card" onSubmit={submit}>
      <label htmlFor="patient-label" className="label">{M.screen.label_field}</label>
      <input
        id="patient-label"
        className="label-input"
        type="text"
        autoComplete="off"
        maxLength={M.limits.label_chars}
        value={label}
        onChange={(e) => setLabel(e.target.value)}
        disabled={submitting}
        required
      />
      <label htmlFor="notes" className="label">
        Ward-round notes <span className="muted">(synthetic data only)</span>
      </label>
      <textarea
        id="notes"
        className="notes"
        rows={14}
        value={notes}
        onChange={(e) => setNotes(e.target.value)}
        disabled={submitting}
        placeholder={'e.g. 72M NSTEMI on troponin, PMH HTN/T2DM. Started ticagrelor 90mg BD ...'}
        required
      />
      <div className="row">
        <span />
        <button type="submit" className="primary" disabled={submitting || !ready}>
          {submitting ? M.buttons.submitting : M.buttons.generate}
        </button>
      </div>
      {unsafeDirection && <p className="error" role="alert">{M.screen.input_direction}</p>}
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  );
}
