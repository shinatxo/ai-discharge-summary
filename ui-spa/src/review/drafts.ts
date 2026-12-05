import { M } from './text';
import { pyRstrip, pyStrip } from './notesHash';
import { DOCS, TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, DocumentUnit, Entry, JobDrafts, MedicinesDraft, ReviewView, Row, Sent, UnitBase, UnitKey, UnitState } from './types';

export type { Sent } from './types';

/**
 * What the clinician has typed, and what happens to it (Codex round 1, class A; re-check 1).
 *
 * There is no draft that is not on screen. A draft lives in an OPEN editor; when the
 * editor closes, or what the draft was typed against changes, or the unit can no longer
 * be decided, typed text is SET ASIDE (shown read-only, never sent) and a medicines edit
 * is dropped.
 */

/** PART C's draft banner is not part of the leaflet: an edit starts below it, and the
 *  released text never has it (ADR-013 decision 4). */
export function bodyOf(d: DocumentUnit): string {
  return d.banner && d.text.startsWith(d.banner) ? d.text.slice(d.banner.length).replace(/^\n+/, '') : d.text;
}

export function partCBlocked(view: ReviewView): boolean {
  return M.rules.part_c_blocked_statuses.includes(view.units[UNIT_5A].discharge_status);
}

/** May this document be edited in this view at all? (round 1, finding 13) */
export function canEditDocument(view: ReviewView, doc: DocKey): boolean {
  return view.documents_open && !view.finalised && !(doc === 'part_c' && partCBlocked(view));
}

/** A unit's recorded decision as one comparable word: "seq:action", or "" for none. */
export function decisionKey(state: UnitState | null): string {
  return state ? `${state.seq}:${state.action}` : '';
}

/** What a document draft is typed against: three hashes and the document's decision. */
export function baseOf(view: ReviewView, doc: DocKey) {
  return {
    doc: view.units[doc].sha256, s5a: view.units[UNIT_5A].sha256, s5b: view.units[UNIT_5B].sha256,
    decision: decisionKey(view.units[doc].state),
  };
}

export function unitBaseOf(view: ReviewView, unit: typeof UNIT_5A | typeof UNIT_5B): UnitBase {
  return { sha: view.units[unit].sha256, decision: decisionKey(view.units[unit].state) };
}

// --- as the server normalises, so that only a change the server would see is a change ------------

/** One medicines field as the review function cleans it (review_render._clean): the ends
 *  stripped as Python strips them, and nothing left is null. */
export function normalField(value: string | null): string | null {
  if (value === null) return null;
  const stripped = pyStrip(value);
  return stripped === '' ? null : stripped;
}

/** A document's final text as the review function stores it (review_render.final_document):
 *  PART C without its banner, the end stripped, one newline. */
export function normalDocument(text: string, banner: string | undefined): string {
  const body = banner && text.startsWith(banner) ? text.slice(banner.length).replace(/^\n+/, '') : text;
  return `${pyRstrip(body)}\n`;
}

/** Advice as the review function cleans it (review_render.clean_advice). */
export function normalAdvice(text: string): string {
  return pyStrip(text).split('\n').map(pyRstrip).join('\n');
}

// --- the medicines list -------------------------------------------------------------------------

export function rowKey(entryId: string | null, index: number): string {
  return entryId ?? `added-${index}`;
}

/** An entry's values as one comparable word, normalised: what a confirm tick is given
 *  against (re-check 1, finding 1). Space at the ends of a field is not a difference. */
export function snapshotOf(row: Pick<Row, 'tag' | (typeof TEXT_FIELDS)[number]>): string {
  return JSON.stringify([row.tag, ...TEXT_FIELDS.map((f) => normalField(row[f]))]);
}

export function rowsFromView(view: ReviewView): Row[] {
  return view.units[UNIT_5A].entries.map((e, i) => {
    const row = {
      key: rowKey(e.entry_id, i),
      entry_id: e.entry_id,
      drug: e.drug ?? '',
      tag: e.tag,
      dose: e.dose ?? '',
      route: e.route ?? '',
      frequency: e.frequency ?? '',
      previous_dose: e.previous_dose ?? '',
      previous_frequency: e.previous_frequency ?? '',
      removed: false,
    };
    // The one tick a view itself records: an entry the clinician confirmed, as it stands.
    const confirmed = e.clinician === 'confirmed';
    return { ...row, confirmed, tickedFor: confirmed ? snapshotOf(row) : null };
  });
}

/** The 5a edit the server accepts: the FINAL list, in order, and the discharge status
 *  (ADR-013 decision 7). A generated entry that is left out is removed. */
export function payloadOf(draft: Pick<MedicinesDraft, 'status' | 'rows'>) {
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

const fieldOf = (value: unknown): string | null => normalField(typeof value === 'string' ? value : null);

/** A list as the server would see it: every field normalised. Two lists that are equal
 *  here are the same list to the server, whatever space was typed (re-check 1, finding 9). */
export function normalPayload(payload: ReturnType<typeof payloadOf>): string {
  return JSON.stringify({
    discharge_status: payload.discharge_status,
    entries: payload.entries.map((e) => ({
      entry_id: e.entry_id ?? null, tag: e.tag, confirmed: e.confirmed === true,
      fields: TEXT_FIELDS.map((f) => fieldOf(e[f])),
    })),
  });
}

/** Hold every draft, every tick and every unsettled decision to the view. Run on EVERY
 *  view taken, the first one after a return included. */
export function reconcile(drafts: JobDrafts, view: ReviewView): void {
  for (const doc of DOCS) {
    const draft = drafts.documents[doc];
    if (!draft) continue;
    const base = baseOf(view, doc);
    const current = draft.base.doc === base.doc && draft.base.s5a === base.s5a && draft.base.s5b === base.s5b
      && draft.base.decision === base.decision;
    if (!current || !canEditDocument(view, doc)) {
      drafts.unsent[doc] = { text: draft.text, saved: 'no' };
      delete drafts.documents[doc];
    }
  }
  const sameBase = (a: UnitBase, b: UnitBase) => a.sha === b.sha && a.decision === b.decision;
  if (drafts.advice && (!sameBase(drafts.advice.base, unitBaseOf(view, UNIT_5B)) || view.finalised)) {
    drafts.unsent[UNIT_5B] = { text: drafts.advice.text, saved: 'no' };
    delete drafts.advice;
  }
  const meds = drafts.medicines;
  if (meds && (!sameBase(meds.base, unitBaseOf(view, UNIT_5A)) || view.finalised)) {
    delete drafts.medicines;          // a list, not text: nothing is kept (CSO ruling 13)
  } else if (meds) {
    // A view clears every entry tick it does not itself record (re-check 1, finding 2).
    const recorded = new Map(rowsFromView(view).map((r) => [r.key, r]));
    const rows = meds.rows.map((r) => {
      const fresh = recorded.get(r.key);
      const kept = !!fresh && fresh.confirmed && !r.removed && snapshotOf(r) === fresh.tickedFor;
      return { ...r, confirmed: kept, tickedFor: kept ? (fresh as Row).tickedFor : null };
    });
    if (meds.editing) drafts.medicines = { ...meds, rows };
    else delete drafts.medicines;     // a closed editor holds nothing but ticks, and they are cleared
  }
  for (const unit of Object.keys(drafts.recovery) as UnitKey[]) {
    const r = drafts.recovery[unit];
    if (!r || r.recorded) continue;
    if (outcomeOf(r.before, view, r.sent) === 'recorded') {
      r.recorded = true;
      // The view holds it: what was typed is no longer "unsent".
      if (r.typed !== undefined && drafts.unsent[unit]?.text === r.typed) delete drafts.unsent[unit];
    }
  }
}

export function clearUnit(drafts: JobDrafts, unit: UnitKey): void {
  if (unit === UNIT_5A) delete drafts.medicines;
  else if (unit === UNIT_5B) delete drafts.advice;
  else delete drafts.documents[unit];
}

/** After a refusal or a lost answer every open editor starts again from the refreshed
 *  view, not only the decided unit's (ADR-013; re-check 1, finding 8). Typed text is set
 *  aside as never sent; a medicines edit is dropped. */
export function setAsideAll(drafts: JobDrafts): void {
  for (const doc of DOCS) {
    const draft = drafts.documents[doc];
    if (draft) drafts.unsent[doc] = { text: draft.text, saved: 'no' };
    delete drafts.documents[doc];
  }
  if (drafts.advice) drafts.unsent[UNIT_5B] = { text: drafts.advice.text, saved: 'no' };
  delete drafts.advice;
  delete drafts.medicines;
}

// --- is a decision that was sent in a later view? ------------------------------------------------

const sameValues = (entry: Entry, sent: Record<string, unknown>) =>
  entry.tag === sent.tag && TEXT_FIELDS.every((f) => (entry[f] ?? null) === fieldOf(sent[f]));

/** Does the view hold the list that was sent: its status, every entry's values in order,
 *  and every entry's confirmation? The confirmation is checked wherever the view the list
 *  was built on says what the server would record for it. */
function sameList(before: ReviewView, after: ReviewView, list: NonNullable<Sent['list']>): boolean {
  const unit = after.units[UNIT_5A];
  if (unit.discharge_status !== list.discharge_status || unit.entries.length !== list.entries.length) return false;
  const priorById = new Map(before.units[UNIT_5A].entries.filter((e) => e.entry_id !== null).map((e) => [e.entry_id, e]));
  return unit.entries.every((now, i) => {
    const sent = list.entries[i];
    if ((now.entry_id ?? null) !== (sent.entry_id ?? null) || !sameValues(now, sent)) return false;
    if (now.entry_id === null) return now.clinician === 'added';
    const prior = priorById.get(now.entry_id);
    if (!prior) return false;
    const ticked = sent.confirmed === true;
    if (!sameValues(prior, sent)) {
      // Changed from what was on screen. From the draft's own values that is "edited"; from
      // an earlier edit it could have gone back to the draft's, which the view cannot show.
      return prior.clinician === 'edited' ? true : now.clinician === 'edited';
    }
    if (prior.clinician === 'edited') return now.clinician === 'edited';
    if (prior.clinician === 'confirmed' || prior.marks.length > 0) {
      // A marked entry sent as it was: recorded only with its tick, and then as confirmed.
      return ticked && now.clinician === 'confirmed';
    }
    return now.clinician === null;
  });
}

export type Outcome = 'recorded' | 'unknown';

/**
 * Does `after` show the decision that was sent? (round 1 finding 8; re-check 1 findings 3
 * and 4.)
 *
 *   recorded   the unit shows a NEWER decision, and every part of it is as sent: the
 *              action; the base it was built on; for the medicines list every entry with
 *              its confirmation, and the status; for an edit the text, normalised as the
 *              server does.
 *   unknown    anything else. There is no "not recorded": a read can be answered before
 *              the write it follows has committed, so a view that does not show the
 *              decision shows nothing about it.
 */
export function outcomeOf(before: ReviewView, after: ReviewView, sent: Sent): Outcome {
  if (after.review_rev <= before.review_rev) return 'unknown';
  const was = before.units[sent.unit].state;
  const now = after.units[sent.unit].state;
  if (!now || (was && now.seq <= was.seq)) return 'unknown';
  const unit = after.units[sent.unit];
  if (sent.action === 'reject') return now.action === 'rejected' && unit.sha256 === sent.base ? 'recorded' : 'unknown';
  if (now.action === 'rejected') return 'unknown';
  if (sent.unit === UNIT_5A) {
    if (sent.action === 'accept') return unit.sha256 === sent.base ? 'recorded' : 'unknown';
    return sent.list && sameList(before, after, sent.list) ? 'recorded' : 'unknown';
  }
  if (sent.unit === UNIT_5B) {
    if (sent.action === 'accept') return unit.sha256 === sent.base ? 'recorded' : 'unknown';
    return sent.text !== undefined && after.units[UNIT_5B].advice_text === normalAdvice(sent.text) ? 'recorded' : 'unknown';
  }
  const d = after.units[sent.unit];
  if (d.sha256 !== sent.base || d.final_text === null) return 'unknown';
  if (sent.action === 'accept') {
    // An accept releases the generated text as it is (PART C below its banner).
    return now.action === 'accepted_unchanged' && d.final_text === bodyOf(d) ? 'recorded' : 'unknown';
  }
  return sent.text !== undefined && d.final_text === normalDocument(sent.text, d.banner) ? 'recorded' : 'unknown';
}

// --- what a step change would lose ---------------------------------------------------------------

export interface LostLine { kind: 'removed' | 'added'; line: string }

/**
 * The difference between the generated text and the clinician's final text, as lines in
 * order (round 1, finding 14): a line the clinician REMOVED, a line the clinician ADDED,
 * and so a changed line as both and a moved line at both places. A step change drops the
 * edited document's decision and all of these with it. Blank lines are not listed. Display
 * only: nothing is rendered from it.
 */
export function lostEdits(d: DocumentUnit): LostLine[] {
  if (d.final_text === null) return [];
  const a = bodyOf(d).split('\n');
  const b = d.final_text.split('\n');
  // Longest common subsequence, by lines.
  const lcs: number[][] = Array.from({ length: a.length + 1 }, () => new Array<number>(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }
  const out: LostLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      i += 1;
      j += 1;
    } else if (i < a.length && (j === b.length || lcs[i + 1][j] >= lcs[i][j + 1])) {
      out.push({ kind: 'removed', line: a[i] });
      i += 1;
    } else {
      out.push({ kind: 'added', line: b[j] });
      j += 1;
    }
  }
  return out.filter((l) => l.line.trim() !== '');
}
