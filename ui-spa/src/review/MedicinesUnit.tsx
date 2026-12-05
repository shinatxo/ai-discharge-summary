import { useState } from 'react';

import { M, checkSentences, confirmedReasonSentences, fmt, LIMIT_VARS, markSentences } from './text';
import type { RefusalContext } from './text';
import { TEXT_FIELDS, UNIT_5A } from './types';
import type { Entry, JobDrafts, MedicinesDraft, MedicinesUnit as Unit, Row, UnitKey } from './types';

export interface Outgoing {
  unit: UnitKey;
  action: 'accept' | 'edit' | 'reject';
  edit?: unknown;
  ctx?: RefusalContext;
  /** What the clinician typed, kept read-only if the request is overtaken. */
  unsent?: string;
}

interface Props {
  unit: Unit;
  /** The block as PART A prints it. */
  blockLines: string[];
  drafts: JobDrafts;
  locked: boolean;
  busy: boolean;
  notice: string | null;
  onDecide: (out: Outgoing) => void;
}

const keyOf = (entry: Entry, index: number) => entry.entry_id ?? `added-${index}`;

export function rowsFromView(unit: Unit): Row[] {
  return unit.entries.map((e, i) => ({
    key: keyOf(e, i),
    entry_id: e.entry_id,
    drug: e.drug ?? '',
    tag: e.tag,
    dose: e.dose ?? '',
    route: e.route ?? '',
    frequency: e.frequency ?? '',
    previous_dose: e.previous_dose ?? '',
    previous_frequency: e.previous_frequency ?? '',
    confirmed: e.clinician === 'confirmed',
    removed: false,
  }));
}

/** The 5a edit the server accepts: the FINAL list, in order, and the discharge status
 *  (ADR-013 decision 7). A generated entry that is left out is removed. */
export function payloadOf(draft: MedicinesDraft) {
  return {
    discharge_status: draft.status,
    entries: draft.rows.filter((r) => !r.removed).map((r) => {
      const row: Record<string, unknown> = { entry_id: r.entry_id, tag: r.tag };
      for (const f of TEXT_FIELDS) row[f] = r[f].trim() === '' ? null : r[f];
      if (r.entry_id !== null) row.confirmed = r.confirmed;
      return row;
    }),
  };
}

/**
 * 5a, the medicines list, where it sits in PART A. Each marked entry needs its own act:
 * the tick, a change or a removal (ADR-013 decision 9). The server decides what is
 * recorded; this component only builds the list it is asked to record.
 */
export function MedicinesUnit({ unit, blockLines, drafts, locked, busy, notice, onDecide }: Props) {
  const [draft, setDraftState] = useState<MedicinesDraft>(
    () => drafts.medicines ?? { status: unit.discharge_status, rows: rowsFromView(unit) });
  const [editing, setEditing] = useState(() => drafts.medicines !== undefined);
  const [attested, setAttested] = useState(false);

  const setDraft = (next: MedicinesDraft) => {
    drafts.medicines = next;           // kept for THIS generation only (ruling a5)
    setDraftState(next);
  };
  const setRow = (key: string, patch: Partial<Row>) =>
    setDraft({ ...draft, rows: draft.rows.map((r) => (r.key === key ? { ...r, ...patch } : r)) });

  const entryOf = (row: Row): Entry | undefined => unit.entries.find((e, i) => keyOf(e, i) === row.key);

  const confirm = () => {
    const payload = payloadOf(draft);
    const base = payloadOf({ status: unit.discharge_status, rows: rowsFromView(unit) });
    if (JSON.stringify(payload) === JSON.stringify(base)) {
      onDecide({ unit: UNIT_5A, action: 'accept', ctx: { drugNames: unit.entries.map((e) => e.drug ?? '') } });
    } else {
      onDecide({
        unit: UNIT_5A, action: 'edit', edit: payload,
        ctx: { drugNames: payload.entries.map((e) => (typeof e.drug === 'string' ? e.drug : '')) },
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
            <select value={draft.status} disabled={locked || busy}
              onChange={(e) => setDraft({ ...draft, status: e.target.value })}>
              {Object.entries(statusWords).map(([value, word]) => <option key={value} value={value}>{word}</option>)}
            </select>
          </label>
        </p>
      ) : (
        <p>{M.medicines.status_label} {statusWords[draft.status] ?? draft.status}</p>
      )}
      {editing && <p className="muted">{fmt(M.medicines.hint_fields, LIMIT_VARS)} {M.medicines.hint_previous}</p>}

      <ol className="entries">
        {draft.rows.map((row) => {
          const entry = entryOf(row);
          if (row.removed) {
            return (
              <li key={row.key} className="entry entry-removed">
                <p>{row.drug} — {M.medicines.state_removed}</p>
                <button type="button" className="secondary" disabled={locked || busy}
                  onClick={() => setRow(row.key, { removed: false })}>{M.buttons.put_back}</button>
              </li>
            );
          }
          number += 1;
          const marked = !!entry && entry.marks.length > 0;
          const cites = entry && entry.clinician !== 'added' ? entry.cites : null;
          if (cites) anyCites = true;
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
                      <input type="text" value={row[f]} disabled={locked || busy}
                        onChange={(e) => setRow(row.key, { [f]: e.target.value })} />
                    </label>
                  ))}
                  <label>
                    {M.medicines.tag_label}
                    <select value={row.tag} disabled={locked || busy}
                      onChange={(e) => setRow(row.key, { tag: e.target.value })}>
                      {Object.entries(tagWords).map(([value, word]) => <option key={value} value={value}>{word}</option>)}
                    </select>
                  </label>
                  <button type="button" className="secondary" disabled={locked || busy}
                    onClick={() => setRow(row.key, { removed: true })}>{M.buttons.remove_entry}</button>
                </div>
              )}
              {marked && entry && (
                <div className="marked">
                  <p>{M.medicines.marked_entry}</p>
                  <ul>{markSentences(entry).map((s) => <li key={s}>{s}</li>)}</ul>
                  <label htmlFor={tickId}>
                    <input id={tickId} type="checkbox" checked={row.confirmed} disabled={locked || busy}
                      onChange={(e) => setRow(row.key, { confirmed: e.target.checked })} />
                    {' '}{M.medicines.confirm_tick}
                  </label>
                </div>
              )}
              {entry && confirmedReasonSentences(entry).length + checkSentences(entry).length > 0 && (
                <ul className="checks">
                  {[...confirmedReasonSentences(entry), ...checkSentences(entry)].map((s) => <li key={s}>{s}</li>)}
                </ul>
              )}
              {cites && (
                <div className="cites">
                  <p className="muted">{M.medicines.cites_heading}</p>
                  {cites.length === 0 ? <p>{M.medicines.cites_none}</p> : (
                    <ul>
                      {cites.map((c, i) => (
                        <li key={i}>
                          {fmt(c.quote ? M.medicines.cite : M.medicines.cite_no_quote, {
                            role: roleWords[c.role] ?? c.role, lines: (c.lines ?? []).join(', '), quote: c.quote ?? '',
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
          <button type="button" className="secondary" aria-pressed={editing} disabled={busy}
            onClick={() => setEditing(!editing)}>{M.buttons.edit_medicines}</button>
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
            onClick={() => onDecide({ unit: UNIT_5A, action: 'reject' })}>{M.buttons.reject}</button>
        </div>
      )}
    </section>
  );
}
