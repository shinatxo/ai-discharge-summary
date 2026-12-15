import { useState } from 'react';
import type { ReactNode } from 'react';

import { baseOf, bodyOf, canEditDocument, partCBlocked, setAside } from './drafts';
import type { Outgoing } from './MedicinesUnit';
import { copyText, downloadText } from './release';
import { M, blockName, docTitle, fmt } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, DocumentUnit, JobDrafts, ReviewView, StepKey } from './types';
import { UnsentText } from './UnsentText';
import { Warnings } from './Warnings';

interface Props {
  doc: DocKey;
  view: ReviewView;
  drafts: JobDrafts;
  busy: boolean;
  notice: string | null;
  /** A step change removed this document's decision (ADR-013 decision 6): which kind. */
  wasReset: 'confirmed' | 'rejected' | null;
  /** PART A only: the two step units, drawn where their blocks sit in the text. */
  renderUnit?: (unit: StepKey, blockLines: string[]) => ReactNode;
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

/**
 * One document of the review.
 *
 * THE GATE (ADR-013 decisions 5 and 14). Copy and Download are rendered where the view's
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
export function DocumentPanel({ doc, view, drafts, busy, notice, wasReset, renderUnit, onTouch, onTextChanged, onDecide }: Props) {
  const d = view.units[doc];
  const base = bodyOf(d);
  const editable = canEditDocument(view, doc);
  const [text, setTextState] = useState<string | null>(() => (editable ? drafts.documents[doc]?.text ?? null : null));
  const [attested, setAttested] = useState(false);
  const [, redraw] = useState(0);
  const title = docTitle(doc);

  // ---- released: the gate's answer, and nothing else, decides ----
  if (d.can_release === true) {
    const finalText = d.final_text;
    return (
      <section className="document" data-doc={doc} aria-label={title}>
        <h3>{title}</h3>
        {typeof finalText === 'string' ? (
          <>
            <div className="controls">
              <button type="button" className="primary" onClick={() => void copyText(finalText)}>{M.buttons.copy}</button>
              <button type="button" className="primary"
                onClick={() => downloadText(finalText, M.documents[doc].file)}>{M.buttons.download}</button>
            </div>
            <pre className="doc-text" data-print="release">{finalText}</pre>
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
  const others = DOCS.filter((x) => x !== doc).map((x) => view.units[x].state);
  const othersDecided = others.every((s) => s !== null);
  // The decision that flips the row (ADR-013 decision 5): the last one, whenever any
  // document is then not rejected. If another document stands, even a Reject flips it.
  const anyActionFlips = othersDecided && others.some((s) => s !== null && s.action !== 'rejected');
  const onlyConfirmFlips = othersDecided && !anyActionFlips;

  const touched = () => {
    setAttested(false);
    onTouch();
  };
  const setText = (next: string) => {
    // Kept for THIS generation only (ruling a5), with what the editor opened with.
    drafts.documents[doc] = { text: next, opened: drafts.documents[doc]?.opened ?? next, base: baseOf(view, doc) };
    setTextState(next);
    touched();
  };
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
    const sendEdit = (sentText: string, opened: string) => onDecide({
      unit: doc, action: 'edit', edit: { text: sentText }, ctx, typed: { text: sentText, opened },
    });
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

      {editing ? (
        <>
          {/* The step units stay on screen, with their controls, above the editor. */}
          {renderUnit && stepBlocks(d).map((b) => <div key={b.unit}>{renderUnit(b.unit, b.block)}</div>)}
          <div className="editor">
            <p>{M.screen.editor_note}</p>
            <ul className="required-blocks">
              {/* Keyed by place: two "Held back" pointers of one document share the block's word. */}
              {d.required_blocks.map((b) => (
                <li key={`${b.start_line}-${b.end_line}`}>{fmt(M.blocks.list_item, { block: blockName(b, doc, d.text) })}</li>
              ))}
            </ul>
            <textarea className="notes doc-editor" rows={24} aria-label={title} value={text as string} disabled={busy}
              onChange={(e) => {
                setText(e.target.value);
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
          ? <pre key={i} className="doc-text">{seg.lines.join('\n')}</pre>
          : <div key={seg.unit}>{renderUnit(seg.unit, seg.lines)}</div>))
      ) : (
        <pre className="doc-text">{shown}</pre>
      )}

      <UnsentText unsent={drafts.unsent[doc]} />

      {notice && <p className="error" role="alert">{notice}</p>}

      {view.documents_open && (
        <div className="controls">
          {anyActionFlips && <p className="last-decision">{M.screen.last_decision}</p>}
          <button type="button" className="secondary" disabled={busy || blocked}
            onClick={toggleEditor}>{editing ? M.buttons.close_editor : M.buttons.edit_document}</button>
          <div className="confirm-group">
            {onlyConfirmFlips && <p className="last-decision">{M.screen.last_decision}</p>}
            <label className="attest">
              <input type="checkbox" checked={attested} disabled={busy || blocked}
                onChange={(e) => setAttested(e.target.checked)} />
              {' '}{M.screen.attest_document}
            </label>
            <button type="button" className="primary" disabled={busy || blocked || !attested} onClick={confirm}>
              {M.buttons.confirm_document}
            </button>
          </div>
          <button type="button" className="danger" disabled={busy}
            onClick={() => onDecide({ unit: doc, action: 'reject' })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
