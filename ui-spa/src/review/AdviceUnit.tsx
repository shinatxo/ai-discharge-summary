import { useState } from 'react';

import type { Outgoing } from './MedicinesUnit';
import { M, fmt, LIMIT_VARS } from './text';
import { UNIT_5B } from './types';
import type { AdviceUnit as Unit, JobDrafts } from './types';

interface Props {
  unit: Unit;
  blockLines: string[];
  drafts: JobDrafts;
  locked: boolean;
  busy: boolean;
  notice: string | null;
  onDecide: (out: Outgoing) => void;
}

/** As the server cleans advice (review_render.clean_advice): the ends stripped, and the
 *  space at the end of each line. Used only to tell "nothing changed" from an edit. */
function cleaned(text: string): string {
  return text.trim().split('\n').map((line) => line.trimEnd()).join('\n');
}

/**
 * 5b, the safety-net advice, where it sits in PART A. The pinned seek-help line is shown
 * and cannot be edited: it is always rendered (ADR-013 decision 7). Advice typed here is
 * the clinician's own: the notes-anchored gate does not run on it (decision 8), and the
 * screen says so.
 */
export function AdviceUnit({ unit, blockLines, drafts, locked, busy, notice, onDecide }: Props) {
  const [text, setTextState] = useState(() => drafts.advice ?? unit.advice_text);
  const [editing, setEditing] = useState(() => drafts.advice !== undefined);
  const [attested, setAttested] = useState(false);

  const setText = (next: string) => {
    drafts.advice = next;
    setTextState(next);
  };

  const confirm = () => {
    if (editing && cleaned(text) !== unit.advice_text) {
      onDecide({ unit: UNIT_5B, action: 'edit', edit: { advice: text }, unsent: text });
    } else {
      onDecide({ unit: UNIT_5B, action: 'accept' });
    }
  };

  const stateWord = unit.state && {
    accepted_unchanged: M.screen.step_confirmed, edited: M.screen.step_edited, rejected: M.screen.step_rejected,
  }[unit.state.action];
  const unsent = drafts.unsent[UNIT_5B];

  return (
    <section className="unit" aria-label={M.advice.heading} data-unit={UNIT_5B}>
      <h3>{M.advice.heading}{stateWord && <span className="unit-state"> — {stateWord}</span>}</h3>
      <pre className="doc-text">{blockLines.join('\n')}</pre>

      {unit.advice_text === '' && <p>{M.advice.empty}</p>}

      {editing && (
        <div>
          <label htmlFor="advice-box" className="label">{M.advice.box_label}</label>
          <textarea id="advice-box" className="notes" rows={6} value={text} disabled={locked || busy}
            onChange={(e) => setText(e.target.value)} />
          <p className="muted">{fmt(M.advice.hint, LIMIT_VARS)}</p>
          <p className="warn">{M.advice.unchecked}</p>
        </div>
      )}

      <p className="pinned">
        <strong>{M.advice.pinned_label}</strong>: {unit.pinned_line} <span className="muted">{M.advice.pinned_fixed}</span>
      </p>

      {unsent !== undefined && (
        <div className="unsent">
          <p>{M.screen.unsent}</p>
          <pre className="doc-text">{unsent}</pre>
        </div>
      )}

      {notice && <p className="error" role="alert">{notice}</p>}

      {!locked && (
        <div className="controls">
          <button type="button" className="secondary" aria-pressed={editing} disabled={busy}
            onClick={() => setEditing(!editing)}>{M.buttons.edit_advice}</button>
          <label className="attest">
            <input type="checkbox" checked={attested} disabled={busy} onChange={(e) => setAttested(e.target.checked)} />
            {' '}{M.screen.attest_advice}
          </label>
          <button type="button" className="primary" disabled={busy || !attested} onClick={confirm}>
            {M.buttons.confirm_advice}
          </button>
          <button type="button" className="danger" disabled={busy}
            onClick={() => onDecide({ unit: UNIT_5B, action: 'reject' })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
