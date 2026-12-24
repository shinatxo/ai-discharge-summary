import { shown } from './hidden';
import raw from './messages.json';
import { pyStrip } from './notesHash';
import { DOCS, DUPLICATE_DRUG, MARK_NOT_TYPABLE, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, Entry, RequiredBlock, Row, TextField, UnitKey } from './types';

/**
 * Every clinician-facing sentence comes from messages.json (wording: the CSO; the file says
 * when). tests/test_review_messages.py holds that file to the server's code: every status
 * and code the API can return, every block, reason, warning kind, mark, check and limit.
 *
 * Refusal messages are keyed on HTTP status AND code (ruling a4). A 409 `render_failed`
 * comes from the loader and means the generation cannot be reviewed; a 422 `render_failed`
 * comes from a decision and means that one change could not be built.
 */

export const M = raw;

export type After = 'closed' | 'refresh' | 'stay';
export interface Message { text: string; after: After }

type Vars = Record<string, string | number>;

export function fmt(template: string, vars: Vars = {}): string {
  return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
    Object.prototype.hasOwnProperty.call(vars, name) ? String(vars[name]) : whole);
}

const count = (n: number) => n.toLocaleString('en-GB');

/** The limits the messages quote: the server's own constants (pinned by pytest). */
export const LIMIT_VARS: Vars = {
  field_chars: count(M.limits.field_chars),
  medicine_entries: count(M.limits.medicine_entries),
  advice_chars: count(M.limits.advice_chars),
  document_chars: count(M.limits.document_chars),
  notes_chars: count(M.limits.notes_chars),
};

const has = (table: object, key: string) => Object.prototype.hasOwnProperty.call(table, key);

/** The entry for a status and a code. A refusal is read by its STATUS first (Codex round 1,
 *  finding 11): where the code is missing or not one this app knows, and that status has
 *  exactly one known meaning (401 signed out, 404 not found, 410 expired ...), that meaning
 *  is used. A status with several meanings and no known code has none here.
 *  `contract_mismatch` is never read from a status: that the versions differ is said only where
 *  the server says it. So a 400 without it keeps its one meaning, `bad_request`. */
function lookup<T>(table: Record<string, Record<string, T>>, status: number, code: string | null): T | undefined {
  const byCode = has(table, String(status)) ? table[String(status)] : undefined;
  if (!byCode) return undefined;
  if (code !== null && has(byCode, code)) return byCode[code];
  const known = Object.keys(byCode).filter((c) => c !== 'contract_mismatch');
  return known.length === 1 ? byCode[known[0]] : undefined;
}

function joinNames(names: string[]): string {
  return names.join(', ');
}

/** How a refusal names one entry (Codex round 1 on PR #25, P1 3; wording: Shina, author/CSO,
 *  13 Dec 2026): "{name} (entry {n})". The name is drawn as the entry's heading draws it
 *  (control pictures), and `n` is the number in that heading, so two names that read the same
 *  are still two entries. With no name, the heading's "Entry {n}" alone. */
export function entryName(name: string | undefined, n: number): string {
  const drawn = shown(name ?? '');
  return pyStrip(drawn) === '' ? fmt(M.medicines.entry, { n }) : fmt(M.medicines.entry_named, { name: drawn, n });
}

/** What the SPA knows about the request a refusal answers: the rows it sent (or the
 *  entries on screen), so an index in `detail` can be shown as a medicine's name. The
 *  name comes from the browser's own state, never from the server's answer.
 *
 *  `drugNames` is the list the server was asked about, in its order: the view's entries for
 *  an accept, the entries AS SENT for an edit (a removed entry left out). An index of a
 *  refusal is a place in that list, and place i is the entry whose heading reads "Entry
 *  {i + 1}", because the headings leave a removed entry out too.
 *
 *  `docText` is the draft as the view sent it, and `blocks` the blocks its final text must keep, each
 *  with its lines in that text. A refusal names a block by its place in that list (W10 PR B2). */
export interface RefusalContext {
  drugNames?: string[];
  doc?: DocKey;
  docText?: string;
  blocks?: RequiredBlock[];
}

/**
 * Does this refusal's sentence describe the medicines list AS IT WAS SENT (Codex re-check 1 on
 * PR #25, P1; the author's ruling of 13 Dec 2026, about 18:50)? The still-marked refusal in
 * all its cases, the two status reasons, and "{field} in entry {n} cannot be saved": each
 * names entries by number or by name, or says what the list holds. It is true of the list the
 * server was asked about, and must not outlive it: the screen clears it as soon as the list
 * on the screen changes (ReviewScreen). This is the one place that says which refusals those
 * are; `reviewMessage` asks it for the entry-field sentence.
 */
export function describesTheList(status: number, code: string | null, detail: Record<string, unknown> = {}): boolean {
  if (status === 409 && (code === 'marks_unresolved' || code === 'status_contradicts_entries')) return true;
  return status === 422 && code === 'edit_invalid' && namesAnEntryField(detail);
}

/**
 * On the medicines list: does this refusal's sentence describe THE EDIT that was sent (Codex re-check 4 on PR #34,
 * finding 2; decisions 63 and 65)? Every 413 ("Shorten it."), and the four that say the change could not be built
 * ("Change it and try again."). It goes as soon as the list on the screen changes, as a sentence of `describesTheList`
 * does, and on Discard changes too, even where that leaves the list as it was: the edit it speaks of is gone. The
 * unit's mark stays, and H3 shows. Asked of the medicines list only: a document that cannot be built keeps its sentence.
 */
export function describesTheListEdit(status: number, code: string | null): boolean {
  if (status === 413) return true;
  return status === 422 && (code === 'render_failed' || code === 'placeholder_unfilled' || code === 'pinned_line_missing'
    || code === 'block_not_found');
}

/**
 * Does this refusal's sentence describe a DOCUMENT'S TEXT as it was sent (Codex round 1 on PR #26,
 * finding 4; the author's rulings of 14 Dec 2026, about 15:12 and 15:30)? A block that is missing, moved or
 * without its blank line; a note left in the patient version; a text that cannot be saved; and every 413, a
 * text too long to send or too large to keep with the generation (re-check 1, finding 3; ruling G).
 * The other half of `describesTheList`, by the same reasoning: the sentence is true of the text the server
 * was asked about, and the screen clears it as soon as that document's text changes, on "Start this edit
 * again" and when its editor closes. (`ReviewScreen` sees to the unit. A 413 for the medicines list goes with the
 * list, `describesTheListEdit`; every message about the advice, a 413 included, goes when the advice changes.)
 */
export function describesTheText(status: number, code: string | null, detail: Record<string, unknown> = {}): boolean {
  if (status === 413) return true;
  if (status !== 422) return false;
  return code === 'required_block_missing' || code === 'clinician_note_in_part_c' || (code === 'edit_invalid' && detail.field === 'text');
}

/**
 * Does this refusal's sentence describe THE VIEW it was given on (Codex re-check 2 on PR #34, finding 1; decision
 * 58)? Every sentence of `describesTheList` and `describesTheText`, and unit_order, which says the steps are not
 * yet decided: each is true of what the screen showed when it was sent. Every view taken, or read again, starts
 * every unit again from the view (the editors, the ticks, the list), so such a sentence is shown only on the view
 * it was given on. The unit's mark stays, and its own sentence (H3, H4, H6) shows instead. A sentence about the
 * request alone ("It was not saved", a limit) is not one of them. (On the medicines list `ReviewScreen` adds
 * `describesTheListEdit`: the edit it speaks of goes with the view too.)
 */
export function describesTheView(status: number, code: string | null, detail: Record<string, unknown> = {}): boolean {
  if (status === 409 && code === 'unit_order') return true;
  return describesTheList(status, code, detail) || describesTheText(status, code, detail);
}

/**
 * Did the server REFUSE, so that it is known that nothing was written? Read from the answer: a status below
 * 500 and a code this app knows FOR THAT STATUS. With no code, a status that has one meaning is read by itself
 * (`lookup`). A server failure leaves it open, and so does a code nobody here knows, whatever its status
 * (re-check 1, finding 5). It is not read from the sentence (Codex round 1 on PR #26, finding 7): a refusal
 * can be known and still get the fallback sentence, where its detail does not fit what this screen holds
 * (`blockSentence`).
 */
export function isRefusal(status: number, code: string | null): boolean {
  if (status >= 500) return false;
  const table = M.review.by_status as Record<string, Record<string, unknown>>;
  if (code === null) return lookup(table, status, code) !== undefined;
  return has(table, String(status)) && has(table[String(status)], code);
}

function namesAnEntryField(detail: Record<string, unknown>): boolean {
  const field = typeof detail.field === 'string' ? detail.field : '';
  return typeof detail.entry === 'number' && has(M.medicines.fields, field);
}

/**
 * The words a line opens with (ruling 1 of 14 Dec 2026; correction C1). Of the colons, the commas and
 * the dashes (U+2014, no other) in the line, the one that stands FIRST decides, whichever it is; one
 * that is the line's last character is not looked at.
 *   a colon            the line up to and including it: "PATIENT IDENTIFIERS:"
 *   a comma, a dash    what stands before it, less the spaces at its end: "NOTES CONFLICT"
 *   none               the whole line: "Advice and getting help", "Yours sincerely,"
 */
export function openingOf(line: string): string {
  const at = line.search(/[:,\u2014](?!$)/);
  if (at < 0) return line;
  return line[at] === ':' ? line.slice(0, at + 1) : line.slice(0, at).replace(/ +$/, '');
}

/** What the screen calls a block the document must keep: the opening words of the block's own first line
 *  in the draft, in the template for that block and document. Nothing is searched for, so a label in the
 *  prose, or another "Held back" pointer, cannot lend its name. A block or a document this app has no
 *  template for has no name: never the server's own string (validate.ts does not read such a view). */
export function blockName(b: RequiredBlock, doc: DocKey, docText: string): string {
  const names = M.blocks.names as Record<string, Partial<Record<DocKey, string>>>;
  const template = has(names, b.block) ? names[b.block][doc] : undefined;
  return template ? fmt(template, { found: openingOf(docText.split('\n')[b.start_line] ?? '') }) : '';
}

/**
 * The sentence for a block a final text does not hold (S9 and S10: the author, 13 Dec 2026), or null
 * where the refusal and this screen's own view do not agree.
 *
 * THE SCREEN HOLDS EACH BLOCK THE REFUSAL NAMES TO THE VIEW (correction C2). The server gives a block,
 * and for S9 its neighbours, by its fixed word AND its place in the view's list. If the block at that
 * place is not the one the refusal says, or the reason is not one this app knows, nothing is guessed.
 */
function blockSentence(detail: Record<string, unknown>, ctx: RefusalContext): string | null {
  const { doc, docText = '', blocks = [] } = ctx;
  const named = (entry: unknown): string | null => {
    const { block, at } = (typeof entry === 'object' && entry !== null ? entry : {}) as Record<string, unknown>;
    const b = typeof at === 'number' ? blocks[at] : undefined;
    return doc && b && b.block === block ? blockName(b, doc, docText) : null;
  };
  const block = named(detail);
  if (block === null) return null;
  if (!('reason' in detail)) {
    const ways = M.blocks.ways as Record<string, string>;
    return `${fmt(M.blocks.frame, { block })} ${ways[detail.block as string]}`;
  }
  if (detail.reason === 'no_blank_line_after') return fmt(M.blocks.no_blank_line_after, { block });
  if (detail.reason !== 'out_of_order') return null;
  const before = 'before' in detail ? named(detail.before) : undefined;
  const after = 'after' in detail ? named(detail.after) : undefined;
  if (before === null || after === null) return null;
  const said = M.blocks.out_of_order;
  if (before !== undefined && after !== undefined) return fmt(said.between, { block, before, after });
  if (after !== undefined) return fmt(said.first, { block, after });
  return before !== undefined ? fmt(said.last, { block, before }) : null;
}

/** The message for one refusal of the review API. Unknown pairs get the fallback, which
 *  never tells the clinician to send again without looking. */
export function reviewMessage(
  status: number,
  code: string | null,
  detail: Record<string, unknown> = {},
  ctx: RefusalContext = {},
): Message {
  const table = M.review.by_status as Record<string, Record<string, { text: string; after: string }>>;
  const entry = lookup(table, status, code);
  if (!entry) return { text: M.review.fallback.text, after: 'refresh' };
  const after = entry.after as After;
  const names = (indices: unknown): string[] =>
    (Array.isArray(indices) ? indices : [])
      .filter((i): i is number => typeof i === 'number')
      .map((i) => entryName(ctx.drugNames?.[i], i + 1));

  if (status === 409 && code === 'marks_unresolved') {
    const marked = names(detail.entries);
    // Which of them can never be confirmed (W10 PR B, S3): the server's indices, and only
    // those that are among the entries it names as still marked.
    const still = Array.isArray(detail.entries) ? detail.entries : [];
    const held = names((Array.isArray(detail.not_typable) ? detail.not_typable : []).filter((i) => still.includes(i)));
    const vars = { n: marked.length, names: joinNames(marked) };
    if (held.length === 0) {
      return { text: fmt(marked.length === 1 ? M.review.marks_unresolved_one : entry.text, vars), after };
    }
    const said = M.review.marks_unresolved_not_typable;
    if (marked.length === 1) return { text: fmt(said.one, vars), after };
    if (held.length === marked.length) return { text: fmt(said.all, vars), after };
    const them = held.length === 1 ? said.them.one : said.them.many;
    return { text: fmt(said.some, { ...vars, held: joinNames(held), them }), after };
  }
  if (status === 409 && code === 'status_contradicts_entries') {
    const reasons = M.review.reasons as Record<string, string>;
    const reason = typeof detail.reason === 'string' ? reasons[detail.reason] : undefined;
    if (!reason) return { text: M.review.fallback.text, after: 'refresh' };
    return { text: fmt(reason, { names: joinNames(names(detail.entries)) }), after };
  }
  if (status === 422 && code === 'edit_invalid') {
    const field = typeof detail.field === 'string' ? detail.field : '';
    const labels = M.medicines.fields as Record<string, string>;
    if (namesAnEntryField(detail)) {
      return {
        text: fmt(M.review.edit_invalid.entry_field, { ...LIMIT_VARS, field: labels[field], n: (detail.entry as number) + 1 }),
        after,
      };
    }
    if (field === 'advice') return { text: fmt(M.review.edit_invalid.advice, LIMIT_VARS), after };
    if (field === 'text') return { text: fmt(M.review.edit_invalid.text, LIMIT_VARS), after };
    return { text: M.review.edit_invalid.other, after };
  }
  if (status === 422 && code === 'required_block_missing') {
    const text = blockSentence(detail, ctx);
    return text === null ? { text: M.review.fallback.text, after: 'refresh' } : { text, after };
  }
  // A sentence may quote a limit (409 `advice_not_typable`, S6 of 13 Dec 2026): the server's own.
  return { text: fmt(entry.text, LIMIT_VARS), after };
}

/** The sentence for an answered refusal of POST /generate. A 5xx with a code the dispatcher
 *  gives (`dispatch_failed`, `worker_invoke_failed`) says the generation could not be
 *  started. A 5xx with no such code (a gateway timeout, an error page) says only what is
 *  known: the generation may have started, and with a new key it will not be found again
 *  (Codex re-check 1, finding 6). Below 500 a refusal is read by its status. */
export function dispatchMessage(status: number, code: string | null): string {
  const table = M.dispatch.by_status as Record<string, Record<string, string>>;
  const byCode = has(table, String(status)) ? table[String(status)] : undefined;
  if (byCode && code !== null && has(byCode, code)) return fmt(byCode[code], LIMIT_VARS);
  if (status >= 500) return M.dispatch.uncertain;
  return fmt(lookup(table, status, code) ?? M.dispatch.fallback, LIMIT_VARS);
}

/** The status endpoint's refusals that end the wait (signed out, not found). Anything else
 *  (a server failure, an answer nobody can read) is tried again by the poll. */
export function statusMessage(status: number, code: string | null): string | undefined {
  if (status >= 500) return undefined;
  return lookup(M.status.by_status as Record<string, Record<string, string>>, status, code);
}

export function docTitle(doc: DocKey): string {
  return M.documents[doc].title;
}

export function listOfDocs(docs: DocKey[]): string {
  return joined(docs.map((d) => M.documents[d].name));
}

function joined(names: string[]): string {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

/** Units as the screen names them in a sentence (decision 45, H5): the medicines list, the safety-net
 *  advice and each document's name, in the order the review takes them, joined as listOfDocs joins. */
export function listOfUnits(units: UnitKey[]): string {
  const order: UnitKey[] = [UNIT_5A, UNIT_5B, ...DOCS];
  const names = M.screen.unit_names as Record<string, string>;
  return joined(order.filter((u) => units.includes(u))
    .map((u) => (u === UNIT_5A || u === UNIT_5B ? names[u] : M.documents[u as DocKey].name)));
}

/** A warning's heading as the document itself prints it, so the clinician can find it. */
export function warningHeading(part: string, heading: string, docText: string): string {
  if (part === 'C') {
    const c = M.warnings.headings.c as Record<string, string[]>;
    if (!has(c, heading)) return M.warnings.unknown_heading;
    const lines = docText.split('\n');
    return c[heading].find((v) => lines.includes(v)) ?? c[heading][0];
  }
  const ab = M.warnings.headings.ab as Record<string, string>;
  return has(ab, heading) ? ab[heading] : M.warnings.unknown_heading;
}

/** A warning's kind in plain words. A kind this app does not know is never shown as text:
 *  it gets one fixed sentence (Codex round 1, finding 9). */
export function warningText(kind: string): string {
  const kinds = M.warnings.kinds as Record<string, string>;
  return has(kinds, kind) ? kinds[kind] : M.warnings.unknown_kind;
}

export function localDateTime(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
}

export function localTime(iso: string | number): string {
  return new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
}

export function ageText(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  const hours = h === 1 ? '1 hour' : `${h} hours`;
  const mins = m === 1 ? '1 minute' : `${m} minutes`;
  if (h === 0) return mins;
  return m === 0 ? hours : `${hours} ${mins}`;
}

/** Why an entry is marked, as sentences. A fail-safe mark sets the entry "unverified"
 *  even where its citation did verify, so on an entry with fail-safe reasons the reason
 *  sentences are shown INSTEAD of the unverified sentence (CSO ruling T2, 5 Dec 2026).
 *  A mark or a reason this app does not know is left out here and never shown as text:
 *  `hasUnknownReason` says so, and the entry gets one fixed sentence for it. */
export function markSentences(entry: Entry): string[] {
  const marks = M.medicines.marks as Record<string, string>;
  const failsafe = M.medicines.failsafe as Record<string, string>;
  const out: string[] = [];
  for (const mark of entry.marks) {
    if (mark === 'unverified' && entry.failsafe_reasons.length > 0) {
      for (const reason of entry.failsafe_reasons) if (has(failsafe, reason)) out.push(failsafe[reason]);
    } else if (mark === MARK_NOT_TYPABLE) {
      // S1 (13 Dec 2026): the reason, with the fields the view names by their labels here.
      const labels = M.medicines.fields as Record<string, string>;
      const fields = entry.not_typable_fields.filter((f) => has(labels, f)).map((f) => labels[f]).join(', ');
      out.push(fmt(marks[mark], { ...LIMIT_VARS, fields }));
    } else if (has(marks, mark)) {
      out.push(marks[mark]);
    }
  }
  return out;
}

/** True for an entry with the review's own mark: it cannot be confirmed as written, so it has
 *  no confirm tick, and S2 stands in place of the marked sentence (W10 PR B). */
export function cannotBeConfirmed(entry: Entry): boolean {
  return entry.marks.includes(MARK_NOT_TYPABLE);
}

/** The checks on an entry (CSO ruling 11, 5 Dec 2026). They are shown on an entry the
 *  draft wrote, marked or not, and on one the clinician CONFIRMED unchanged: the draft
 *  still says what it said. They are not shown on an entry the clinician changed or
 *  added: they describe values that are no longer there. One is shown there too: "more than
 *  once" describes the list as it now stands, entries changed or added by hand included
 *  (decision 44; decision 65, ruling 3: ruling 11 does not cover it). */
export function checkSentences(entry: Entry): string[] {
  const byHand = entry.clinician === 'edited' || entry.clinician === 'added';
  const checks = M.medicines.checks as Record<string, string>;
  return entry.checks.filter((c) => has(checks, c) && (!byHand || c === DUPLICATE_DRUG)).map((c) => checks[c]);
}

const CHANGE_TAGS = ['increased', 'decreased', 'changed'];       // reconcile.py's own; `row_checks` in the fixtures pins it

/**
 * What the view says of an entry's boxes, WHILE THEY ARE BEING EDITED (Codex re-check 3 on PR #34; decision 61, ruling
 * 3). Three of the view's sentences describe the values in the boxes, and are shown only while they are true of them:
 *   previous_missing             5a's own condition (reconcile.py:237-238): increased or decreased, and no earlier dose
 *   previous_on_unchanged_tag    5a's (:239-240): an earlier dose or frequency, and no change word
 *   not_typable, "Found in"      names the boxes that still hold what the draft wrote, to the letter; with none, no sentence
 * So a warning does not go while another value changes and it is still true: once saved, an entry the clinician changed
 * shows no check but "more than once", and it would not come back. Nothing is added that the view did not give. The
 * entry stays marked, and without a confirm tick, until it is saved: that is read from the view's own entry
 * (`cannotBeConfirmed`).
 */
export function stillTrueOf(entry: Entry, row: Row): Entry {
  const blank = (value: string) => pyStrip(value) === '';        // reconcile._none_if_blank
  const holds: Record<string, boolean> = {
    previous_missing: ['increased', 'decreased'].includes(row.tag) && blank(row.previous_dose),
    previous_on_unchanged_tag: !CHANGE_TAGS.includes(row.tag) && !(blank(row.previous_dose) && blank(row.previous_frequency)),
  };
  const fields = entry.not_typable_fields.filter((f) => row[f as TextField] === (entry[f as TextField] ?? ''));
  return {
    ...entry,
    checks: entry.checks.filter((c) => !has(holds, c) || holds[c]),
    marks: entry.marks.filter((m) => m !== MARK_NOT_TYPABLE || fields.length > 0),
    not_typable_fields: fields,
  };
}

/** Why a CONFIRMED entry was marked, as far as the view still says: its fail-safe
 *  reasons. (Its marks are cleared by the confirmation, so "notes disagree" and
 *  "inferred" are no longer in the view.) Shown under "Confirmed by you". */
export function confirmedReasonSentences(entry: Entry): string[] {
  if (entry.clinician !== 'confirmed') return [];
  const failsafe = M.medicines.failsafe as Record<string, string>;
  return entry.failsafe_reasons.filter((r) => has(failsafe, r)).map((r) => failsafe[r]);
}

/** True when the entry carries a mark, a check or a fail-safe reason this app has no
 *  sentence for, in a place where it would have been shown. */
export function hasUnknownReason(entry: Entry): boolean {
  if (entry.clinician === 'edited' || entry.clinician === 'added') return false;
  const unknown = (values: string[], table: object) => values.some((v) => !has(table, v));
  const reasonsShown = entry.clinician === 'confirmed' || entry.marks.includes('unverified');
  return unknown(entry.marks, M.medicines.marks)
    || unknown(entry.checks, M.medicines.checks)
    || (reasonsShown && unknown(entry.failsafe_reasons, M.medicines.failsafe));
}
