import { useState } from 'react';

import { adviceChanged, needsResolution, setAside, unitBaseOf } from './drafts';
import { shown, typed, visibleDirection } from './hidden';
import * as H from './holds';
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
  /** `notice` is a refusal's sentence (decision 45). */
  refusal: boolean;
  onTouch: (changed: boolean) => void;
  onTextChanged: () => void;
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
 *
 * THE DRAFT'S ADVICE THAT COULD NOT HAVE BEEN TYPED (W10 PR B; S6, the author, 13 Dec 2026).
 * When the view says the advice cannot be confirmed, the unit says so before any button is
 * pressed. Confirm is not disabled: pressed with the advice as it stands, the server answers
 * with the same sentence, and it is then shown once, as that answer. In the advice box a
 * hidden character other than a line break is drawn as its control picture (hidden.ts), so
 * that it can be seen and taken out.
 */
export function AdviceUnit({ view, blockLines, drafts, locked, busy, notice, refusal, onTouch, onTextChanged, onDecide }: Props) {
  const unit = view.units[UNIT_5B];
  const [text, setTextState] = useState<string | null>(() => drafts.advice?.text ?? null);
  const [attested, setAttested] = useState(false);
  const [, redraw] = useState(0);
  const editing = text !== null;
  const mustResolve = needsResolution(drafts, UNIT_5B);

  const touched = (changed: boolean) => {
    setAttested(false);
    onTouch(changed);
  };
  const setText = (next: string) => {
    drafts.advice = { text: next, opened: drafts.advice?.opened ?? next, base: unitBaseOf(view, UNIT_5B) };
    setTextState(next);
    touched(next !== (text ?? unit.advice_text));
  };
  const toggleEditor = () => {
    if (text === null) {
      setText(unit.advice_text);
      return;
    }
    // Closing: what was typed is set aside where it can be read. It is not sent.
    setAside(drafts, UNIT_5B, drafts.advice);
    delete drafts.advice;
    setTextState(null);
    redraw((n) => n + 1);
    touched(text !== unit.advice_text);
    onTextChanged();
  };

  const confirm = () => {
    // Advice that holds a control character is compared to the letter, so it is always sent
    // as an edit when it was typed, and the server's check answers (drafts.ts, `adviceChanged`).
    if (text !== null && adviceChanged(text, unit.advice_text)) {
      onDecide({ unit: UNIT_5B, action: 'edit', edit: { advice: text }, typed: { text, opened: drafts.advice?.opened ?? unit.advice_text } });
    } else {
      onDecide({ unit: UNIT_5B, action: 'accept' });
    }
  };

  const stateWord = unit.state && {
    accepted_unchanged: M.screen.step_confirmed, edited: M.screen.step_edited, rejected: M.screen.step_rejected,
  }[unit.state.action];
  const cannotConfirm = fmt(M.advice.cannot_confirm, LIMIT_VARS);
  const markedHere = H.marked(drafts, UNIT_5B) && !view.finalised;
  const displacedHere = drafts.unsent[UNIT_5B]?.needsReview === 'displaced';

  return (
    <section className="unit" aria-label={M.advice.heading} data-unit={UNIT_5B}>
      <h3>{M.advice.heading}{stateWord && <span className="unit-state"> — {stateWord}</span>}</h3>
      <pre className="doc-text">{visibleDirection(blockLines.join('\n'))}</pre>
      {unit.advice_text && !unit.state && <p className="warn">{M.screen.advice_recheck}</p>}

      {unit.advice_text === '' && <p>{unit.edited ? M.advice.cleared : M.advice.empty}</p>}

      {!unit.can_confirm && notice !== cannotConfirm && <p className="warn">{cannotConfirm}</p>}

      {editing && (
        <div>
          <label htmlFor="advice-box" className="label">{M.advice.box_label}</label>
          <textarea id="advice-box" className="notes" rows={6} value={shown(text, { keepLineBreaks: true })}
            disabled={locked || busy} onChange={(e) => { setText(typed(e.target.value)); onTextChanged(); }} />
          <p className="muted">{fmt(M.advice.hint, LIMIT_VARS)}</p>
          <p className="warn">{M.advice.unchecked}</p>
        </div>
      )}

      <p className="pinned">
        <strong>{M.advice.pinned_label}</strong>: {unit.pinned_line} <span className="muted">{M.advice.pinned_fixed}</span>
      </p>
      {/* Decision 45 (H6): directly under the advice, so "above" is the advice. Beside its own refusal
          sentence it shows only the control. */}
      {/* One correction, one hold (Codex re-check 2 on PR #34, finding 3): displaced and marked, one block, whose one
          Dismiss ends both; displaced_text in place of H6, and beside a refusal's own sentence only the Dismiss. */}
      {markedHere && (
        <div className={refusal ? 'redecide' : 'warn redecide'} role={refusal ? undefined : 'alert'}>
          {!refusal && <p>{displacedHere ? M.screen.displaced_text : M.advice.redecide}</p>}
          <button type="button" className="secondary" disabled={locked || busy} onClick={() => {
            touched(false);
            const aside = drafts.unsent[UNIT_5B];
            if (aside?.needsReview === 'displaced') delete aside.needsReview;
            H.dismiss(drafts, UNIT_5B);
          }}>{M.buttons.discard_aside}</button>
        </div>
      )}

      <UnsentText unsent={drafts.unsent[UNIT_5B]} busy={busy} marked={markedHere} onDismiss={() => {
        touched(true);
        H.announce(drafts);           // (d) a hold ended: every held control is worked out again
      }} />

      {notice && <p className="error" role="alert">{notice}</p>}

      {!locked && (
        <div className="controls">
          <button type="button" className="secondary" disabled={busy}
            onClick={toggleEditor}>{editing ? M.buttons.close_editor : M.buttons.edit_advice}</button>
          <label className="attest">
            <input type="checkbox" checked={attested} disabled={busy || mustResolve} onChange={(e) => setAttested(e.target.checked)} />
            {' '}{M.screen.attest_advice}
          </label>
          <button type="button" className="primary" disabled={busy || mustResolve || !attested} onClick={confirm}>
            {M.buttons.confirm_advice}
          </button>
          <button type="button" className="danger" disabled={busy || drafts.unsent[UNIT_5B]?.needsReview === 'displaced'}
            onClick={() => onDecide({ unit: UNIT_5B, action: 'reject' })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
