import { useState } from 'react';

import {
  listOnScreen, medicinesChanged, newRowKey, payloadOf, rowKey, rowsFromView, rowsNamedTwice, sameName, snapshotOf, unitBaseOf,
} from './drafts';
import { shown, typed, visibleDirection } from './hidden';
import * as H from './holds';
import { M, cannotBeConfirmed, checkSentences, confirmedReasonSentences, fmt, hasUnknownReason, LIMIT_VARS, markSentences, stillTrueOf } from './text';
import type { RefusalContext } from './text';
import { DUPLICATE_DRUG, TEXT_FIELDS, UNIT_5A } from './types';
import type { Cite, Entry, JobDrafts, MedicinesDraft, ReviewView, Row, Typed, UnitKey } from './types';
import { LINE_ID } from './validate';

export interface Outgoing {
  unit: UnitKey;
  action: 'accept' | 'edit' | 'reject';
  edit?: unknown;
  ctx?: RefusalContext;
  onMarks?: (detail: Record<string, unknown>) => void;
  /** For an edit of a document or of the advice from an open editor: the text that is sent,
   *  and what the editor opened with. If the answer is lost, or never heard, what was typed
   *  is kept on screen, read-only. */
  typed?: Typed;
}

interface Props {
  view: ReviewView;
  /** The block as PART A prints it. */
  blockLines: string[];
  drafts: JobDrafts;
  locked: boolean;
  busy: boolean;
  notice: string | null;
  /** `notice` is a refusal's sentence (decision 45): a list to decide again shows no second alert. */
  refusal: boolean;
  /** Something on screen changed: a decision waiting to be sent is no longer what is shown. */
  onTouch: (changed: boolean) => void;
  /** The medicines list on the screen changed: a field, a tick, an entry removed, added or put
   *  back, a change word, the discharge status. A refusal that named entries of the list as it
   *  was sent no longer describes what is shown (Codex re-check 1 on PR #25, P1). */
  onListChanged: () => void;
  /** Discard changes was pressed, whether or not the list changed by it (Codex re-check 4 on PR #34, finding 2). */
  onDiscarded: () => void;
  onDecide: (out: Outgoing) => void;
}

/**
 * 5a, the medicines list, where it sits in PART A. Each marked entry needs its own act:
 * the tick, a change or a removal (ADR-013 decision 9). The server decides what is
 * recorded; this component only builds the list it is asked to record.
 *
 * WHAT IS ATTESTED IS WHAT IS SENT (Codex round 1, finding 2). The decision is built from
 * what is on screen when the button is pressed. Field edits exist only while the editor
 * is open, where they are shown; closing the editor DISCARDS them. Any change to what is
 * shown clears the attestation tick.
 *
 * A CONFIRM TICK IS BOUND TO WHAT IT WAS GIVEN AGAINST (Codex re-check 1, finding 1). It
 * is kept only while the entry has the values that were on screen when it was ticked: a
 * change to the entry clears it, removing the entry clears it, and closing the editor
 * keeps it only if the restored entry is the one that was ticked. Space at the ends of a
 * field is not a change (finding 9): values are compared as the server normalises them,
 * and so is the whole list when deciding between an accept and an edit.
 *
 * THE VIEW'S OWN TICK COMES BACK WITH ITS VALUES (Codex re-check 2, finding 8). An entry
 * the view records as confirmed was confirmed with exactly the view's values. Whenever the
 * row has those values again (the editor closed, a field typed back, the entry put back)
 * it is confirmed again; with any other value it is not.
 *
 * A TICK THE CLINICIAN TOOK OFF STAYS OFF (Codex re-check 3, finding 2). It needs a recorded
 * tick that has a checkbox, which no view of the server's has; if one does, the untick is
 * kept for that row until the clinician ticks it again or the editor starts again from a
 * new view. The view's own tick does not come back over it.
 *
 * A VALUE THE DRAFT WROTE THAT COULD NOT HAVE BEEN TYPED (W10 PR B; the author's rules and
 * rulings of 13 Dec 2026). An entry with the review's own mark has no confirm tick: it is
 * changed or removed. The editor never sends a value the clinician did not see: a hidden
 * character in a box is drawn as its control picture, one for one (hidden.ts), and the
 * state behind the box is what the picture stands for. And such an entry's values are
 * compared to the letter: the view gives a held field as the draft wrote it, so the same
 * text typed again without a tab at its end is a change, and is sent as one.
 */
export function MedicinesUnit({ view, blockLines, drafts, locked, busy, notice, refusal, onTouch, onListChanged, onDiscarded, onDecide }: Props) {
  const unit = view.units[UNIT_5A];
  const pristine = (): MedicinesDraft =>
    ({ status: unit.discharge_status, rows: rowsFromView(view), editing: false, base: unitBaseOf(view, UNIT_5A) });
  const [draft, setDraftState] = useState<MedicinesDraft>(() => drafts.medicines ?? pristine());
  const [attested, setAttested] = useState(false);
  const editing = draft.editing;
  const full = draft.rows.filter((r) => !r.removed).length >= M.limits.medicine_entries;
  /** The view's own ticks: each entry it records as confirmed, by what it was confirmed with. */
  const recorded = new Map(rowsFromView(view).filter((r) => r.confirmed).map((r) => [r.key, r.tickedFor]));

  const setDraft = (next: MedicinesDraft) => {
    // Opening the editor changes no entry, and closing it changes one only if a change is
    // discarded: so the list is compared, not the act.
    const changed = listOnScreen(next) !== listOnScreen(draft);
    drafts.medicines = next;           // kept for THIS generation only (ruling a5)
    setDraftState(next);
    setAttested(false);
    onTouch(changed);
    if (changed) onListChanged();
  };
  /** Change one entry. Its tick survives only if the entry is still what was ticked; and
   *  the view's own tick is there whenever the entry is as the view records it. */
  const setRow = (key: string, patch: Partial<Row>) =>
    setDraft({
      ...draft,
      rows: draft.rows.map((r) => {
        if (r.key !== key) return r;
        const next = { ...r, ...patch };
        const now = snapshotOf(next);
        const kept = !next.removed
          && ((next.confirmed && next.tickedFor === now) || (!next.unticked && recorded.get(key) === now));
        return { ...next, confirmed: kept, tickedFor: kept ? now : null,
          restoredFor: !next.removed && next.restoredFor === now ? now : undefined };
      }),
    });
  const setTick = (row: Row, ticked: boolean) =>
    setRow(row.key, { confirmed: ticked, tickedFor: ticked ? snapshotOf(row) : null, unticked: !ticked });

  const toggleEditor = () => {
    if (!editing) {
      setDraft({ ...draft, editing: true });
      return;
    }
    // Closing: the field edits go. A tick the clinician gave stays only where the restored
    // entry is the one that was ticked: a tick given against a changed dose does not move to
    // the old dose. The view's own tick comes back with the view's values (`r.confirmed`).
    // A tick the clinician took off stays off.
    const ticked = new Map(draft.rows.filter((r) => r.confirmed && !r.removed).map((r) => [r.key, r.tickedFor]));
    const off = new Set(draft.rows.filter((r) => r.unticked).map((r) => r.key));
    const fresh = pristine();
    setDraft({
      ...fresh,
      rows: fresh.rows.map((r) => {
        const kept = (r.confirmed && !off.has(r.key)) || ticked.get(r.key) === snapshotOf(r);
        return { ...r, confirmed: kept, tickedFor: kept ? snapshotOf(r) : null, unticked: off.has(r.key) };
      }),
    });
    onDiscarded();
  };

  const entryOf = (row: Row): Entry | undefined => unit.entries.find((e, i) => rowKey(e.entry_id, i) === row.key);

  const confirm = () => {
    if (!medicinesChanged(view, draft)) {
      onDecide({
        unit: UNIT_5A, action: 'accept', ctx: { drugNames: unit.entries.map((e) => e.drug ?? '') },
      });
    } else {
      const payload = payloadOf(draft);
      onDecide({
        unit: UNIT_5A, action: 'edit', edit: payload,
        ctx: { drugNames: payload.entries.map((e) => (typeof e.drug === 'string' ? e.drug : '')) },
        onMarks: (detail) => {
          // Server indices refer to the submitted list, which omits removed rows.
          const marked = new Set(Array.isArray(detail.entries) ? detail.entries : []);
          const held = new Set(Array.isArray(detail.not_typable) ? detail.not_typable : []);
          let index = -1;
          const rows = draft.rows.map((row) => {
            if (row.removed) return row;
            index += 1;
            const entry = entryOf(row);
            if (!marked.has(index) || held.has(index) || entry?.clinician !== 'edited'
                || cannotBeConfirmed(entry) || entry.marks.length) return row;
            return { ...row, restoredFor: snapshotOf(row) };
          });
          if (rows.some((r, i) => r !== draft.rows[i])) setDraft({ ...draft, rows });
        },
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
  // While the editor is open the duplicate check describes ITS rows; once saved, the server's check stands
  // (Codex re-check 1 on PR #34, re-check 5). So does every sentence about an entry's boxes (`stillTrueOf`).
  const twice = editing ? rowsNamedTwice(draft.rows) : null;
  let anyCites = false;
  let number = 0;

  return (
    <section className="unit" aria-label={M.medicines.heading} data-unit={UNIT_5A}>
      <h3>{M.medicines.heading}{stateWord && <span className="unit-state"> — {stateWord}</span>}</h3>
      <pre className="doc-text">{visibleDirection(blockLines.join('\n'))}</pre>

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
      {editing && full && <p className="warn">{fmt(M.medicines.full, LIMIT_VARS)}</p>}

      <ol className="entries">
        {draft.rows.map((row) => {
          const entry = entryOf(row);
          if (row.removed) {
            return (
              <li key={row.key} className="entry entry-removed">
                <p>{shown(row.drug)} — {M.medicines.state_removed}</p>
                <button type="button" className="secondary" disabled={off || full}
                  onClick={() => setRow(row.key, { removed: false })}>{M.buttons.put_back}</button>
              </li>
            );
          }
          number += 1;
          const restored = row.restoredFor === snapshotOf(row);
          const marked = !!entry && (entry.marks.length > 0 || restored);
          const held = !!entry && cannotBeConfirmed(entry);
          // A citation is shown only when every one of its line ids is well formed: a partly
          // withheld citation is not shown in part, as the server leaves it out whole. A citation
          // left out here, or by the server, is counted: with none shown, the entry says that the draft's
          // citations could not be found in the notes (Codex round 1 on PR #34, finding 6; decision 45).
          const cites = entry && entry.clinician !== 'added'
            ? entry.cites.filter((c): c is Cite & { lines: string[] } =>
              Array.isArray(c.lines) && c.lines.length > 0 && c.lines.every((l) => LINE_ID.test(l)))
            : null;
          const omitted = entry && cites ? entry.cites_omitted + entry.cites.length - cites.length : 0;
          if (cites) anyCites = true;
          const unknown = !!entry && hasUnknownReason(entry);
          const checked = entry && twice
            ? stillTrueOf({ ...entry, checks: entry.checks.filter((c) => c !== DUPLICATE_DRUG) }, row) : entry;
          // "Confirmed by you" is said of the values that were confirmed, and of no others: not beside a value being
          // typed over them (Codex re-check 3 on PR #34; decision 61, ruling 4). "Changed by you" stays true.
          const asConfirmed = entry?.clinician !== 'confirmed' || recorded.get(row.key) === snapshotOf(row);
          const reasons = checked ? [...confirmedReasonSentences(checked), ...checkSentences(checked)] : [];
          if (twice?.has(row.key)) reasons.push(M.medicines.checks.duplicate_drug);
          if (unknown && !marked) reasons.push(M.medicines.unknown_reason);
          // H7 (Codex re-check 4 on PR #34, finding 1; decisions 63 and 65). The marks, reasons and citations are the
          // draft's, about the medicine IT named. Where this entry's name is now another, saved or not, one sentence
          // above them all says which. An entry the draft wrote always shows the citations block, so there is always
          // something below. "More than once" is about the name now on the entry, so it stands above that sentence.
          const draftedAs = entry && cites && entry.draft_drug !== null && !sameName(row.drug, entry.draft_drug)
            ? entry.draft_drug : null;
          const twiceSays = M.medicines.checks.duplicate_drug;
          const above = draftedAs !== null && reasons.includes(twiceSays) ? [twiceSays] : [];
          const below = reasons.filter((s) => !above.includes(s));
          const tickId = `confirm-${row.key}`;
          return (
            <li key={row.key} className={`entry ${marked ? 'entry-marked' : ''}`}>
              <p className="entry-head">
                <strong>{fmt(M.medicines.entry, { n: number })}{row.drug ? `: ${shown(row.drug)}` : ''}</strong>
                {entry?.clinician && asConfirmed && <span className="muted"> — {stateWords[entry.clinician]}</span>}
                {!entry && <span className="muted"> — {M.medicines.state_added}</span>}
              </p>
              {editing && (
                <div className="entry-fields">
                  {TEXT_FIELDS.map((f) => (
                    <label key={f}>
                      {fieldWords[f]}
                      {/* What is drawn is what is sent: a picture in the box is its character. */}
                      <input type="text" value={shown(row[f])} disabled={off}
                        onChange={(e) => setRow(row.key, { [f]: typed(e.target.value) })} />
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
              {above.length > 0 && <ul className="checks">{above.map((s) => <li key={s}>{s}</li>)}</ul>}
              {draftedAs !== null && <p>{fmt(M.medicines.drafted_as, { drug: shown(draftedAs) })}</p>}
              {marked && entry && checked && (
                <div className="marked">
                  <p>{held ? M.medicines.marked_entry_not_typable : restored ? M.medicines.restored : M.medicines.marked_entry}</p>
                  {!restored && <ul>
                    {markSentences(checked).map((s) => <li key={s}>{s}</li>)}
                    {unknown && <li>{M.medicines.unknown_reason}</li>}
                  </ul>}
                  {/* No tick on an entry that cannot be confirmed as written. */}
                  {!held && (
                    <label htmlFor={tickId}>
                      <input id={tickId} type="checkbox" checked={row.confirmed} disabled={off}
                        onChange={(e) => setTick(row, e.target.checked)} />
                      {' '}{M.medicines.confirm_tick}
                    </label>
                  )}
                </div>
              )}
              {below.length > 0 && <ul className="checks">{below.map((s) => <li key={s}>{s}</li>)}</ul>}
              {cites && (
                <div className="cites">
                  <p className="muted">{M.medicines.cites_heading}</p>
                  {cites.length === 0 ? <p>{omitted > 0 ? M.medicines.cites_not_found : M.medicines.cites_none}</p> : (
                    <ul>
                      {cites.map((c, i) => (
                        <li key={i}>
                          {fmt(c.quote_state === 'shown' && c.quote !== null ? M.medicines.cite
                            : c.quote_state === 'did_not_match' ? M.medicines.cite_not_matched : M.medicines.cite_no_quote, {
                            role: roleWords[c.role], lines: c.lines.join(', '), quote: visibleDirection(c.quote ?? ''),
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
      {/* Finding 1's class: directly under the list, so "above" is the list. Dismiss clears the list's mark and
          nothing else: an open editor keeps its rows, and the pending-changes rule then holds finishing for
          them until they are confirmed or discarded (decision 48, R-C (3)). */}
      {H.marked(drafts, UNIT_5A) && !view.finalised && (
        <div className={refusal ? 'redecide' : 'warn redecide'} role={refusal ? undefined : 'alert'}>
          {!refusal && <p>{M.medicines.redecide}</p>}
          <button type="button" className="secondary" disabled={off} onClick={() => {
            onTouch(false);
            H.dismiss(drafts, UNIT_5A);
          }}>{M.buttons.discard_aside}</button>
        </div>
      )}
      {anyCites && <p className="muted">{M.medicines.cites_note}</p>}

      {notice && <p className="error" role="alert">{notice}</p>}

      {!locked && (
        <div className="controls">
          {/* The button says what it does: closing this editor discards its field edits. */}
          <button type="button" className="secondary" disabled={busy}
            onClick={toggleEditor}>{editing ? M.buttons.discard_changes : M.buttons.edit_medicines}</button>
          {editing && (
            <button type="button" className="secondary" disabled={busy || full}
              onClick={() => {
                // Rows are never dropped from a draft (a removed one is kept, marked), so
                // the row count is a key no other row of this draft has.
                setDraft({ ...draft, rows: [...draft.rows, {
                  key: newRowKey(draft.rows.length), entry_id: null, drug: '', tag: 'new', dose: '', route: '', frequency: '',
                  previous_dose: '', previous_frequency: '', confirmed: false, tickedFor: null, removed: false,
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
