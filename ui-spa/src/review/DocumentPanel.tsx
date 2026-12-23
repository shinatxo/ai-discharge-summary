import { useRef, useState } from 'react';
import type { ReactNode } from 'react';

import { useSession } from '../session';
import { baseOf, bodyOf, canEditDocument, documentDecision, partCBlocked, setAside } from './drafts';
import * as H from './holds';
import type { Outgoing } from './MedicinesUnit';
import { copyText, downloadText, printText } from './release';
import { M, blockName, docTitle, fmt, listOfDocs, listOfUnits } from './text';
import { UNIT_5A, UNIT_5B } from './types';
import type { DocKey, DocumentUnit, JobDrafts, ReviewView, StepKey } from './types';
import { UnsentText } from './UnsentText';
import { Warnings } from './Warnings';
import { hasDirectionControl, readDirection, visibleDirection } from './hidden';

interface Props {
  doc: DocKey;
  view: ReviewView;
  checkOpen: () => boolean;
  drafts: JobDrafts;
  busy: boolean;
  notice: string | null;
  /** `notice` is a refusal's sentence (decision 45): a unit to decide again shows no second alert. */
  refusal: boolean;
  /** A step change removed this document's decision (ADR-013 decision 6): which kind. */
  wasReset: 'confirmed' | 'rejected' | null;
  /** PART A only: the two step units, drawn where their blocks sit in the text. */
  renderUnit?: (unit: StepKey, blockLines: string[], onStepTouch: (changed: boolean) => void) => ReactNode;
  onTouch: () => void;
  /** This document's text on the screen is no longer the text that was last sent: a change typed, the edit
   *  started again, the editor closed. A refusal that describes that text is cleared (ReviewScreen). */
  onTextChanged: () => void;
  onDecide: (out: Outgoing) => void;
}

function indexOfBlock(lines: string[], block: string[]): number | null {
  const hits: number[] = [];
  for (let i = 0; i + block.length <= lines.length; i += 1) {
    if (block.every((line, j) => lines[i + j] === line)) hits.push(i);
  }
  return hits.length === 1 ? hits[0] : null;
}

type Segment = { kind: 'text'; lines: string[] } | { kind: 'unit'; unit: StepKey; lines: string[] };

/** The two step blocks as the draft prints them (the view gives their range). ONLY the two
 *  known step units are drawn, each from its own key: never the entries of the server's
 *  object, so a third key cannot become a third decision control (Codex re-check 1,
 *  finding 5; validate.ts refuses such a view before it gets here). */
function stepBlocks(d: DocumentUnit): { unit: StepKey; block: string[] }[] {
  const draft = d.text.split('\n');
  const blocks = d.blocks;
  if (!blocks) return [];
  return ([UNIT_5A, UNIT_5B] as StepKey[])
    .map((unit) => ({ unit, block: draft.slice(blocks[unit].start_line, blocks[unit].end_line) }));
}

/** PART A's text cut at the two step blocks. The blocks are found by their own lines,
 *  never re-rendered here. A block that cannot be found exactly once is drawn before the
 *  text, so its unit is never lost. */
function segmentsOf(shown: string, d: DocumentUnit): Segment[] {
  const lines = shown.split('\n');
  const found = stepBlocks(d).map((b) => ({ ...b, at: indexOfBlock(lines, b.block) }));
  const out: Segment[] = found.filter((f) => f.at === null).map((f) => ({ kind: 'unit', unit: f.unit, lines: f.block }));
  let cursor = 0;
  for (const f of found.filter((x) => x.at !== null).sort((a, b) => (a.at as number) - (b.at as number))) {
    const at = f.at as number;
    if (at > cursor) out.push({ kind: 'text', lines: lines.slice(cursor, at) });
    out.push({ kind: 'unit', unit: f.unit, lines: f.block });
    cursor = at + f.block.length;
  }
  if (cursor < lines.length) out.push({ kind: 'text', lines: lines.slice(cursor) });
  return out;
}

/** The session can change after the last server answer. A later check also has
 * to belong to this exact document panel, still open on the same generation. */
function ReleasedDocument({ doc, text, checkOpen, drafts, held }: {
  doc: DocKey; text: string; checkOpen: () => boolean; drafts: JobDrafts;
  /** The screen is held (a read is being answered): Copy, Download and Print wait too (re-check 2, finding 7). */
  held: boolean;
}) {
  const session = useSession();
  const output = useRef<HTMLPreElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const release = async (action: 'copy' | 'download' | 'print') => {
    const element = output.current;
    if (!element || busy || !checkOpen()) return;
    setBusy(true);
    setError(null);
    try {
      const grant = await session.authorize();
      if (!grant?.current() || output.current !== element || !element.isConnected ||
          element.closest('[hidden]') || document.hidden || element.textContent !== text || !checkOpen()) return;
      if (action === 'copy') {
        await copyText(text);
        // This document is on the clipboard now: an earlier failure no longer describes it.
        H.setCopyFailed(drafts, false);
      } else if (action === 'download') downloadText(text, M.documents[doc].file);
      else printText(element);
    } catch {
      // A failed copy is kept with the generation, so the warning outlives this panel: the answer
      // can come after another document is shown or the review is left and opened again, and it
      // reaches whichever screen of the generation is mounted then (finding 8; re-check 6).
      if (action === 'copy') H.setCopyFailed(drafts, true);
      else setError(M.screen.release_failed);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="controls">
        {(['copy', 'download', 'print'] as const).map((action) => (
          <button key={action} type="button" className="primary" disabled={busy || held}
            onClick={() => void release(action)}>{M.buttons[action]}</button>
        ))}
      </div>
      {drafts.copyFailed && <p className="error" role="alert">{M.screen.copy_failed}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <pre className="doc-text" ref={output}>{text}</pre>
    </>
  );
}

/**
 * One document of the review.
 *
 * THE GATE (ADR-013 decisions 5 and 14). Release controls are rendered where the view's
 * `can_release` is true, and nowhere else: not where a final text exists, not where the
 * generation is finalised. Before that there is no control, no link and no call. Only the
 * released text carries the print marker; the print rule hides everything else. The gate
 * covers the app's own controls: text on screen can still be selected by hand.
 *
 * WHAT IS ATTESTED IS WHAT IS SENT (Codex round 1, class A).
 *  - Confirm sends the text on screen. With the editor open, that is the typed text. With
 *    it closed and the clinician's edited final text shown, it is an EDIT with exactly
 *    that text: an accept would put the generated draft back (finding 3). With the
 *    generated text shown, it is an accept.
 *  - Typed text exists only in the open editor. Closing it sets the text aside, read-only.
 *  - The editor exists only where the document can be decided (finding 13), and PART A's
 *    editor is drawn BELOW the two step units, never in their place.
 *  - Any change to what is shown clears the attestation tick.
 */
export function DocumentPanel({ doc, view, drafts, busy, notice, refusal, wasReset, renderUnit, onTouch, onTextChanged, onDecide, checkOpen }: Props) {
  const d = view.units[doc];
  const base = bodyOf(d);
  const editable = canEditDocument(view, doc);
  const [text, setTextState] = useState<string | null>(() => (editable ? drafts.documents[doc]?.text ?? null : null));
  const [attested, setAttested] = useState(false);
  const [, redraw] = useState(0);
  const title = docTitle(doc);
  const summaryRejected = view.units.part_a.state?.action === 'rejected';
  const letter = view.units.part_b.state;
  const letterApproved = !!letter && letter.action !== 'rejected';

  // The server permits release. Each action also checks the current clinician.
  if (d.can_release === true) {
    const finalText = d.final_text;
    return (
      <section className="document" data-doc={doc} aria-label={title}>
        <h3>{title}</h3>
        {typeof finalText === 'string' ? (
          <>
            {doc === 'part_b' && summaryRejected && <p className="warn">{M.screen.gp_only}</p>}
          <ReleasedDocument key={`${view.job_id}:${view.review_rev}:${doc}`} doc={doc} text={finalText} checkOpen={checkOpen}
            drafts={drafts} held={busy} />
          </>
        ) : (
          <p className="error" role="alert">{M.screen.release_missing}</p>
        )}
      </section>
    );
  }
  if (view.finalised) {
    return (
      <section className="document" data-doc={doc} aria-label={title}>
        <h3>{title}</h3>
        {d.state?.action === 'rejected' && <p className="warn">{M.screen.rejected}</p>}
      </section>
    );
  }

  // ---- under review ----
  const editing = editable && text !== null;
  const handEdited = d.state?.action === 'edited' && d.final_text !== null;
  const decided = d.state !== null && d.state.action !== 'rejected' && d.final_text !== null;
  const shown = decided ? (d.final_text as string) : d.text;
  const blocked = doc === 'part_c' && partCBlocked(view);
  const { last, finalOnReject, medicines, advice, documents, displaced, displacedAdvice, unanswered, redecided, heldElsewhere, holdConfirm, holdReject }
    = documentDecision(view, drafts, doc);
  // A held control says why where it can. A decision answered with nothing has no sentence here: H2 says it.
  const saysWhy = medicines || advice || documents.length > 0 || displaced.length > 0 || displacedAdvice || unanswered
    || redecided.length > 0;
  // ONE CORRECTION, ONE HOLD (Codex re-check 2 on PR #34, finding 3; decision 58, ruling 2). A displaced correction
  // that is also marked (resubmitted, and refused or left unclear) has one block: beside its refusal's own sentence
  // only the Dismiss (decision 45); otherwise displaced_text, never H4 as well. Its one Dismiss ends both holds.
  const markedHere = H.marked(drafts, doc) && !view.finalised;
  const displacedHere = drafts.unsent[doc]?.needsReview === 'displaced';
  const holdFirst = markedHere && displacedHere && !refusal;        // above the text that displaced_text calls "below"
  const holdBlock = markedHere && (
    <div className={refusal ? 'redecide' : 'warn redecide'} role={refusal ? undefined : 'alert'}>
      {!refusal && <p>{displacedHere ? M.screen.displaced_text : M.screen.redecide_document}</p>}
      <button type="button" className="secondary" disabled={busy} onClick={() => {
        touched();
        const aside = drafts.unsent[doc];
        if (aside?.needsReview === 'displaced') delete aside.needsReview;
        H.dismiss(drafts, doc);
      }}>{M.buttons.discard_aside}</button>
    </div>
  );

  // The steps edit shared drafts. A change invalidates a document tick immediately,
  // and the controls must also update when the clinician puts the original value back.
  const stepTouched = (changed: boolean) => {
    if (changed) {
      setAttested(false);
      redraw((n) => n + 1);
    }
    onTouch();
  };
  const touched = () => {
    setAttested(false);
    onTouch();
  };
  const setText = (next: string) => {
    // Kept for THIS generation only (ruling a5), with what the editor opened with.
    drafts.documents[doc] = { text: next, opened: drafts.documents[doc]?.opened ?? next, base: baseOf(view, doc), ...banner };
    setTextState(next);
    touched();
  };
  /** PART C's banner, which the server takes off the front of its text (finding 7). */
  const banner = doc === 'part_c' && d.banner ? { banner: d.banner } : {};
  /** What an edit starts from: the text on screen, without PART C's banner. */
  const startText = handEdited ? (d.final_text as string) : base;
  const toggleEditor = () => {
    if (text === null) {
      setText(startText);
      return;
    }
    // Closing: what was typed is set aside where it can be read. It is not sent.
    setAside(drafts, doc, drafts.documents[doc]);
    delete drafts.documents[doc];
    setTextState(null);
    redraw((n) => n + 1);
    touched();
    onTextChanged();
  };

  const confirm = () => {
    const ctx = { doc, docText: d.text, blocks: d.required_blocks };
    const sendEdit = (sentText: string, opened: string) => {
      // The server adds a canonical newline after checking its input limit.
      // Mirror stored_final only on an unchanged resubmission at that boundary.
      const canonical = handEdited && sentText === d.final_text && sentText.endsWith('\n')
        && Array.from(sentText).length === M.limits.document_chars + 1;
      onDecide({
        unit: doc, action: 'edit', edit: { text: canonical ? sentText.slice(0, -1) : sentText },
        ctx, typed: { text: sentText, opened, ...banner },
      });
    };
    if (editing) sendEdit(text as string, drafts.documents[doc]?.opened ?? startText);
    else if (handEdited) sendEdit(d.final_text as string, d.final_text as string);   // the edited text on screen, as itself: nothing typed
    else onDecide({ unit: doc, action: 'accept', ctx });
  };

  return (
    <section className="document" data-doc={doc} aria-label={title}>
      <h3>{title}</h3>
      {wasReset && (
        <p className="warn">{wasReset === 'rejected' ? M.screen.reset_notice_rejected : M.screen.reset_notice}</p>
      )}
      {d.state === null && <p className="draft-tag">{M.screen.draft_tag}</p>}
      {decided && <p className="held">{M.screen.held}</p>}
      {d.state?.action === 'rejected' && <p className="warn">{M.screen.rejected}</p>}
      {blocked && <p className="warn">{M.screen.part_c_blocked}</p>}
      <Warnings doc={doc} docText={d.text} warnings={view.warnings} />
      {view.units[UNIT_5A].edited && <p className="warn">{M.screen.medicines_recheck}</p>}
      {hasDirectionControl(text ?? shown) && <p className="warn">{M.screen.direction_warning}</p>}

      {editing ? (
        <>
          {/* The step units stay on screen, with their controls, above the editor. */}
          {renderUnit && stepBlocks(d).map((b) => <div key={b.unit}>{renderUnit(b.unit, b.block, stepTouched)}</div>)}
          <div className="editor">
            <p>{M.screen.editor_note}</p>
            <ul className="required-blocks">
              {/* Keyed by place: two "Held back" pointers of one document share the block's word. */}
              {d.required_blocks.map((b) => (
                <li key={`${b.start_line}-${b.end_line}`}>{fmt(M.blocks.list_item, { block: blockName(b, doc, d.text) })}</li>
              ))}
            </ul>
            <textarea className="notes doc-editor" rows={24} aria-label={title} value={visibleDirection(text as string)} disabled={busy}
              onChange={(e) => {
                setText(readDirection(e.target.value));
                onTextChanged();
              }} />
            <p>
              <button type="button" className="secondary" disabled={busy}
                onClick={() => {
                  setText(base);
                  onTextChanged();
                }}>
                {M.buttons.restart_edit}
              </button>{' '}
              <span className="muted">{M.screen.restart_note}</span>
            </p>
          </div>
        </>
      ) : renderUnit && d.blocks ? (
        segmentsOf(shown, d).map((seg, i) => (seg.kind === 'text'
          ? <pre key={i} className="doc-text">{visibleDirection(seg.lines.join('\n'))}</pre>
          : <div key={seg.unit}>{renderUnit(seg.unit, seg.lines, stepTouched)}</div>))
      ) : (
        <pre className="doc-text">{visibleDirection(shown)}</pre>
      )}

      {holdFirst && holdBlock}
      <UnsentText unsent={drafts.unsent[doc]} busy={busy} marked={markedHere} onDismiss={() => {
        touched();
        H.announce(drafts);           // (d) a hold ended: every held control is worked out again
      }} />
      {notice && <p className="error" role="alert">{notice}</p>}
      {/* Finding 1: this document's last decision was refused, or a newer view left it unclear. Beside its
          own refusal sentence it shows only the control (decision 45); otherwise H4 says what to do. */}
      {!holdFirst && holdBlock}

      {view.documents_open && (
        <div className="controls">
          {((doc === 'part_b' && summaryRejected) || (doc === 'part_a' && letterApproved)
            || (doc === 'part_c' && summaryRejected && letterApproved)) && <p className="warn">{M.screen.gp_only}</p>}
          {heldElsewhere && saysWhy && (
            <div className="warn" role="alert">
              {medicines && <p>{M.screen.pending_medicines}</p>}
              {advice && <p>{M.screen.pending_advice}</p>}
              {documents.length > 0 && <p>{fmt(M.screen.pending_documents, { documents: listOfDocs(documents) })}</p>}
              {displaced.length > 0 && <p>{fmt(M.screen.displaced_documents, { documents: listOfDocs(displaced) })}</p>}
              {displacedAdvice && <p>{M.screen.displaced_advice}</p>}
              {unanswered && <p>{M.screen.unanswered_waiting}</p>}
              {redecided.length > 0 && <p>{fmt(M.screen.redecide_elsewhere, { units: listOfUnits(redecided) })}</p>}
            </div>
          )}
          {finalOnReject && !holdConfirm && <p className="last-decision">{M.screen.last_decision}</p>}
          <button type="button" className="secondary" disabled={busy || blocked}
            onClick={toggleEditor}>{editing ? M.buttons.close_editor : M.buttons.edit_document}</button>
          <div className="confirm-group">
            {last && !finalOnReject && !holdConfirm && <p className="last-decision">{M.screen.last_decision}</p>}
            <label className="attest">
              <input type="checkbox" checked={attested} disabled={busy || blocked || holdConfirm}
                onChange={(e) => setAttested(e.target.checked)} />
              {' '}{M.screen.attest_document}
            </label>
            <button type="button" className="primary" disabled={busy || blocked || holdConfirm || !attested} onClick={confirm}>
              {M.buttons.confirm_document}
            </button>
          </div>
          <button type="button" className="danger" disabled={busy || holdReject}
            onClick={() => onDecide({ unit: doc, action: 'reject' })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
