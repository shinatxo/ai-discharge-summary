import { M } from './text';
import { pyRstrip, pyStrip } from './notesHash';
import { DOCS, TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, DocumentUnit, JobDrafts, MedicinesDraft, ReviewView, Row, Typed, UnitBase, UnitKey, UnitState } from './types';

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

/** A row's key. ONE ENTRY, ONE ROW (Codex re-check 2, finding 6): a view never repeats an
 *  id (validate.ts), and the three kinds of key (a generated entry's id, an added entry's
 *  place, a row made in the editor) each have their own prefix, so no id can read as
 *  another row's key. */
export function rowKey(entryId: string | null, index: number): string {
  return entryId === null ? `added:${index}` : `id:${entryId}`;
}

export function newRowKey(rowCount: number): string {
  return `new:${rowCount}`;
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
 *  (ADR-013 decision 7). A generated entry that is left out is removed.
 *
 *  ONE NORMALISATION FOR WHAT IS SENT (Codex re-check 2, finding 5). A field is sent as
 *  null exactly when the server's own rule would empty it (`normalField`), never by
 *  JavaScript's trim(): trim() also removes U+FEFF, which the server keeps, and a tick
 *  given against that value would then have been sent with another. */
export function payloadOf(draft: Pick<MedicinesDraft, 'status' | 'rows'>) {
  return {
    discharge_status: draft.status,
    entries: draft.rows.filter((r) => !r.removed).map((r) => {
      const row: Record<string, unknown> = { entry_id: r.entry_id, tag: r.tag };
      for (const f of TEXT_FIELDS) row[f] = normalField(r[f]) === null ? null : r[f];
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

/** `text` as the server would store it for that unit; null for the medicines list, which is
 *  not text. */
export function storedAs(view: ReviewView, unit: UnitKey, text: string): string | null {
  if (unit === UNIT_5A) return null;
  return unit === UNIT_5B ? normalAdvice(text) : normalDocument(text, view.units[unit].banner);
}

/** Is `text` exactly what the view holds for that unit, as the server stores it? */
function holdsText(view: ReviewView, unit: UnitKey, text: string): boolean {
  const stored = storedAs(view, unit, text);
  if (stored === null) return false;
  return (unit === UNIT_5B ? view.units[UNIT_5B].advice_text : view.units[unit as DocKey].final_text) === stored;
}

/** Is `text` one this screen sent for that unit and never heard the answer to? Its fate is
 *  not known: the write can land after any read (Codex re-check 4, finding 1). */
function fateUnknown(drafts: JobDrafts, view: ReviewView, unit: UnitKey, text: string): boolean {
  const stored = storedAs(view, unit, text);
  return stored !== null && (drafts.unheard[unit] ?? []).includes(stored);
}

/** The answer to a decision was not heard: lost, failed, unreadable, or the screen was left.
 *  What it sent is kept for its unit, until the unit's next 201. */
export function notHeard(drafts: JobDrafts, unit: UnitKey, sentAs: string | undefined): void {
  if (sentAs === undefined) return;
  const texts = drafts.unheard[unit] ?? [];
  if (!texts.includes(sentAs)) texts.push(sentAs);
  drafts.unheard[unit] = texts;
}

/**
 * EVERY ASIDE IS MADE HERE, AND ONE WAY (Codex re-check 3, findings 3 and 5; the CSO's
 * ruling 3 of 6 Dec 2026). The places that make one: closing an editor, a refusal, a lost
 * or failed answer, an answer not heard, and a view that moves a draft's base.
 *
 *  - ONLY A TYPED CHANGE IS SET ASIDE. An editor whose text is still what it opened with
 *    sets nothing aside, and so never replaces text that was set aside before it. An editor
 *    with a change of the clinician's own replaces it.
 *  - "IT WAS NOT SAVED." IS NEVER SAID BESIDE THE SAME TEXT RECORDED (round 1, finding 8).
 *    Text that would be captioned "not saved" but is exactly what the view on screen holds
 *    for that unit (another tab, an earlier click or a lost answer recorded it) gets the
 *    caption that makes no claim, as the aside is made. `view` is the view on screen, or
 *    null where there is none yet.
 *  - NOR OF A TEXT WHOSE FATE IS UNKNOWN (re-check 4, finding 1). The same caption goes to
 *    text this screen sent for that unit and never heard the answer to, whatever the view
 *    shows: it may be recorded after the view was read.
 */
export function setAside(drafts: JobDrafts, view: ReviewView | null, unit: UnitKey, typed: Typed | undefined, saved: 'no' | 'unknown'): void {
  if (!typed || typed.text === typed.opened) return;
  const held = saved === 'no' && view !== null && (holdsText(view, unit, typed.text) || fateUnknown(drafts, view, unit, typed.text));
  drafts.unsent[unit] = { text: typed.text, saved: held ? 'unknown' : saved };
}

/** The same rule, for text set aside earlier, against each view that is taken. It only
 *  ever takes a claim away; it never says anything was recorded, and the text stays. */
export function settleAsides(drafts: JobDrafts, view: ReviewView): void {
  for (const unit of Object.keys(drafts.unsent) as UnitKey[]) {
    const aside = drafts.unsent[unit];
    if (aside && aside.saved === 'no' && (holdsText(view, unit, aside.text) || fateUnknown(drafts, view, unit, aside.text))) aside.saved = 'unknown';
  }
}

/** Hold every draft and every tick to the view. Run on EVERY view taken, the first one
 *  after a return included. */
export function reconcile(drafts: JobDrafts, view: ReviewView): void {
  for (const doc of DOCS) {
    const draft = drafts.documents[doc];
    if (!draft) continue;
    const base = baseOf(view, doc);
    const current = draft.base.doc === base.doc && draft.base.s5a === base.s5a && draft.base.s5b === base.s5b
      && draft.base.decision === base.decision;
    if (!current || !canEditDocument(view, doc)) {
      setAside(drafts, view, doc, draft, 'no');
      delete drafts.documents[doc];
    }
  }
  const sameBase = (a: UnitBase, b: UnitBase) => a.sha === b.sha && a.decision === b.decision;
  if (drafts.advice && (!sameBase(drafts.advice.base, unitBaseOf(view, UNIT_5B)) || view.finalised)) {
    setAside(drafts, view, UNIT_5B, drafts.advice, 'no');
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
      // The editor starts again from this view: a tick the clinician took off is not kept.
      return { ...r, confirmed: kept, tickedFor: kept ? (fresh as Row).tickedFor : null, unticked: false };
    });
    if (meds.editing) drafts.medicines = { ...meds, rows };
    else delete drafts.medicines;     // a closed editor holds nothing but ticks, and they are cleared
  }
  settleAsides(drafts, view);
}

/**
 * A DECISION IN FLIGHT IS KEPT WITH THE GENERATION (Codex re-check 2, finding 3). Run when
 * a mount begins. A record that is still here was sent from a mount that has ended: no
 * screen will hear its answer. What was typed for it is set aside as typed, with no claim
 * about whether it was saved, and the unit's editor starts again; a medicines list is
 * dropped. There is no sentence for the unit: "the connection failed" would not be true.
 * Each record is handled once, so text set aside later is not replaced by it.
 */
export function answersNotHeard(drafts: JobDrafts): void {
  for (const unit of Object.keys(drafts.inFlight) as UnitKey[]) {
    const sent = drafts.inFlight[unit];
    if (!sent || sent.left) continue;
    sent.left = true;
    clearUnit(drafts, unit);
    notHeard(drafts, unit, sent.sentAs);
    setAside(drafts, null, unit, sent.typed, 'unknown');
  }
}

export function clearUnit(drafts: JobDrafts, unit: UnitKey): void {
  if (unit === UNIT_5A) delete drafts.medicines;
  else if (unit === UNIT_5B) delete drafts.advice;
  else delete drafts.documents[unit];
}

/** After a refusal or a lost answer every open editor starts again from the refreshed
 *  view, not only the decided unit's (ADR-013; re-check 1, finding 8). What was typed in
 *  them is set aside as never sent (an editor nothing was typed in sets nothing aside); a
 *  medicines edit is dropped. */
export function setAsideAll(drafts: JobDrafts, view: ReviewView): void {
  for (const doc of DOCS) {
    setAside(drafts, view, doc, drafts.documents[doc], 'no');
    delete drafts.documents[doc];
  }
  setAside(drafts, view, UNIT_5B, drafts.advice, 'no');
  delete drafts.advice;
  delete drafts.medicines;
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
