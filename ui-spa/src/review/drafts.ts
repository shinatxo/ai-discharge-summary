import { holdsControl } from './hidden';
import { anyWaiting, finishingHeld, marked, markedUnits } from './holds';
import { M } from './text';
import { pyRstrip, pyStrip } from './notesHash';
import { pyLower } from './pyLower';
import { DOCS, TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, DocumentUnit, JobDrafts, MedicinesDraft, ReviewView, Row, TextField, Typed, UnitBase, UnitKey, UnitState, Unsent } from './types';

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
  return { sha: view.units[unit].sha256, decision: decisionKey(view.units[unit].state),
    ...(unit === UNIT_5B && { medicines: view.units[UNIT_5A].sha256 }) };
}

// --- as the server normalises, so that only a change the server would see is a change ------------

/** One medicines field as the review function cleans it (review_render._clean): the ends
 *  stripped as Python strips them, and nothing left is null. */
export function normalField(value: string | null): string | null {
  if (value === null) return null;
  const stripped = pyStrip(value);
  return stripped === '' ? null : stripped;
}

/** Advice as the review function cleans it (review_render.clean_advice). */
export function normalAdvice(text: string): string {
  return pyStrip(text).split('\n').map(pyRstrip).join('\n');
}

// --- a value that holds a control character is never changed here (Codex round 1 on PR #25, P1 1) ---

/** A field as it is COMPARED: normalised as the server normalises it, unless it holds a control
 *  character. Then it is itself, to the letter, and equal to no normalised value (hidden.ts,
 *  `holdsControl`). So a tab typed after an unchanged dose is a change, and a tick given
 *  against the dose is not carried to it. */
function comparable(value: string | null): string | null | { exactly: string } {
  return value !== null && holdsControl(value) ? { exactly: value } : normalField(value);
}

/** Is the advice in the box a change of the advice the view records? Compared as the server
 *  cleans advice (space at the ends is no change), unless either holds a control character
 *  other than a line break: then to the letter. */
export function adviceChanged(text: string, recorded: string): boolean {
  const exact = holdsControl(text, { allowLineBreaks: true }) || holdsControl(recorded, { allowLineBreaks: true });
  return exact ? text !== recorded : normalAdvice(text) !== recorded;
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
  return JSON.stringify([row.tag, ...TEXT_FIELDS.map((f) => comparable(row[f]))]);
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

/** The medicines list as it stands ON THE SCREEN, as one comparable word: the discharge status,
 *  and for each row whether it is removed, its tick, its change word and its six boxes to the
 *  letter. Whether the editor is open is not part of it. A refusal that names entries is true
 *  of the list that was sent; when this word changes, that refusal is cleared (Codex re-check 1
 *  on PR #25, P1). To the letter, not as the server normalises: a space typed in a box is a
 *  change of what is on the screen. */
export function listOnScreen(draft: Pick<MedicinesDraft, 'status' | 'rows'>): string {
  return JSON.stringify([draft.status, draft.rows.map((r) => [r.key, r.removed, r.confirmed, r.tag, ...TEXT_FIELDS.map((f) => r[f])])]);
}

/** The 5a edit the server accepts: the FINAL list, in order, and the discharge status
 *  (ADR-013 decision 7). A generated entry that is left out is removed.
 *
 *  ONE NORMALISATION FOR WHAT IS SENT (Codex re-check 2, finding 5). A field is sent as
 *  null exactly when the server's own rule would empty it (`normalField`), never by
 *  JavaScript's trim(): trim() also removes U+FEFF, which the server keeps, and a tick
 *  given against that value would then have been sent with another.
 *
 *  AND NEVER FOR A VALUE THAT HOLDS A CONTROL CHARACTER (Codex round 1 on PR #25, P1 1). That
 *  rule of the server's strips a tab and a line break, so "a tab alone" was sent as null: the
 *  dose removed, and recorded so. Such a value is sent exactly, and the server refuses it. */
export function payloadOf(draft: Pick<MedicinesDraft, 'status' | 'rows'>) {
  return {
    discharge_status: draft.status,
    entries: draft.rows.filter((r) => !r.removed).map((r) => {
      const row: Record<string, unknown> = { entry_id: r.entry_id, tag: r.tag };
      for (const f of TEXT_FIELDS) row[f] = !holdsControl(r[f]) && normalField(r[f]) === null ? null : r[f];
      if (r.entry_id !== null) row.confirmed = r.confirmed;
      return row;
    }),
  };
}

const fieldOf = (value: unknown) => comparable(typeof value === 'string' ? value : null);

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

/** 5a's check that a medicine is in the list more than once (pipeline/reconcile.py, `duplicate_drug`). */
export const DUPLICATE_DRUG = 'duplicate_drug';

/** A medicine's name as 5a compares names, `d["drug"].strip().lower()` (pipeline/reconcile.py:241): Python's strip
 *  (`pyStrip`), then Python 3.13's lower case (`pyLower`, never the runtime's toLowerCase: Codex re-check 2 on
 *  PR #34, finding 6). */
const nameKey = (drug: string) => pyLower(pyStrip(drug));

/** Are these one name to the duplicate check? H7 asks it of the name now on an entry and the name the draft wrote
 *  (Codex re-check 4 on PR #34, finding 1): outer spaces and case are no difference, and a cleared name is one. */
export function sameName(a: string, b: string): boolean {
  return nameKey(a) === nameKey(b);
}

/** The editor's rows that another row still in the list shares a name with (Codex re-check 1 on PR #34,
 *  re-check 5). Names are compared exactly as 5a compares them (`nameKey`). A removed row is out; a row
 *  added or renamed in the editor is in. As the review function does for the saved list
 *  (review_app._named_twice), a name that is empty once stripped is no one's name, and each row of a pair
 *  carries the check: the sentence is true of both. */
export function rowsNamedTwice(rows: readonly Row[]): Set<string> {
  const names = rows.filter((r) => !r.removed).map((r) => ({ key: r.key, name: nameKey(r.drug) }));
  const seen = new Map<string, number>();
  for (const { name } of names) if (name) seen.set(name, (seen.get(name) ?? 0) + 1);
  return new Set(names.filter(({ name }) => name && (seen.get(name) ?? 0) > 1).map(({ key }) => key));
}

/** Use the same test for the step's own decision and a document that could release it.
 *  Held fields are compared to the letter (ruling 9), other fields as the server cleans them. */
export function medicinesChanged(view: ReviewView, draft: MedicinesDraft): boolean {
  const unit = view.units[UNIT_5A];
  const base = payloadOf({ status: unit.discharge_status, rows: rowsFromView(view) });
  if (normalPayload(payloadOf(draft)) !== normalPayload(base)) return true;
  return draft.rows.some((r) => {
    const e = unit.entries.find((entry, i) => rowKey(entry.entry_id, i) === r.key);
    return !!e && !r.removed && e.not_typable_fields.some((f) => r[f as TextField] !== (e[f as TextField] ?? ''));
  });
}

/** A document's text as the review function releases it (review_render.final_document): PART C's
 *  draft banner, where the text starts with it, and the line breaks after it are not part of it,
 *  and the end is cut to one line break (Python's rstrip, then "\n"). */
export function releaseText(text: string, banner?: string): string {
  const body = banner && text.startsWith(banner) ? text.slice(banner.length).replace(/^\n+/, '') : text;
  return `${pyRstrip(body)}\n`;
}

/** IS WHAT WAS TYPED A CHANGE? Asked the way the server would see it (Codex round 1 on PR #34,
 *  finding 7): a document as it would be released, advice as the server cleans it. Every place
 *  that asks this of typed text asks it here. */
export function typedChanged(unit: UnitKey, typed: Typed): boolean {
  if (unit === UNIT_5B) return adviceChanged(typed.text, typed.opened);
  return releaseText(typed.text, typed.banner) !== releaseText(typed.opened, typed.banner);
}

/** An unchanged confirmation (including resending a previously edited letter, or the same text
 *  with space at its end) must not clear a correction displaced by another action. */
export function needsResolution(drafts: JobDrafts, unit: DocKey | typeof UNIT_5B): boolean {
  if (drafts.unsent[unit]?.needsReview !== 'displaced') return false;
  const draft = unit === UNIT_5B ? drafts.advice : drafts.documents[unit];
  return !draft || !typedChanged(unit, draft);
}

/** ADR-013 decision 5. Once the other documents are decided, Confirm finishes review.
 *  Reject does too if another document would be released. The current document's own
 *  edit is either sent or explicitly rejected. A decision cannot settle another editor. */
export function documentDecision(view: ReviewView, drafts: JobDrafts, doc: DocKey) {
  const others = DOCS.filter((key) => key !== doc);
  const last = others.every((key) => view.units[key].state !== null);
  const finalOnReject = last && others.some((key) => view.units[key].state?.action !== 'rejected');
  const medicines = last && !!drafts.medicines && medicinesChanged(view, drafts.medicines);
  const advice = last && !!drafts.advice && drafts.advice.text !== drafts.advice.opened
    && adviceChanged(drafts.advice.text, view.units[UNIT_5B].advice_text);
  const documents = last ? others.filter((key) => {
    const draft = drafts.documents[key];
    return draft && typedChanged(key, draft);
  }) : [];
  // A unit whose correction is displaced AND marked carries one hold (Codex re-check 2 on PR #34, finding 3): here it is
  // named once, by H5 below (`redecided`), and not again as text set aside. Both still hold (`held`).
  const displaced = last ? others.filter((key) => drafts.unsent[key]?.needsReview === 'displaced' && !marked(drafts, key)) : [];
  const displacedAdvice = last && drafts.unsent[UNIT_5B]?.needsReview === 'displaced' && !marked(drafts, UNIT_5B);
  // Finding 1's class (holds.ts; decisions 47 and 48): (b) any decision sent and not settled, and (c) any unit
  // carrying a mark, except this document's own (deciding it is how its mark is cleared). `unanswered`: H1, a
  // decision with no answer yet. One that was answered with nothing has no sentence here: H2 says it above.
  const held = last && finishingHeld(drafts, doc);
  const unanswered = last && anyWaiting(drafts);
  const redecided = last ? markedUnits(drafts).filter((u) => u !== doc) : [];
  const heldElsewhere = medicines || advice || documents.length > 0 || displaced.length > 0 || displacedAdvice || held;
  const holdConfirm = heldElsewhere || needsResolution(drafts, doc);
  const holdReject = (finalOnReject && heldElsewhere) || drafts.unsent[doc]?.needsReview === 'displaced';
  return {
    last, finalOnReject, medicines, advice, documents, displaced, displacedAdvice, unanswered, redecided,
    heldElsewhere, holdConfirm, holdReject,
  };
}

/**
 * EVERY ASIDE IS MADE HERE, AND ONE WAY (Codex re-check 3, findings 3 and 5; the CSO's
 * ruling 3 of 6 Dec 2026). The places that make one: closing an editor, a refusal, a lost
 * or failed answer, an answer not heard, and a view that moves a draft's base.
 *
 *  - ONLY A TYPED CHANGE IS SET ASIDE, asked once, by `typedChanged`: the way the server would
 *    release a document or clean the advice (Codex re-check 1 on PR #34, re-check 4). An editor
 *    whose text is no change of what it opened with (to the letter, or with only space or line
 *    breaks at its end, or PART C's banner put back) sets nothing aside, and so never replaces
 *    text that was set aside before it: not a displaced correction. An editor with a change of
 *    the clinician's own replaces it.
 *  - THE CAPTION MAKES NO CLAIM (the CSO's decision C of 7 Dec 2026). Whether set-aside text
 *    was saved is a fact about the server that this screen cannot always know: each of
 *    three rounds found a new way "It was not saved." was said beside text that was. So
 *    every aside has the one caption, "This is what you typed. Check the screen above to see
 *    whether it was saved.", and nothing here decides between two.
 *  - It stays until the unit's next 201 (ReviewScreen), or until an editor with a change of
 *    its own replaces it.
 */
export function setAside(
  drafts: JobDrafts, unit: UnitKey, typed: Typed | undefined, reason?: Unsent['needsReview'], from?: number,
): void {
  if (!typed || !typedChanged(unit, typed)) return;
  // A failed replacement or a later Close editor must not weaken an existing hold.
  let needsReview = drafts.unsent[unit]?.needsReview;
  if (!needsReview || reason === 'displaced') needsReview = reason;
  // `from`: the decision whose own text this is. Otherwise it was typed before the next decision is sent.
  const upTo = from ?? drafts.holds.next;
  drafts.unsent[unit] = needsReview ? { text: typed.text, needsReview, upTo } : { text: typed.text, upTo };
}

/** A 201 HEARD BY ANY SCREEN SETTLES THE TEXT IT SAVED (Codex re-check 2 on PR #34, finding 3). The screen that sent a
 *  decision clears its unit's set-aside text when the 201 comes, with the view it brings. A 201 heard by another
 *  screen of the generation (one that was left) does the same here, once a view at the 201's revision is taken: the
 *  text set aside is that decision's own, or older, and the view now shows what was saved. Until that view, the
 *  text stays where it can be read. Text typed after that decision stays.
 *
 *  THE VIEW CAN COME FIRST (Codex re-check 3, finding 1). The saved revision may be on screen before its 201 is heard,
 *  and no later view need ever come. So this runs in both places: on every view taken (`reconcile`), and on every
 *  answer the screen hears (ReviewScreen's subscription), each time against the view ON SCREEN. */
export function settleSaved(drafts: JobDrafts, view: ReviewView): void {
  for (const unit of Object.keys(drafts.unsent) as UnitKey[]) {
    const saved = drafts.holds.saved[unit];
    const aside = drafts.unsent[unit];
    if (saved && aside?.upTo !== undefined && aside.upTo <= saved.n && view.review_rev >= saved.revision) {
      delete drafts.unsent[unit];
    }
  }
}

/** Hold every draft and every tick to the view. Run on EVERY view taken, the first one
 *  after a return included. */
export function reconcile(drafts: JobDrafts, view: ReviewView): void {
  settleSaved(drafts, view);
  for (const doc of DOCS) {
    const draft = drafts.documents[doc];
    if (!draft) continue;
    const base = baseOf(view, doc);
    const current = draft.base.doc === base.doc && draft.base.s5a === base.s5a && draft.base.s5b === base.s5b
      && draft.base.decision === base.decision;
    if (!current || !canEditDocument(view, doc)) {
      setAside(drafts, doc, draft, 'displaced');
      delete drafts.documents[doc];
    }
  }
  const sameBase = (a: UnitBase, b: UnitBase) =>
    a.sha === b.sha && a.decision === b.decision && a.medicines === b.medicines;
  if (drafts.advice && (!sameBase(drafts.advice.base, unitBaseOf(view, UNIT_5B)) || view.finalised)) {
    setAside(drafts, UNIT_5B, drafts.advice, 'displaced');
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
}

/**
 * A DECISION IN FLIGHT IS KEPT WITH THE GENERATION (Codex re-check 2, finding 3). Run when
 * a mount begins. A record that is still here was sent from a mount that has ended: no
 * screen will hear its answer. What was typed for it is set aside, and the unit's editor
 * starts again; a medicines list is
 * dropped. There is no sentence for the unit: "the connection failed" would not be true.
 * Each record is handled once, so text set aside later is not replaced by it.
 */
export function answersNotHeard(drafts: JobDrafts): void {
  for (const unit of Object.keys(drafts.inFlight) as UnitKey[]) {
    const sent = drafts.inFlight[unit];
    if (!sent || sent.left) continue;
    sent.left = true;
    clearUnit(drafts, unit);
    setAside(drafts, unit, sent.typed, undefined, sent.n);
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
export function setAsideAll(drafts: JobDrafts): void {
  for (const doc of DOCS) {
    setAside(drafts, doc, drafts.documents[doc], 'displaced');
    delete drafts.documents[doc];
  }
  setAside(drafts, UNIT_5B, drafts.advice, 'displaced');
  delete drafts.advice;
  delete drafts.medicines;
}

/**
 * DOES THE SCREEN SHOW ANYTHING THAT IS NOT RECORDED (Codex re-check 3 on PR #34, finding 2)? True while an open
 * editor on the document shown holds a change of what the view records, to the letter; on PART A the medicines list
 * and the advice are shown too, and count. "The screen shows what is recorded" is said only while this is false. A
 * confirm tick is a control and not a recorded value, and does not count; nor does a change open in a document that
 * is not on screen.
 */
export function locallyEdited(view: ReviewView, drafts: JobDrafts, shownDoc: DocKey): boolean {
  const d = view.units[shownDoc];
  const recorded = d.state?.action === 'edited' && d.final_text !== null ? d.final_text : bodyOf(d);
  const open = drafts.documents[shownDoc];
  if (open && open.text !== recorded) return true;
  if (shownDoc !== 'part_a') return false;
  if (drafts.advice && drafts.advice.text !== view.units[UNIT_5B].advice_text) return true;
  const values = (list: Pick<MedicinesDraft, 'status' | 'rows'>) =>
    listOnScreen({ status: list.status, rows: list.rows.map((r) => ({ ...r, confirmed: false })) });
  return !!drafts.medicines
    && values(drafts.medicines) !== values({ status: view.units[UNIT_5A].discharge_status, rows: rowsFromView(view) });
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
export function lostEdits(d: DocumentUnit): LostLine[] | null {
  if (d.final_text === null) return [];
  const before = bodyOf(d).split('\n');
  const after = d.final_text.split('\n');
  let start = 0;
  let endA = before.length;
  let endB = after.length;
  while (start < endA && start < endB && before[start] === after[start]) start++;
  while (endA > start && endB > start && before[endA - 1] === after[endB - 1]) {
    endA--;
    endB--;
  }
  const a = before.slice(start, endA);
  const b = after.slice(start, endB);
  // Bound both the LCS storage (4 MiB) and the number of elements the dialog
  // mounts. A partial list could misrepresent what will be lost.
  if ((a.length + 1) * (b.length + 1) > 1_048_576) return null;
  const table = new Uint32Array((a.length + 1) * (b.length + 1));
  const offset = (i: number, j: number) => i * (b.length + 1) + j;
  for (let i = a.length - 1; i >= 0; i -= 1) {
    for (let j = b.length - 1; j >= 0; j -= 1) {
      table[offset(i, j)] = a[i] === b[j] ? table[offset(i + 1, j + 1)] + 1
        : Math.max(table[offset(i + 1, j)], table[offset(i, j + 1)]);
    }
  }
  const out: LostLine[] = [];
  let i = 0;
  let j = 0;
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      i += 1;
      j += 1;
    } else if (i < a.length && (j === b.length || table[offset(i + 1, j)] >= table[offset(i, j + 1)])) {
      out.push({ kind: 'removed', line: a[i] });
      i += 1;
    } else {
      out.push({ kind: 'added', line: b[j] });
      j += 1;
    }
  }
  const visible = out.filter((l) => l.line.trim() !== '');
  return visible.length > 500 ? null : visible;
}
