import { useState } from 'react';

import { normalAdvice, unitBaseOf } from './drafts';
import type { Outgoing } from './MedicinesUnit';
import { M, fmt, LIMIT_VARS } from './text';
import { UNIT_5B } from './types';
import type { JobDrafts, ReviewView } from './types';
import { UnsentText } from './UnsentText';

interface Props {
  view: ReviewView;
  blockLines: string[];
  drafts: JobDrafts;
  locked: boolean;
  busy: boolean;
  notice: string | null;
  onTouch: () => void;
  onDecide: (out: Outgoing) => void;
}

/**
 * 5b, the safety-net advice, where it sits in PART A. The pinned seek-help line is shown
 * and cannot be edited: it is always rendered (ADR-013 decision 7). Advice typed here is
 * the clinician's own: the notes-anchored gate does not run on it (decision 8), and the
 * screen says so.
 *
 * WHAT IS ATTESTED IS WHAT IS SENT (Codex round 1, finding 2). Typed advice exists only in
 * the open editor. Closing the editor sets it aside, read-only: Confirm then sends an
 * accept of the advice on screen, never the text that was typed and hidden.
 */
export function AdviceUnit({ view, blockLines, drafts, locked, busy, notice, onTouch, onDecide }: Props) {
  const unit = view.units[UNIT_5B];
  const [text, setTextState] = useState<string | null>(() => drafts.advice?.text ?? null);
  const [attested, setAttested] = useState(false);
  const [, redraw] = useState(0);
  const editing = text !== null;

  const touched = () => {
    setAttested(false);
    onTouch();
  };
  const setText = (next: string) => {
    drafts.advice = { text: next, base: unitBaseOf(view, UNIT_5B) };
    setTextState(next);
    touched();
  };
  const toggleEditor = () => {
    if (text === null) {
      setText(unit.advice_text);
      return;
    }
    // Closing: what was typed is set aside where it can be read. It is not sent.
    if (normalAdvice(text) !== unit.advice_text) drafts.unsent[UNIT_5B] = { text, saved: 'no' };
    delete drafts.advice;
    setTextState(null);
    redraw((n) => n + 1);
    touched();
  };

  const confirm = () => {
    if (text !== null && normalAdvice(text) !== unit.advice_text) {
      onDecide({
        unit: UNIT_5B, action: 'edit', edit: { advice: text },
        sent: { unit: UNIT_5B, action: 'edit', base: unit.sha256, text },
      });
    } else {
      onDecide({ unit: UNIT_5B, action: 'accept', sent: { unit: UNIT_5B, action: 'accept', base: unit.sha256 } });
    }
  };

  const stateWord = unit.state && {
    accepted_unchanged: M.screen.step_confirmed, edited: M.screen.step_edited, rejected: M.screen.step_rejected,
  }[unit.state.action];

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

      <UnsentText unsent={drafts.unsent[UNIT_5B]} />

      {notice && <p className="error" role="alert">{notice}</p>}

      {!locked && (
        <div className="controls">
          <button type="button" className="secondary" disabled={busy}
            onClick={toggleEditor}>{editing ? M.buttons.close_editor : M.buttons.edit_advice}</button>
          <label className="attest">
            <input type="checkbox" checked={attested} disabled={busy} onChange={(e) => setAttested(e.target.checked)} />
            {' '}{M.screen.attest_advice}
          </label>
          <button type="button" className="primary" disabled={busy || !attested} onClick={confirm}>
            {M.buttons.confirm_advice}
          </button>
          <button type="button" className="danger" disabled={busy}
            onClick={() => onDecide({
              unit: UNIT_5B, action: 'reject', sent: { unit: UNIT_5B, action: 'reject', base: unit.sha256 },
            })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
