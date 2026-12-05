import { useRef, useState } from 'react';

import { postGenerate, newIdempotencyKey } from '../api';
import { isWellFormed, notesSha256, pyStrip } from '../review/notesHash';
import { M, dispatchMessage } from '../review/text';

export interface Accepted {
  jobId: string;
  label: string;
  /** The hash this browser computed for the notes it sent. */
  notesSha: string;
}

interface Props {
  onJobAccepted: (accepted: Accepted) => void;
}

/**
 * The patient label, the notes and submit.
 *
 *  - THE LABEL is typed by the clinician and stays in this tab's memory. It is never
 *    sent, stored or put in a URL, so it reaches no model, trace, audit item or log
 *    (HAZ-15; ADR-013 decision 13).
 *  - THE NOTES are hashed here, exactly as the dispatcher will hash them, before they are
 *    sent. Only the hash is kept; the drafts are shown only if the generation's own
 *    `input_sha256` matches it. If the hash cannot be computed, nothing is sent.
 *  - THE IDEMPOTENCY KEY is bound to the notes it was first used with (ADR-013 decision
 *    13). It is kept for ONE case: no answer came back (a network failure), where a retry
 *    with the same key and the same notes cannot start a second generation. After any
 *    answered refusal the next attempt gets a new key: a 409 `idempotency_key_reused`, a
 *    503 whose receipt would replay the failure, and a 5xx nobody can read, after which
 *    the receipt may exist with no worker started (CSO ruling, 5 Dec 2026). The key also
 *    changes whenever the notes do.
 *  - The submit button DISABLES on click and stays disabled while the POST is in flight.
 */
export function GenerateForm({ onJobAccepted }: Props) {
  const [label, setLabel] = useState('');
  const [notes, setNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const key = useRef<{ value: string; notes: string } | null>(null);

  const ready = label.trim().length > 0 && pyStrip(notes).length > 0;

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (submitting || !ready) return;
    setError(null);
    if (!isWellFormed(notes)) {
      setError(M.screen.notes_malformed);
      return;
    }
    setSubmitting(true);
    // A generation whose drafts could never be shown is spend for nothing: without the
    // hash there is no check, so nothing is sent (CSO ruling 12, 5 Dec 2026).
    const notesSha = await notesSha256(notes);
    if (notesSha === null) {
      setError(M.screen.no_hash);
      setSubmitting(false);
      return;
    }
    if (!key.current || key.current.notes !== notes) {
      key.current = { value: newIdempotencyKey(), notes };
    }
    const answer = await postGenerate(notes, key.current.value);
    if (answer.kind === 'ok') {
      key.current = null;
      onJobAccepted({ jobId: answer.body.job_id, label: label.trim(), notesSha });
      return;
    }
    if (answer.kind === 'network') {
      // No answer: the first attempt may have reached the server, so keep the key. A retry
      // with the same key and the same notes opens the same generation.
      setError(M.dispatch.no_answer);
    } else {
      key.current = null;                  // any answered refusal: the next attempt is a new request
      setError(dispatchMessage(answer.status, answer.code));
    }
    setSubmitting(false);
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
        placeholder={'e.g. 72M NSTEMI on troponin, PMH HTN/T2DM. Started ticagrelor 90mg BD ...'}
        required
      />
      <div className="row">
        <span />
        <button type="submit" className="primary" disabled={submitting || !ready}>
          {submitting ? M.buttons.submitting : M.buttons.generate}
        </button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
  );
}
