import raw from './messages.json';
import { hasDirectionControl } from './hidden';
import { DOCS, MARK_NOT_TYPABLE, TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { ReviewView } from './types';

/**
 * Reading an answer (Codex round 1, findings 1, 5 and 9; CSO rulings of 5 Dec 2026).
 *
 * A VIEW IS OF THIS SCREEN'S VERSION, OR IT IS NOT READ (TI-W10-69; ADR-013, "The version check").
 * The screen and the review function agree on one whole number for what the view, a request and
 * a refusal hold and mean. The view's is compared before any other field, so a view of another
 * version is refused whatever its medicines list holds, and whichever generation it is of.
 *
 * AN ANSWER BELONGS TO ITS REQUEST. A review view is used only if its `job_id` is the id
 * that was asked for. A job id is a ULID, the dispatcher's format, or it is not a job id.
 *
 * A VIEW IS READ STRICTLY. Every field the screen reads has the type the screen expects.
 * A value that decides what is SENT or what is PROTECTED (a discharge status, a tag, a
 * recorded action, a clinician state, a required block name, a citation role) must be one
 * this app knows: there is no sentence for an unknown one, and a select box cannot show
 * one, so such a view is unreadable and there is no review screen. A value that is only
 * EXPLAINED to the clinician (a warning kind or heading, a mark, a check, a fail-safe
 * reason) may be unknown: it is never shown as text, and gets a fixed local sentence.
 */

/** The dispatcher's job id (pinned to the server's own pattern by pytest). */
export const ULID = new RegExp(raw.rules.job_id_pattern);
const HEX64 = /^[0-9a-f]{64}$/;
/** A citation's line id, as the pipeline writes it. Anything else is not shown. */
export const LINE_ID = new RegExp(raw.rules.line_id_pattern);
/** A plain token (a model id, an error code): nothing that could read as a sentence. */
const TOKEN = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}$/;

export function isUlid(value: unknown): value is string {
  return typeof value === 'string' && ULID.test(value);
}

export function token(value: unknown): string | null {
  return typeof value === 'string' && TOKEN.test(value) ? value : null;
}

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);
const isStr = (v: unknown): v is string => typeof v === 'string';
const isInt = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v);
const strOrNull = (v: unknown) => v === null || isStr(v);
const strings = (v: unknown): v is string[] => Array.isArray(v) && v.every(isStr);
const own = (table: object, key: unknown) => isStr(key) && Object.prototype.hasOwnProperty.call(table, key);

const ACTIONS: readonly string[] = raw.rules.recorded_actions;
const CLINICIAN: readonly string[] = raw.rules.clinician_states;
const QUOTE_STATES: readonly string[] = ['shown', 'did_not_match', 'not_kept'];

function stateOk(v: unknown): boolean {
  return v === null || (isObj(v) && isStr(v.action) && ACTIONS.includes(v.action) && isInt(v.seq) && v.seq >= 1);
}

function unitBase(v: unknown): v is Obj {
  return isObj(v) && isStr(v.sha256) && HEX64.test(v.sha256) && stateOk(v.state);
}

function entryOk(v: unknown): boolean {
  if (!isObj(v)) return false;
  if (!(v.entry_id === null || isStr(v.entry_id))) return false;
  // Whose the draft's warnings and citations are (H7): said of every entry the draft wrote, and of no other.
  if (v.entry_id === null ? v.draft_drug !== null : !isStr(v.draft_drug)) return false;
  if (!TEXT_FIELDS.every((f) => strOrNull(v[f]))) return false;
  if (!own(raw.medicines.tags, v.tag)) return false;
  if (!(v.clinician === null || (isStr(v.clinician) && CLINICIAN.includes(v.clinician)))) return false;
  if (!strings(v.marks) || !strings(v.failsafe_reasons) || !strings(v.checks)) return false;
  // THE REVIEW'S OWN MARK DECIDES WHAT IS SENT (W10 PR B): an entry that has it gets no confirm
  // tick. So what the view says about it must be whole: the fields are ones this app has a
  // label for, and they are named exactly when the mark is there.
  const held = v.not_typable_fields;
  if (!strings(held) || !held.every((f) => (TEXT_FIELDS as readonly string[]).includes(f))) return false;
  if ((held.length > 0) !== v.marks.includes(MARK_NOT_TYPABLE)) return false;
  if (!Array.isArray(v.cites) || !isInt(v.cites_omitted) || v.cites_omitted < 0) return false;
  // A quote comes only with a citation that verified (Codex round 1 on PR #34, finding 6).
  return v.cites.every((c) => isObj(c) && own(raw.medicines.cite_roles, c.role)
    && (c.lines === null || strings(c.lines)) && strOrNull(c.quote)
    && isStr(c.quote_state) && QUOTE_STATES.includes(c.quote_state)
    && (c.quote_state === 'shown') === isStr(c.quote));
}

/** PART A's blocks are the two step units and nothing else (Codex re-check 1, finding 5):
 *  exactly the two known keys; each range two integers with
 *  0 <= start_line < end_line <= the number of lines in the document; and the two ranges
 *  do not overlap. Anything else and the screen could draw a decision control over the
 *  wrong lines, so the view is not read. What each range HOLDS is checked by
 *  `stepBlocksHold`, below. */
function stepBlocksOk(blocks: unknown, lineCount: number): boolean {
  if (!isObj(blocks)) return false;
  const keys = Object.keys(blocks).sort();
  if (keys.length !== 2 || keys[0] !== [UNIT_5A, UNIT_5B].sort()[0] || keys[1] !== [UNIT_5A, UNIT_5B].sort()[1]) return false;
  const ranges: [number, number][] = [];
  for (const unit of [UNIT_5A, UNIT_5B]) {
    const range = blocks[unit];
    if (!isObj(range) || Object.keys(range).sort().join() !== 'end_line,start_line') return false;
    if (!isInt(range.start_line) || !isInt(range.end_line)) return false;
    if (range.start_line < 0 || range.start_line >= range.end_line || range.end_line > lineCount) return false;
    ranges.push([range.start_line, range.end_line]);
  }
  const [a, b] = ranges;
  return a[1] <= b[0] || b[1] <= a[0];
}

const HEADINGS = raw.rules.step_block_headings as Record<string, string>;
const sameLines = (a: string[], b: string[]) => a.length === b.length && a.every((line, i) => line === b[i]);

/**
 * A STEP CONTROL SHOWS ITS OWN STEP (Codex re-check 2, finding 1). Two well-formed ranges
 * can still be the wrong way round, and the advice would then be confirmed over the
 * medicine lines. So each range must hold the block review_render renders for that unit,
 * as far as the view itself can show it. The three server strings used here are pinned to
 * review_render by pytest (tests/test_review_messages.py), which also holds the same rule
 * to every route of the render.
 *
 *   5a  starts on the medications heading and holds at least one more line. The rest is
 *       the medicines box, printed from stored entries the view does not carry whole.
 *   5b  starts on the safety-net heading. Then:
 *       - advice the clinician edited: EXACTLY the lines of `advice_text`, a blank line,
 *         the pinned label line and the pinned line; or, with no advice, the pinned line.
 *         review_render builds the block from these and nothing else.
 *       - the draft's own advice: the pinned line alone, or lines that end with a blank
 *         line, the pinned label line and the pinned line. The lines before are the
 *         draft's quotes with their citations, which the view does not carry.
 *
 * A view is never refused for what the clinician typed: on the edited route the block
 * that is expected is built from `advice_text` itself, whatever its lines are.
 */
function stepBlocksHold(text: string, blocks: Obj, advice: Obj): boolean {
  const lines = text.split('\n');
  const linesOf = (unit: string) => {
    const range = blocks[unit] as { start_line: number; end_line: number };
    return lines.slice(range.start_line, range.end_line);
  };
  const meds = linesOf(UNIT_5A);
  if (meds[0] !== HEADINGS[UNIT_5A] || meds.length < 2) return false;
  const block = linesOf(UNIT_5B);
  if (block[0] !== HEADINGS[UNIT_5B]) return false;
  const pinned = advice.pinned_line as string;
  const tail = ['', raw.rules.pinned_label_line, pinned];
  if (advice.edited === true) {
    const typed = advice.advice_text as string;
    return sameLines(block.slice(1), typed === '' ? [pinned] : [...typed.split('\n'), ...tail]);
  }
  return sameLines(block.slice(1), [pinned]) || (block.length >= 5 && sameLines(block.slice(-3), tail));
}

/**
 * THE BLOCKS A DOCUMENT MUST KEEP, EACH ON ITS OWN LINES (W10 PR B2; ruling a2 of 4 Dec 2026). The
 * screen names a block from the first line of its range, in the list beside the editor and in a refusal.
 * So each is a block this app has a name for IN THIS DOCUMENT, with exactly its word and its range; each
 * range is whole numbers with 0 <= start_line < end_line <= the number of lines in the document; and no
 * two blocks share a line, except PART C's pinned line, which is the last line of its advice section.
 * In PART A the two step units are listed here and in `blocks`: the same lines in both.
 * These are the server's own fields about themselves, and it checks them before it sends them
 * (review_render, `_anchored`): a view that fails here is not the server's.
 */
function requiredBlocksOk(value: unknown, doc: string, lineCount: number, stepBlocks: unknown): boolean {
  if (!Array.isArray(value)) return false;
  const names = raw.blocks.names as Record<string, object>;
  const wellFormed = value.every((b) => isObj(b) && Object.keys(b).sort().join() === 'block,end_line,start_line'
    && own(names, b.block) && own(names[b.block as string], doc)
    && isInt(b.start_line) && isInt(b.end_line)
    && b.start_line >= 0 && b.start_line < b.end_line && b.end_line <= lineCount);
  if (!wellFormed) return false;
  const all = value as { block: string; start_line: number; end_line: number }[];
  const of = (name: string) => all.filter((b) => b.block === name);

  const placed = all.filter((b) => b.block !== 'pinned_line').sort((a, b) => a.start_line - b.start_line);
  if (placed.some((b, i) => i > 0 && b.start_line < placed[i - 1].end_line)) return false;
  const pinned = of('pinned_line');
  if (pinned.length > 1) return false;
  if (pinned.length === 1) {
    const section = of('safety_net')[0];
    if (!section || pinned[0].end_line !== section.end_line || pinned[0].start_line !== section.end_line - 1) return false;
  }
  if (doc !== 'part_a') return true;
  const ranges = stepBlocks as Record<string, { start_line: number; end_line: number }>;
  return ([['medications', UNIT_5A], ['safety_net', UNIT_5B]] as const).every(([name, unit]) => {
    const found = of(name);
    return found.length === 1 && found[0].start_line === ranges[unit].start_line && found[0].end_line === ranges[unit].end_line;
  });
}

function documentOk(v: unknown, doc: string): boolean {
  if (!unitBase(v)) return false;
  if (!isStr(v.text) || !strOrNull(v.final_text) || typeof v.can_release !== 'boolean') return false;
  if (v.final_text && hasDirectionControl(v.final_text)) return false;
  const lineCount = v.text.split('\n').length;
  if (doc === 'part_a' && !stepBlocksOk(v.blocks, lineCount)) return false;
  if (!requiredBlocksOk(v.required_blocks, doc, lineCount, v.blocks)) return false;
  if (doc === 'part_c' && !isStr(v.banner)) return false;
  return true;
}

/** This screen's number, exactly: what it sends in the query of every review request and in the body of every
 *  decision, and what a view must carry. */
export const CONTRACT = raw.rules.contract;
const sameContract = (body: unknown): body is Obj => isObj(body) && body.contract === CONTRACT;

/** True when `body` says it is about another generation: a well-formed job id that is not
 *  the one asked for. (No id, or one that is not a job id, is a body this app cannot use; so
 *  is one of another version, whichever generation it is of: reading again cannot mend it.) */
export function isOtherJob(body: unknown, jobId: string): boolean {
  return sameContract(body) && isUlid(body.job_id) && body.job_id !== jobId;
}

/** The view, if `body` is a readable view of the generation `jobId`; otherwise null. */
export function readView(body: unknown, jobId: string): ReviewView | null {
  if (!sameContract(body)) return null;
  if (body.job_id !== jobId || !isUlid(body.job_id)) return null;
  if (!isInt(body.review_rev) || body.review_rev < 0) return null;
  if (typeof body.finalised !== 'boolean' || typeof body.documents_open !== 'boolean') return null;
  if (!isInt(body.expires_at) || !Number.isFinite(new Date(body.expires_at * 1000).getTime())) return null;
  if (!strOrNull(body.completed_at ?? null)) return null;
  const units = body.units;
  if (!isObj(units)) return null;

  const meds = units[UNIT_5A];
  if (!unitBase(meds) || !own(raw.medicines.status, meds.discharge_status)) return null;
  if (!Array.isArray(meds.entries) || !meds.entries.every(entryOk)) return null;
  // ONE ENTRY, ONE ROW (Codex re-check 2, finding 6). The review function refuses a list
  // that repeats an id, so a view that holds one is not the server's; and one tick on such
  // a view would change two rows.
  const ids = (meds.entries as Obj[]).map((e) => e.entry_id).filter((id) => id !== null);
  if (new Set(ids).size !== ids.length) return null;

  const advice = units[UNIT_5B];
  if (!unitBase(advice) || !isStr(advice.advice_text) || !isStr(advice.pinned_line)) return null;
  if (typeof advice.edited !== 'boolean' || typeof advice.can_confirm !== 'boolean') return null;

  for (const doc of DOCS) if (!documentOk(units[doc], doc)) return null;
  const partA = units.part_a as Obj;
  if (!stepBlocksHold(partA.text as string, partA.blocks as Obj, advice)) return null;

  const warnings = body.warnings;
  if (!Array.isArray(warnings)) return null;
  for (const w of warnings) {
    if (!isObj(w) || !isStr(w.part) || !isStr(w.heading) || !isStr(w.kind)) return null;
    if (!(w.sentence === null || w.sentence === undefined || isInt(w.sentence))) return null;
  }
  return body as unknown as ReviewView;
}
