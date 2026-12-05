import { M } from './text';
import { pyRstrip, pyStrip } from './notesHash';
import { DOCS, TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, DocumentUnit, JobDrafts, MedicinesDraft, ReviewView, Row, UnitKey } from './types';

/**
 * What the clinician has typed, and what happens to it (Codex round 1, class A).
 *
 * There is no draft that is not on screen. A draft lives in an OPEN editor; when the
 * editor closes, or the content the draft was typed against changes, or the unit can no
 * longer be decided, typed text is SET ASIDE (shown read-only, never sent) and a medicines
 * edit is dropped.
 */

/** PART C's draft banner is not part of the leaflet: an edit starts below it, and the
 *  released text never has it (ADR-013 decision 4). */
export function bodyOf(d: DocumentUnit): string {
  return d.banner && d.text.startsWith(d.banner) ? d.text.slice(d.banner.length).replace(/^\n+/, '') : d.text;
}

export function partCBlocked(view: ReviewView): boolean {
  return M.rules.part_c_blocked_statuses.includes(view.units[UNIT_5A].discharge_status);
}

/** May this document be edited in this view at all? (finding 13) */
export function canEditDocument(view: ReviewView, doc: DocKey): boolean {
  return view.documents_open && !view.finalised && !(doc === 'part_c' && partCBlocked(view));
}

export function baseOf(view: ReviewView, doc: DocKey) {
  return { doc: view.units[doc].sha256, s5a: view.units[UNIT_5A].sha256, s5b: view.units[UNIT_5B].sha256 };
}

/** Hold every draft to the view. Run on EVERY view taken, the first one included, so a
 *  draft typed against content that changed while the generation was not on screen is
 *  caught on return (finding 12), and a document editor never exists where the document
 *  cannot be decided (finding 13). */
export function reconcile(drafts: JobDrafts, view: ReviewView): void {
  for (const doc of DOCS) {
    const draft = drafts.documents[doc];
    if (!draft) continue;
    const base = baseOf(view, doc);
    const current = draft.base.doc === base.doc && draft.base.s5a === base.s5a && draft.base.s5b === base.s5b;
    if (!current || !canEditDocument(view, doc)) {
      drafts.unsent[doc] = { text: draft.text, saved: 'no' };
      delete drafts.documents[doc];
    }
  }
  if (drafts.advice && (drafts.advice.base !== view.units[UNIT_5B].sha256 || view.finalised)) {
    drafts.unsent[UNIT_5B] = { text: drafts.advice.text, saved: 'no' };
    delete drafts.advice;
  }
  if (drafts.medicines && (drafts.medicines.base !== view.units[UNIT_5A].sha256 || view.finalised)) {
    delete drafts.medicines;          // a list, not text: nothing is kept (CSO ruling 13)
  }
}

export function clearUnit(drafts: JobDrafts, unit: UnitKey): void {
  if (unit === UNIT_5A) delete drafts.medicines;
  else if (unit === UNIT_5B) delete drafts.advice;
  else delete drafts.documents[unit];
}

// --- the medicines list -------------------------------------------------------------------------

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

// --- what the server does to text, so two texts can be compared ----------------------------------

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

const clean = (value: unknown): string | null => {
  if (typeof value !== 'string') return null;
  const stripped = pyStrip(value);
  return stripped === '' ? null : stripped;
};

function sameList(view: ReviewView, payload: ReturnType<typeof payloadOf>): boolean {
  const unit = view.units[UNIT_5A];
  if (unit.discharge_status !== payload.discharge_status || unit.entries.length !== payload.entries.length) return false;
  return unit.entries.every((e, i) => {
    const sent = payload.entries[i];
    return (e.entry_id ?? null) === (sent.entry_id ?? null) && e.tag === sent.tag
      && TEXT_FIELDS.every((f) => (e[f] ?? null) === clean(sent[f]));
  });
}

/** What was sent, as far as it is needed to recognise it in a later view. */
export interface Sent {
  unit: UnitKey;
  action: 'accept' | 'edit' | 'reject';
  /** The unit's hash the decision was built on. */
  base: string;
  /** A document's or the advice's typed text, for an edit. */
  text?: string;
  /** The medicines list, for an edit. */
  list?: ReturnType<typeof payloadOf>;
}

export type Outcome = 'recorded' | 'not_recorded' | 'unknown';

/**
 * After a decision whose answer did not come back: does the refreshed view show it?
 * (finding 8)
 *
 *   not_recorded  the view's revision did not move. Every recorded decision moves it.
 *   recorded      it moved, and the unit shows a NEWER decision with the action and the
 *                 content that were sent.
 *   unknown       anything else: something was recorded, and it cannot be told from here
 *                 whether it was this.
 */
export function outcomeOf(before: ReviewView, after: ReviewView, sent: Sent): Outcome {
  if (after.review_rev === before.review_rev) return 'not_recorded';
  if (after.review_rev < before.review_rev) return 'unknown';
  const was = before.units[sent.unit].state;
  const now = after.units[sent.unit].state;
  if (!now || (was && now.seq <= was.seq)) return 'unknown';
  if (sent.action === 'reject') return now.action === 'rejected' ? 'recorded' : 'unknown';
  if (now.action === 'rejected') return 'unknown';
  if (sent.unit === UNIT_5A) {
    const unit = after.units[UNIT_5A];
    if (sent.action === 'accept') return unit.sha256 === sent.base ? 'recorded' : 'unknown';
    return sent.list && sameList(after, sent.list) ? 'recorded' : 'unknown';
  }
  if (sent.unit === UNIT_5B) {
    const unit = after.units[UNIT_5B];
    if (sent.action === 'accept') return unit.sha256 === sent.base ? 'recorded' : 'unknown';
    return sent.text !== undefined && unit.advice_text === normalAdvice(sent.text) ? 'recorded' : 'unknown';
  }
  const d = after.units[sent.unit];
  if (d.sha256 !== sent.base || d.final_text === null) return 'unknown';
  if (sent.action === 'accept') return now.action === 'accepted_unchanged' ? 'recorded' : 'unknown';
  return sent.text !== undefined && d.final_text === normalDocument(sent.text, d.banner) ? 'recorded' : 'unknown';
}

// --- what a step change would lose ---------------------------------------------------------------

export interface LostLine { kind: 'removed' | 'added'; line: string }

/**
 * The difference between the generated text and the clinician's final text, as lines in
 * order (finding 14): a line the clinician REMOVED, a line the clinician ADDED, and so a
 * changed line as both and a moved line at both places. A step change drops the edited
 * document's decision and all of these with it. Blank lines are not listed. Display only:
 * nothing is rendered from it.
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

export function rowKey(entryId: string | null, index: number): string {
  return entryId ?? `added-${index}`;
}

export function rowsFromView(view: ReviewView): Row[] {
  return view.units[UNIT_5A].entries.map((e, i) => ({
    key: rowKey(e.entry_id, i),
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
