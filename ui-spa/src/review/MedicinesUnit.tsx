import { useState } from 'react';

import { payloadOf, rowKey, rowsFromView } from './drafts';
import type { Sent } from './drafts';
import { M, checkSentences, confirmedReasonSentences, fmt, hasUnknownReason, LIMIT_VARS, markSentences } from './text';
import type { RefusalContext } from './text';
import { TEXT_FIELDS, UNIT_5A } from './types';
import type { Entry, JobDrafts, MedicinesDraft, ReviewView, Row, UnitKey } from './types';
import { LINE_ID } from './validate';

export interface Outgoing {
  unit: UnitKey;
  action: 'accept' | 'edit' | 'reject';
  edit?: unknown;
  ctx?: RefusalContext;
  /** What was sent, so a later view can be compared with it if the answer is lost. */
  sent: Sent;
}

interface Props {
  view: ReviewView;
  /** The block as PART A prints it. */
  blockLines: string[];
  drafts: JobDrafts;
  locked: boolean;
  busy: boolean;
  notice: string | null;
  /** Something on screen changed: a decision waiting to be sent is no longer what is shown. */
  onTouch: () => void;
  onDecide: (out: Outgoing) => void;
}

/**
 * 5a, the medicines list, where it sits in PART A. Each marked entry needs its own act:
 * the tick, a change or a removal (ADR-013 decision 9). The server decides what is
 * recorded; this component only builds the list it is asked to record.
 *
 * WHAT IS ATTESTED IS WHAT IS SENT (Codex round 1, finding 2). The decision is built from
 * what is on screen when the button is pressed. Field edits exist only while the editor
 * is open, where they are shown; closing the editor DISCARDS them. The confirm ticks are
 * always on screen and are kept. Any change to what is shown clears the attestation tick.
 */
export function MedicinesUnit({ view, blockLines, drafts, locked, busy, notice, onTouch, onDecide }: Props) {
  const unit = view.units[UNIT_5A];
  const pristine = (): MedicinesDraft =>
    ({ status: unit.discharge_status, rows: rowsFromView(view), editing: false, base: unit.sha256 });
  const [draft, setDraftState] = useState<MedicinesDraft>(() => drafts.medicines ?? pristine());
  const [attested, setAttested] = useState(false);
  const editing = draft.editing;

  const setDraft = (next: MedicinesDraft) => {
    drafts.medicines = next;           // kept for THIS generation only (ruling a5)
    setDraftState(next);
    setAttested(false);
    onTouch();
  };
  const setRow = (key: string, patch: Partial<Row>) =>
    setDraft({ ...draft, rows: draft.rows.map((r) => (r.key === key ? { ...r, ...patch } : r)) });

  const toggleEditor = () => {
    if (!editing) {
      setDraft({ ...draft, editing: true });
      return;
    }
    // Closing: the field edits go. The ticks of entries that are still there stay.
    const ticks = new Map(draft.rows.map((r) => [r.key, r.confirmed]));
    const fresh = pristine();
    setDraft({ ...fresh, rows: fresh.rows.map((r) => ({ ...r, confirmed: ticks.get(r.key) ?? r.confirmed })) });
  };

  const entryOf = (row: Row): Entry | undefined => unit.entries.find((e, i) => rowKey(e.entry_id, i) === row.key);

  const confirm = () => {
    const payload = payloadOf(draft);
    const base = payloadOf(pristine());
    if (JSON.stringify(payload) === JSON.stringify(base)) {
      onDecide({
        unit: UNIT_5A, action: 'accept', ctx: { drugNames: unit.entries.map((e) => e.drug ?? '') },
        sent: { unit: UNIT_5A, action: 'accept', base: unit.sha256 },
      });
    } else {
      onDecide({
        unit: UNIT_5A, action: 'edit', edit: payload,
        ctx: { drugNames: payload.entries.map((e) => (typeof e.drug === 'string' ? e.drug : '')) },
        sent: { unit: UNIT_5A, action: 'edit', base: unit.sha256, list: payload },
      });
    }
  };

  const stateWord = unit.state && {
    accepted_unchanged: M.screen.step_confirmed, edited: M.screen.step_edited, rejected: M.screen.step_rejected,
  }[unit.state.action];
  const statusWords = M.medicines.status as Record<string, string>;
  const tagWords = M.medicines.tags as Record<string, string>;
  const fieldWords = M.medicines.fields as Record<string, string>;
  const roleWords = M.medicines.cite_roles as Record<string, string>;
  const stateWords: Record<string, string> = {
    confirmed: M.medicines.state_confirmed, edited: M.medicines.state_edited, added: M.medicines.state_added,
  };
  const off = locked || busy;
  let anyCites = false;
  let number = 0;

  return (
    <section className="unit" aria-label={M.medicines.heading} data-unit={UNIT_5A}>
      <h3>{M.medicines.heading}{stateWord && <span className="unit-state"> — {stateWord}</span>}</h3>
      <pre className="doc-text">{blockLines.join('\n')}</pre>

      {editing ? (
        <p>
          <label>
            {M.medicines.status_label}{' '}
            <select value={draft.status} disabled={off}
              onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
              {Object.entries(statusWords).map(([value, word]) => <option key={value} value={value}>{word}</option>)}
            </select>
          </label>
        </p>
      ) : (
        <p>{M.medicines.status_label} {statusWords[draft.status]}</p>
      )}
      {editing && <p className="muted">{fmt(M.medicines.hint_fields, LIMIT_VARS)} {M.medicines.hint_previous}</p>}

      <ol className="entries">
        {draft.rows.map((row) => {
          const entry = entryOf(row);
          if (row.removed) {
            return (
              <li key={row.key} className="entry entry-removed">
                <p>{row.drug} — {M.medicines.state_removed}</p>
                <button type="button" className="secondary" disabled={off}
                  onClick={() => setRow(row.key, { removed: false })}>{M.buttons.put_back}</button>
              </li>
            );
          }
          number += 1;
          const marked = !!entry && entry.marks.length > 0;
          // A citation is shown only with a well-formed line id; any other id is not shown.
          const cites = entry && entry.clinician !== 'added'
            ? entry.cites.map((c) => ({ ...c, lines: (c.lines ?? []).filter((l) => LINE_ID.test(l)) })).filter((c) => c.lines.length > 0)
            : null;
          if (cites) anyCites = true;
          const unknown = !!entry && hasUnknownReason(entry);
          const reasons = entry ? [...confirmedReasonSentences(entry), ...checkSentences(entry)] : [];
          if (unknown && !marked) reasons.push(M.medicines.unknown_reason);
          const tickId = `confirm-${row.key}`;
          return (
            <li key={row.key} className={`entry ${marked ? 'entry-marked' : ''}`}>
              <p className="entry-head">
                <strong>{fmt(M.medicines.entry, { n: number })}{row.drug ? `: ${row.drug}` : ''}</strong>
                {entry?.clinician && <span className="muted"> — {stateWords[entry.clinician]}</span>}
                {!entry && <span className="muted"> — {M.medicines.state_added}</span>}
              </p>
              {editing && (
                <div className="entry-fields">
                  {TEXT_FIELDS.map((f) => (
                    <label key={f}>
                      {fieldWords[f]}
                      <input type="text" value={row[f]} disabled={off}
                        onChange={(e) => setRow(row.key, { [f]: e.target.value })} />
                    </label>
                  ))}
                  <label>
                    {M.medicines.tag_label}
                    <select value={row.tag} disabled={off}
                      onChange={(e) => setRow(row.key, { tag: e.target.value })}>
                      {Object.entries(tagWords).map(([value, word]) => <option key={value} value={value}>{word}</option>)}
                    </select>
                  </label>
                  <button type="button" className="secondary" disabled={off}
                    onClick={() => setRow(row.key, { removed: true })}>{M.buttons.remove_entry}</button>
                </div>
              )}
              {marked && entry && (
                <div className="marked">
                  <p>{M.medicines.marked_entry}</p>
                  <ul>
                    {markSentences(entry).map((s) => <li key={s}>{s}</li>)}
                    {unknown && <li>{M.medicines.unknown_reason}</li>}
                  </ul>
                  <label htmlFor={tickId}>
                    <input id={tickId} type="checkbox" checked={row.confirmed} disabled={off}
                      onChange={(e) => setRow(row.key, { confirmed: e.target.checked })} />
                    {' '}{M.medicines.confirm_tick}
                  </label>
                </div>
              )}
              {reasons.length > 0 && <ul className="checks">{reasons.map((s) => <li key={s}>{s}</li>)}</ul>}
              {cites && (
                <div className="cites">
                  <p className="muted">{M.medicines.cites_heading}</p>
                  {cites.length === 0 ? <p>{M.medicines.cites_none}</p> : (
                    <ul>
                      {cites.map((c, i) => (
                        <li key={i}>
                          {fmt(c.quote ? M.medicines.cite : M.medicines.cite_no_quote, {
                            role: roleWords[c.role], lines: c.lines.join(', '), quote: c.quote ?? '',
                          })}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {anyCites && <p className="muted">{M.medicines.cites_note}</p>}

      {notice && <p className="error" role="alert">{notice}</p>}

      {!locked && (
        <div className="controls">
          {/* The button says what it does: closing this editor discards its field edits. */}
          <button type="button" className="secondary" disabled={busy}
            onClick={toggleEditor}>{editing ? M.buttons.discard_changes : M.buttons.edit_medicines}</button>
          {editing && (
            <button type="button" className="secondary" disabled={busy}
              onClick={() => {
                // Rows are never dropped from a draft (a removed one is kept, marked), so
                // the row count is a key no other row of this draft has.
                setDraft({ ...draft, rows: [...draft.rows, {
                  key: `new-${draft.rows.length}`, entry_id: null, drug: '', tag: 'new', dose: '', route: '', frequency: '',
                  previous_dose: '', previous_frequency: '', confirmed: false, removed: false,
                }] });
              }}>{M.buttons.add_entry}</button>
          )}
          <label className="attest">
            <input type="checkbox" checked={attested} disabled={busy} onChange={(e) => setAttested(e.target.checked)} />
            {' '}{M.screen.attest_medicines}
          </label>
          <button type="button" className="primary" disabled={busy || !attested} onClick={confirm}>
            {M.buttons.confirm_medicines}
          </button>
          <button type="button" className="danger" disabled={busy}
            onClick={() => onDecide({
              unit: UNIT_5A, action: 'reject', sent: { unit: UNIT_5A, action: 'reject', base: unit.sha256 },
            })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
