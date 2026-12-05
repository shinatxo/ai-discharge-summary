import { useState } from 'react';
import type { ReactNode } from 'react';

import type { Outgoing } from './MedicinesUnit';
import { copyText, downloadText } from './release';
import { M, blockName, docTitle, fmt, partCBlocked } from './text';
import { DOCS } from './types';
import type { DocKey, DocumentUnit, JobDrafts, ReviewView, StepKey } from './types';
import { Warnings } from './Warnings';

interface Props {
  doc: DocKey;
  view: ReviewView;
  drafts: JobDrafts;
  busy: boolean;
  notice: string | null;
  /** A step change removed this document's decision (ADR-013 decision 6). */
  wasReset: boolean;
  /** PART A only: the two step units, drawn where their blocks sit in the text. */
  renderUnit?: (unit: StepKey, blockLines: string[]) => ReactNode;
  onDecide: (out: Outgoing) => void;
}

/** PART C's draft banner is not part of the leaflet: an edit starts below it, and the
 *  released text never has it (ADR-013 decision 4). */
export function bodyOf(d: DocumentUnit): string {
  return d.banner && d.text.startsWith(d.banner) ? d.text.slice(d.banner.length).replace(/^\n+/, '') : d.text;
}

/** The lines a clinician's final text has that the generated text does not: what a step
 *  change would lose (carried 5). Display only; nothing is rendered from it. */
export function editedLines(d: DocumentUnit): string[] {
  if (d.final_text === null) return [];
  const generated = new Set(bodyOf(d).split('\n'));
  return d.final_text.split('\n').filter((line) => line.trim() !== '' && !generated.has(line));
}

function indexOfBlock(lines: string[], block: string[]): number | null {
  const hits: number[] = [];
  for (let i = 0; i + block.length <= lines.length; i += 1) {
    if (block.every((line, j) => lines[i + j] === line)) hits.push(i);
  }
  return hits.length === 1 ? hits[0] : null;
}

type Segment = { kind: 'text'; lines: string[] } | { kind: 'unit'; unit: StepKey; lines: string[] };

/** PART A's text cut at the two step blocks. The blocks are found by their own lines (the
 *  view gives their range in the draft), never re-rendered here. A block that cannot be
 *  found exactly once is drawn before the text, so its unit is never lost. */
function segmentsOf(shown: string, d: DocumentUnit): Segment[] {
  const lines = shown.split('\n');
  const draft = d.text.split('\n');
  const found: { unit: StepKey; at: number | null; block: string[] }[] = [];
  for (const [unit, range] of Object.entries(d.blocks ?? {}) as [StepKey, { start_line: number; end_line: number }][]) {
    const block = draft.slice(range.start_line, range.end_line);
    found.push({ unit, block, at: indexOfBlock(lines, block) });
  }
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
 * released text carries the print marker; the print rule hides everything else.
 */
export function DocumentPanel({ doc, view, drafts, busy, notice, wasReset, renderUnit, onDecide }: Props) {
  const d = view.units[doc];
  const base = bodyOf(d);
  const [text, setTextState] = useState(
    () => drafts.documents[doc] ?? (d.state?.action === 'edited' && d.final_text !== null ? d.final_text : base));
  const [editing, setEditing] = useState(() => drafts.documents[doc] !== undefined);
  const [attested, setAttested] = useState(false);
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
  const setText = (next: string) => {
    drafts.documents[doc] = next;        // kept for THIS generation only (ruling a5)
    setTextState(next);
  };
  const decided = d.state !== null && d.state.action !== 'rejected' && d.final_text !== null;
  const shown = decided ? (d.final_text as string) : d.text;
  const blocked = doc === 'part_c' && partCBlocked(view);
  const others = DOCS.filter((x) => x !== doc).map((x) => view.units[x].state);
  const othersDecided = others.every((s) => s !== null);
  // The decision that flips the row (ADR-013 decision 5): the last one, whenever any
  // document is then not rejected. If another document stands, even a Reject flips it.
  const anyActionFlips = othersDecided && others.some((s) => s !== null && s.action !== 'rejected');
  const onlyConfirmFlips = othersDecided && !anyActionFlips;
  const unsent = drafts.unsent[doc];

  const confirm = () => {
    const ctx = { doc, docText: d.text };
    if (editing) onDecide({ unit: doc, action: 'edit', edit: { text }, unsent: text, ctx });
    else onDecide({ unit: doc, action: 'accept', ctx });
  };

  return (
    <section className="document" data-doc={doc} aria-label={title}>
      <h3>{title}</h3>
      {wasReset && <p className="warn">{M.screen.reset_notice}</p>}
      {d.state === null && <p className="draft-tag">{M.screen.draft_tag}</p>}
      {decided && <p className="held">{M.screen.held}</p>}
      {d.state?.action === 'rejected' && <p className="warn">{M.screen.rejected}</p>}
      {blocked && <p className="warn">{M.screen.part_c_blocked}</p>}
      <Warnings doc={doc} docText={d.text} warnings={view.warnings} />

      {editing ? (
        <div className="editor">
          <p>{M.screen.editor_note}</p>
          <ul className="required-blocks">
            {d.required_blocks.map((b) => (
              <li key={b}>{fmt(M.blocks.list_item, { block: blockName(b, doc, d.text) })}</li>
            ))}
          </ul>
          <textarea className="notes doc-editor" rows={24} aria-label={title} value={text} disabled={busy}
            onChange={(e) => setText(e.target.value)} />
          <p>
            <button type="button" className="secondary" disabled={busy} onClick={() => setText(base)}>
              {M.buttons.restart_edit}
            </button>{' '}
            <span className="muted">{M.screen.restart_note}</span>
          </p>
        </div>
      ) : renderUnit && d.blocks ? (
        segmentsOf(shown, d).map((seg, i) => (seg.kind === 'text'
          ? <pre key={i} className="doc-text">{seg.lines.join('\n')}</pre>
          : <div key={seg.unit}>{renderUnit(seg.unit, seg.lines)}</div>))
      ) : (
        <pre className="doc-text">{shown}</pre>
      )}

      {unsent !== undefined && (
        <div className="unsent">
          <p>{M.screen.unsent}</p>
          <pre className="doc-text">{unsent}</pre>
        </div>
      )}

      {notice && <p className="error" role="alert">{notice}</p>}

      {view.documents_open && (
        <div className="controls">
          {anyActionFlips && <p className="last-decision">{M.screen.last_decision}</p>}
          <button type="button" className="secondary" aria-pressed={editing} disabled={busy || blocked}
            onClick={() => setEditing(!editing)}>{M.buttons.edit_document}</button>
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
