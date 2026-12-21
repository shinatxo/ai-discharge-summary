import { act, cleanup, fireEvent, screen, within } from '@testing-library/react';

import { bodyOf, normalAdvice } from '../review/drafts';
import { pyRstrip } from '../review/notesHash';
import { M, fmt, listOfUnits } from '../review/text';
import { DOCS, UNIT_5A, UNIT_5B } from '../review/types';
import type { DocKey, ReviewView, UnitKey } from '../review/types';
import { FakeBroadcastChannel } from './channel';
import { TITLES, fixtures, generate, startApp, viewOf } from './harness';
import type { FakeApi, Reply, ViewName } from './harness';

/**
 * FINDING 1'S CLASS, DRIVEN AS SEQUENCES (Codex re-check 1 on PR #34; decisions 47 and 48, R-D).
 *
 * Two invented generations are open. The test is the server: it keeps each generation's review state, answers
 * every read at once from it, and holds every decision until a step answers it. It keeps its own model of the
 * rule, from what it sent and received, never from the screen's state:
 *   (a) a record for every decision sent, removed only by its own answer; an answer that said nothing is
 *       settled by any view beyond the revision the decision was sent at (a read, or a 201's own view);
 *   (b) nothing that could finish the review is sent while a record is unsettled (finishing is review_app's
 *       flip rule, `_flips`, applied to the server's own state at the decision's revision);
 *   (c) a refused or unclear decision marks its unit, until a later decision on it is answered 201 or the
 *       mark is dismissed; nothing that could finish the review is sent while a unit is marked, except the
 *       decision on the marked document itself, which is how its mark is cleared;
 *   and nothing at all is sent while a decision that could finish the review is unsettled.
 * After every step it checks (b) and the frozen screen (at each decision the server receives), (c) on every
 * unit the screen shows, and that H1, H2 and H5 each show exactly when the model makes them true.
 *
 * Three parts (decisions 48 and 49), each deterministic (mulberry32, below; no dependency): every sequence of one
 * or two core steps, from two starts; 300 runs of 12 steps drawn uniformly, seed 47; and 700 runs of 12 steps
 * drawn with weights towards the class's states, seed 47 again. Each part runs every run, then says how many
 * failed and which was first: its run, its step, what failed and its steps.
 *
 * This module holds the server, the model, the steps and the checks. The parts are three test files, so that vitest
 * runs them side by side, each in a process and a document of its own (decision 61, ruling 6): the core sequences and
 * the model's own tests in review/sequence.test.tsx, part one in sequence.uniform.test.tsx, part two in
 * sequence.weighted.test.tsx. Never two runs at once in one file: a run is the whole page.
 */

const H1 = M.screen.unanswered_waiting;
const H2 = M.screen.unanswered_unknown;
const UNITS: UnitKey[] = [UNIT_5A, UNIT_5B, ...DOCS];
const LABELS = ['BED-4-ZZ', 'BED-9-QQ'] as const;
const OTHER_JOB = '01HZZZAAAAAAAAAAAAAAAAAA05';

export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// --- the server -----------------------------------------------------------------------------------------------

type Recorded = 'accepted_unchanged' | 'edited' | 'rejected';
export type Action = 'accept' | 'edit' | 'reject';
/** A recorded decision, and what review_app binds it to: `text`, the document's text version it was decided on; `steps`,
 *  the two step units' content versions then (an edited document's bound; B's accept reads the medicines'); `meds`, the
 *  medicines' content version a confirmed advice decision was made against. */
interface Decision { action: Recorded; seq: number; text?: number; steps?: [number, number]; meds?: number }
export interface State {
  rev: number;
  units: Record<UnitKey, Decision | null>;
  /** How often each unit has been decided. Kept when a reset drops the decision (review_app's `seqs`). */
  seqs: Record<UnitKey, number>;
  finalText: Record<DocKey, string | null>;
  finalised: boolean;
  /** Each step unit's content version (a change moves its hash). A version is a content: the medicines' goes on by one
   *  with every edit (each edit here types a new dose), and the advice's is its text's place in `advice`. */
  h5a: number;
  h5b: number;
  /** Every advice text this review has held, the one it started with first. */
  advice: string[];
}

const isDoc = (u: UnitKey): u is DocKey => (DOCS as readonly string[]).includes(u);
const stepsDecided = (u: State['units']) => [UNIT_5A, UNIT_5B].every((s) => u[s as UnitKey] && u[s as UnitKey]?.action !== 'rejected');
/** review_app._flips (review_app.py:320-327): both step units decided and not rejected, all three documents decided,
 *  one not rejected. */
const flips = (u: State['units']) => stepsDecided(u) && DOCS.every((d) => u[d]) && DOCS.some((d) => u[d]?.action !== 'rejected');

/** Which documents a step edit renders again: what the real review function did to their hashes (the fixtures),
 *  a changed dose from two_documents_decided, and changed advice from before_step_edit. */
const changedDocs = (a: ViewName, b: ViewName) => DOCS.filter((d) => viewOf(a).units[d].sha256 !== viewOf(b).units[d].sha256);
const RERENDERS: Record<string, DocKey[]> = {
  [UNIT_5A]: changedDocs('two_documents_decided', 'reset_medicines_changed'),
  [UNIT_5B]: changedDocs('before_step_edit', 'after_step_edit'),
};
/** A document's text version: the content of the step units it is rendered from. */
const textOf = (s: State, d: DocKey) => (RERENDERS[UNIT_5A].includes(d) ? s.h5a * 64 : 0) + (RERENDERS[UNIT_5B].includes(d) ? s.h5b : 0);

/** REVIEW_APP'S RESET RULE, transcribed as `flips` is (Codex re-check 2 on PR #34, finding 4): State.is_current
 *  (review_app.py:457-467), which drop_stale (:469-473) applies to every decision after each step decision
 *  (_decide_step, :826); a document decision (_decide_document, :835-856) drops nothing else. A decision stays while
 *  its bound holds (decision_bound, :446-455): a document's, its own text; an edited document's, both step units'
 *  content too; B's accept, the medicines' content too; the advice confirmed (the fixtures' advice is never empty), the
 *  medicines' content too. A step rejection changes no content, so it keeps every decision. */
function current(n: State, unit: UnitKey, d: Decision): boolean {
  if (isDoc(unit)) {
    if (d.text !== textOf(n, unit)) return false;
    if (d.action === 'edited' && (d.steps?.[0] !== n.h5a || d.steps?.[1] !== n.h5b)) return false;
    return !(unit === 'part_b' && d.action === 'accepted_unchanged' && d.steps?.[0] !== n.h5a);
  }
  return unit !== UNIT_5B || d.action === 'rejected' || d.meds === n.h5a;
}

/** ONE DECISION, AS REVIEW_APP RECORDS IT (Codex re-check 3 on PR #34, finding 6), each rule by its line there:
 *   the number     one counter per unit, one more each time it is decided, whatever a reset dropped (:869, :879);
 *   the action     from the content, not the button. A step: "accepted_unchanged" where the unit's content is the
 *                  draft's (:823, :797, :804). A document: where its final text is the text rendered now (:853);
 *   the final text of a document: rejected, none (:840). Accepted, the text rendered now, PART C's below its banner.
 *                  Typed, what was typed, with one line break at its end (review_render.final_document).
 * The medicines of these fixtures are never the draft's again: confirming their marks is itself a change.
 * What it does not follow: a document's TEXT after a step change (`textOf` moves its hash alone), so a document accepted
 * then is given the text it had before. */
export function apply(s: State, unit: UnitKey, action: Action, edit: unknown, base: ReviewView): State {
  const n = structuredClone(s);
  n.rev += 1;
  n.seqs[unit] += 1;
  const seq = n.seqs[unit];
  if (isDoc(unit)) {
    const rendered = bodyOf(base.units[unit]);
    const typed = (edit as { text: string } | undefined)?.text;
    const final = action === 'edit' ? `${pyRstrip(typed as string)}\n` : rendered;
    n.finalText[unit] = action === 'reject' ? null : final;
    n.units[unit] = { action: action === 'reject' ? 'rejected' : final === rendered ? 'accepted_unchanged' : 'edited',
      seq, text: textOf(n, unit), steps: [n.h5a, n.h5b] };
  } else {
    if (action === 'edit' && unit === UNIT_5A) n.h5a += 1;
    if (action === 'edit' && unit === UNIT_5B) {
      const typed = normalAdvice((edit as { advice: string }).advice);
      if (!n.advice.includes(typed)) n.advice.push(typed);
      n.h5b = n.advice.indexOf(typed);
    }
    const drafted = unit === UNIT_5B && !base.units[UNIT_5B].edited && n.h5b === 0;
    n.units[unit] = { action: action === 'reject' ? 'rejected' : drafted ? 'accepted_unchanged' : 'edited', seq, meds: n.h5a };
    for (const u of UNITS) {
      const d = n.units[u];
      if (d && !current(n, u, d)) {
        n.units[u] = null;
        if (isDoc(u)) n.finalText[u] = null;
      }
    }
  }
  n.finalised = flips(n.units);
  return n;
}

/** The server's state for a view of the fixtures: what start() begins from. Every decision it records was made on the
 *  content it shows (version 0). */
export function stateOf(view: ReviewView): State {
  const units = Object.fromEntries(UNITS.map((u) => {
    const st = view.units[u].state;
    return [u, st ? { action: st.action as Recorded, seq: st.seq, text: 0, steps: [0, 0], meds: 0 } : null];
  })) as State['units'];
  const seqs = Object.fromEntries(UNITS.map((u) => [u, view.units[u].state?.seq ?? 0])) as State['seqs'];
  const finalText = Object.fromEntries(DOCS.map((d) => [d, view.units[d].final_text])) as State['finalText'];
  return { rev: view.review_rev, units, seqs, finalText, finalised: false, h5a: 0, h5b: 0, advice: [view.units[UNIT_5B].advice_text] };
}

const shifted = (sha: string, by: number) => sha.slice(0, 60) + (parseInt(sha.slice(60), 16) ^ by).toString(16).padStart(4, '0');

export function viewAt(job: Job, s: State): ReviewView {
  const v = structuredClone(job.base);
  v.review_rev = s.rev;
  v.finalised = s.finalised;
  v.finalised_at = s.finalised ? '2026-12-04T10:20:00+00:00' : null;
  v.documents_open = !s.finalised && stepsDecided(s.units);
  for (const u of UNITS) {
    const d = s.units[u];
    v.units[u].state = d ? { action: d.action, seq: d.seq } : null;
  }
  v.units[UNIT_5A].sha256 = shifted(job.base.units[UNIT_5A].sha256, s.h5a);
  v.units[UNIT_5B].sha256 = shifted(job.base.units[UNIT_5B].sha256, s.h5b);
  for (const d of DOCS) {
    const recorded = s.units[d];
    v.units[d].final_text = recorded && recorded.action !== 'rejected' ? s.finalText[d] : null;
    v.units[d].can_release = s.finalised && v.units[d].final_text !== null;
    v.units[d].sha256 = shifted(job.base.units[d].sha256, textOf(s, d));
  }
  return v;
}

// --- the model of the rule ------------------------------------------------------------------------------------

interface Record_ { n: number; unit: UnitKey; action: Action; rev: number; final: boolean; outcome: 'waiting' | 'unknown'; mount: number }
export interface Job {
  id: string;
  label: string;
  base: ReviewView;
  server: State;
  history: Map<number, State>;
  /** Which opening of this generation's review screen is the current one. */
  mount: number;
  /** The revision the review screen now shows, or null while it shows none. */
  screenRev: number | null;
  records: Record_[];
  marks: Map<UnitKey, number>;
  recorded: Map<UnitKey, number>;
  seen: number;
  next: number;
  /** A decision on it was answered 410: nothing more may be sent for it. */
  expired: boolean;
}

function mark(job: Job, r: Record_): void {
  if ((job.recorded.get(r.unit) ?? 0) > r.n) return;
  job.marks.set(r.unit, Math.max(job.marks.get(r.unit) ?? 0, r.n));
}
function drop(job: Job, r: Record_): void {
  job.records.splice(job.records.indexOf(r), 1);
}
function settleUnknown(job: Job, rev: number): void {
  for (const r of job.records.filter((x) => x.outcome === 'unknown' && rev > x.rev)) { drop(job, r); mark(job, r); }
}

// --- one run --------------------------------------------------------------------------------------------------

interface Held { job: Job; record: Record_; body: Record<string, unknown>; resolve: (reply: Reply) => void }
type Answer = '201' | '409' | '422' | '410' | '401' | 'none';
type Step =
  | { kind: 'decide'; unit: UnitKey; action: Action }
  | { kind: 'answer'; reply: Answer; pick: 'oldest' | number }
  | { kind: 'leave' } | { kind: 'tab'; doc: DocKey } | { kind: 'generation' } | { kind: 'editor' }
  | { kind: 'reread' } | { kind: 'try' } | { kind: 'dismiss' };

const name = (s: Step): string => {
  switch (s.kind) {
    case 'decide': return `${s.action} ${s.unit}`;
    case 'answer': return `answer ${s.pick === 'oldest' ? 'the oldest' : `#${s.pick}`} ${s.reply}`;
    case 'tab': return `show ${s.doc}`;
    default: return s.kind;
  }
};

/** What the runs reached, counted over every check: a guard against a run that tests nothing. `ownMarked`: a
 *  finishing decision sent on its own marked document, which (c) does not hold (decision 49). `expiredAway`: a
 *  generation that expired while another was on screen, opened again and held to its ending (Codex re-check 3 on
 *  PR #34, finding 7). */
export const reached = { posts: 0, finishing: 0, ownMarked: 0, h1: 0, h2: 0, h5: 0, marks: 0, outOfOrder: 0, expiredAway: 0 };

const flush = () => act(async () => { for (let i = 0; i < 8; i += 1) await new Promise((r) => setTimeout(r, 0)); });

export class Run {
  api!: FakeApi;
  jobs: Job[] = [];
  current = 0;
  held: Held[] = [];
  problems: string[] = [];
  ended = false;
  /** How the run ended: a 410 for this job, or a 401 (Codex re-check 2 on PR #34, finding 4: assert the outcome). */
  ending: { kind: '410' | '401'; job: Job } | null = null;
  signedOut = false;
  edits = 0;

  async start(): Promise<void> {
    const one = viewOf('two_documents_decided');
    const two = viewOf('two_documents_decided');
    two.job_id = OTHER_JOB;
    this.api = startApp();
    for (const [i, view] of [one, two].entries()) {
      const server = stateOf(view);
      this.jobs.push({ id: view.job_id, label: LABELS[i], base: view, server, history: new Map([[server.rev, server]]),
        mount: 0, screenRev: null, records: [], marks: new Map(), recorded: new Map(), seen: -1, next: 1, expired: false });
      this.api.queue(view);
    }
    this.api.onGetReview = (jobId) => this.read(jobId);
    this.api.onPostReview = (jobId, body) => this.post(jobId, body);
    for (const job of this.jobs) {
      if (job !== this.jobs[0]) fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
      job.mount += 1;
      job.screenRev = null;
      await generate(job.label);
      await screen.findByRole('tablist');
    }
    await this.open(0);
  }

  job(id: string): Job { return this.jobs.find((j) => j.id === id) as Job; }

  read(jobId: string): Reply {
    const job = this.job(jobId);
    if (job.expired) {                       // the server has nothing left to give, and must not be asked
      this.problems.push('read a generation after its 410');
      return { status: 410, body: fixtures.refusals.outputs_unavailable };
    }
    job.seen = Math.max(job.seen, job.server.rev);
    settleUnknown(job, job.server.rev);
    if (this.jobs[this.current] === job) job.screenRev = Math.max(job.screenRev ?? -1, job.server.rev);
    return { status: 200, body: viewAt(job, job.server) };
  }

  post(jobId: string, body: Record<string, unknown>): Promise<Reply> {
    const job = this.job(jobId);
    const unit = body.unit as UnitKey;
    const action = body.action as Action;
    const rev = body.review_rev as number;
    const at = job.history.get(rev);
    const finishing = !!at && !at.finalised && flips(apply(at, unit, action, body.edit, job.base).units);
    const others = [...job.marks.keys()].filter((u) => !(isDoc(unit) && u === unit));
    if (job.expired || this.signedOut) this.problems.push(`sent ${action} ${unit} after ${this.signedOut ? 'a 401' : 'a 410'}`);
    if (job.records.some((r) => r.final)) this.problems.push(`sent ${action} ${unit} while a decision that could finish is unsettled`);
    if (finishing && job.records.length > 0) this.problems.push(`(b): a finishing ${action} ${unit} sent over ${job.records.length} unsettled`);
    if (finishing && others.length > 0) this.problems.push(`(c): a finishing ${action} ${unit} sent while ${others.join(', ')} marked`);
    reached.posts += 1;
    if (finishing) reached.finishing += 1;
    if (finishing && isDoc(unit) && job.marks.has(unit)) reached.ownMarked += 1;
    const record: Record_ = { n: job.next, unit, action, rev, final: finishing, outcome: 'waiting', mount: job.mount };
    job.next += 1;
    job.records.push(record);
    return new Promise<Reply>((resolve) => { this.held.push({ job, record, body, resolve }); });
  }

  async open(i: number): Promise<void> {
    const job = this.jobs[i];
    this.current = i;
    job.mount += 1;
    job.screenRev = null;
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: new RegExp(job.label) }));
    await flush();
  }

  // --- the steps ---------------------------------------------------------------------------------------------

  async step(s: Step): Promise<void> {
    if (s.kind === 'decide') await this.decide(s.unit, s.action);
    else if (s.kind === 'answer') await this.answer(s.reply, s.pick);
    else if (s.kind === 'leave') {
      const another = screen.queryByRole('button', { name: M.buttons.another });
      if (another) { fireEvent.click(another); await flush(); await this.open(this.current); }
    } else if (s.kind === 'tab') this.showTab(s.doc);
    else if (s.kind === 'generation') {
      const another = screen.queryByRole('button', { name: M.buttons.another });
      if (another) fireEvent.click(another);
      await this.open(1 - this.current);
    } else if (s.kind === 'editor') {
      const doc = this.tab();
      const area = doc && this.controls(doc);
      const toggle = area && within(area).queryAllByRole('button')
        .find((b) => b.textContent === M.buttons.edit_document || b.textContent === M.buttons.close_editor) as HTMLButtonElement | undefined;
      if (toggle && !toggle.disabled) fireEvent.click(toggle);
    } else if (s.kind === 'reread') {
      // Another writer moves the revision on: PART A accepted in another tab, as review_app records it (Codex re-check
      // 3 on PR #34, finding 6: a revision with no decision is one the server never gives). There is no such write
      // where the server would refuse it, or where it would finish the review. The screen's own reads (on opening,
      // after a refused or unanswered decision, Try again) then see a newer view.
      const job = this.jobs[this.current];
      const next = apply(job.server, 'part_a', 'accept', undefined, job.base);
      if (!job.server.finalised && stepsDecided(job.server.units) && !next.finalised) {
        job.server = next;
        job.history.set(next.rev, next);
      }
    } else if (s.kind === 'try') {
      const b = screen.queryAllByRole('button', { name: M.buttons.try_again }).find((x) => !(x as HTMLButtonElement).disabled);
      if (b) fireEvent.click(b);
    } else if (s.kind === 'dismiss') this.dismiss();
    await flush();
  }

  tab(): DocKey | null {
    const t = screen.queryAllByRole('tab').find((x) => x.getAttribute('aria-selected') === 'true');
    return (DOCS.find((d) => TITLES[d] === t?.textContent) ?? null) as DocKey | null;
  }

  showTab(doc: DocKey): void {
    const t = screen.queryAllByRole('tab').find((x) => x.textContent === TITLES[doc]) as HTMLButtonElement | undefined;
    if (t && !t.disabled) fireEvent.click(t);
  }

  region(doc: DocKey): HTMLElement | null { return screen.queryByRole('region', { name: TITLES[doc] }); }
  controls(doc: DocKey): HTMLElement | null { return this.region(doc)?.querySelector(':scope > .controls') ?? null; }
  stepArea(unit: UnitKey): HTMLElement | null {
    return screen.queryByRole('region', { name: unit === UNIT_5A ? M.medicines.heading : M.advice.heading });
  }

  press(area: HTMLElement | null, label: string): boolean {
    const b = area && within(area).queryAllByRole('button', { name: label })[0] as HTMLButtonElement | undefined;
    if (!b || b.disabled) return false;
    fireEvent.click(b);
    return true;
  }

  attest(area: HTMLElement | null, label: string): void {
    const t = area && within(area).queryAllByRole('checkbox', { name: label })[0] as HTMLInputElement | undefined;
    if (t && !t.disabled && !t.checked) fireEvent.click(t);
  }

  async decide(unit: UnitKey, action: Action): Promise<void> {
    this.edits += 1;
    if (isDoc(unit)) {
      this.showTab(unit);
      const area = this.controls(unit);
      if (!area) return;
      if (action === 'reject') { this.press(area, M.buttons.reject); return; }
      if (action === 'edit') {
        this.press(area, M.buttons.edit_document);
        const box = within(this.region(unit) as HTMLElement).queryByRole('textbox', { name: TITLES[unit] }) as HTMLTextAreaElement | null;
        if (!box || box.disabled) return;
        fireEvent.change(box, { target: { value: `${box.value}\nSEQUENCE-EDIT-${this.edits}` } });
      }
      this.attest(area, M.screen.attest_document);
      this.press(area, M.buttons.confirm_document);
      return;
    }
    this.showTab('part_a');
    const area = this.stepArea(unit);
    if (!area) return;
    if (action === 'reject') { this.press(area, M.buttons.reject); return; }
    if (action === 'edit') {
      if (unit === UNIT_5A) {
        this.press(area, M.buttons.edit_medicines);
        const dose = within(area).queryAllByRole('textbox', { name: M.medicines.fields.dose })[0] as HTMLInputElement | undefined;
        if (!dose || dose.disabled) return;
        fireEvent.change(dose, { target: { value: `${this.edits}mg` } });
      } else {
        this.press(area, M.buttons.edit_advice);
        const box = within(area).queryByLabelText(M.advice.box_label) as HTMLTextAreaElement | null;
        if (!box || box.disabled) return;
        fireEvent.change(box, { target: { value: `Return if the cough gets worse (${this.edits}).` } });
      }
    }
    this.attest(area, unit === UNIT_5A ? M.screen.attest_medicines : M.screen.attest_advice);
    this.press(area, unit === UNIT_5A ? M.buttons.confirm_medicines : M.buttons.confirm_advice);
    const go = screen.queryByRole('button', { name: M.buttons.lost_go }) as HTMLButtonElement | null;
    if (go && !go.disabled) fireEvent.click(go);
  }

  async answer(kind: Answer, pick: 'oldest' | number): Promise<void> {
    if (this.held.length === 0) return;
    const at = pick === 'oldest' ? 0 : pick % this.held.length;
    if (at > 0) reached.outOfOrder += 1;
    const [h] = this.held.splice(at, 1);
    const { job, record } = h;
    let reply: Reply;
    if (kind === '201' && job.server.rev === record.rev && !job.server.finalised) {
      const next = apply(job.server, record.unit, record.action, h.body.edit, job.base);
      job.server = next;
      job.history.set(next.rev, next);
      reply = { status: 201, body: viewAt(job, next) };
      drop(job, record);
      job.recorded.set(record.unit, Math.max(job.recorded.get(record.unit) ?? 0, record.n));
      if ((job.marks.get(record.unit) ?? Infinity) < record.n) job.marks.delete(record.unit);
      job.seen = Math.max(job.seen, next.rev);
      settleUnknown(job, next.rev);
      if (this.jobs[this.current] === job && job.mount === record.mount) job.screenRev = Math.max(job.screenRev ?? -1, next.rev);
    } else if (kind === '201' || kind === '409') {
      reply = { status: 409, body: fixtures.refusals.stale };
      drop(job, record);
      mark(job, record);
    } else if (kind === '422') {
      const edit = { [UNIT_5A]: fixtures.refusals.edit_invalid_field, [UNIT_5B]: fixtures.refusals.edit_invalid_advice };
      reply = record.action === 'edit'
        ? { status: 422, body: (edit as Record<string, unknown>)[record.unit] ?? fixtures.refusals.edit_invalid_text }
        : { status: 409, body: { ok: false, error: 'unit_order' } };
      drop(job, record);
      mark(job, record);
    } else if (kind === '410') {
      reply = { status: 410, body: fixtures.refusals.outputs_unavailable };
      this.ended = true;
      job.expired = true;
      this.ending = { kind: '410', job };
    } else if (kind === '401') {
      reply = { status: 401, body: { ok: false, error: 'unauthenticated' } };
      this.ended = true;
      this.signedOut = true;
      this.ending = { kind: '401', job };
    } else {
      reply = 'network';
      record.outcome = 'unknown';
      if (job.seen > record.rev) { drop(job, record); mark(job, record); }
    }
    await act(async () => h.resolve(reply));
  }

  dismiss(): void {
    const doc = this.tab();
    if (!doc) return;
    const places: [UnitKey, HTMLElement | null][] = doc === 'part_a'
      ? [[UNIT_5A, this.stepArea(UNIT_5A)], [UNIT_5B, this.stepArea(UNIT_5B)], ['part_a', this.region('part_a')]]
      : [[doc, this.region(doc)]];
    for (const [unit, area] of places) {
      const b = area?.querySelector(unit === doc && isDoc(unit) ? ':scope > .redecide button' : '.redecide button') as HTMLButtonElement | null;
      if (b && !b.disabled) {
        fireEvent.click(b);
        this.jobs[this.current].marks.delete(unit);
        return;
      }
    }
    // Otherwise a set-aside correction's own Dismiss, where one is offered.
    const aside = screen.queryAllByRole('button', { name: M.buttons.discard_aside })
      .find((b) => b.closest('.unsent') && !(b as HTMLButtonElement).disabled);
    if (aside) fireEvent.click(aside);
  }

  // --- what must hold after every step --------------------------------------------------------------------------

  /** Check what the screen shows on each document's tab it lets the clinician open (switching documents is
   *  no change of any hold), then show the one that was shown. */
  check(where: string): void {
    if (this.ended) return;
    const was = this.tab();
    if (!was) return;
    // The panel the step left on screen first, as it is: switching tabs draws a panel again (Codex re-check 2 on
    // PR #34, finding 4).
    this.checkTab(where, was);
    for (const doc of DOCS) {
      if (doc === was) continue;
      this.showTab(doc);
      if (this.tab() === doc) this.checkTab(where, doc);
    }
    this.showTab(was);
  }

  /** A run that ended on a 410 or a 401: the screen says so, and nothing more is asked for that generation (a 410) or
   *  at all (a 401), whatever is pressed after (Codex re-check 2 on PR #34, finding 4). A 410 is the ending of the
   *  generation it answers, whichever is on screen: that one is opened again and held to it (re-check 3, finding 7). */
  async checkEnded(where: string): Promise<void> {
    const end = this.ending;
    if (!end) return;
    const asked = () => this.api.calls.filter((c) => end.kind === '401' || c.path.includes(end.job.id)).length;
    const before = asked();
    const away = this.jobs[this.current] !== end.job;
    if (end.kind === '401' || !away) await this.heldToEnding(where, end.kind);
    if (end.kind === '410') {
      const another = screen.queryByRole('button', { name: M.buttons.another });
      if (another) fireEvent.click(another);
      this.current = this.jobs.indexOf(end.job);
      // Its row no longer holds its label, so it is found by its place: the list is in the order of `jobs`.
      const row = within(screen.getByRole('navigation')).getAllByRole('button')[this.current];
      if (!(row.textContent ?? '').startsWith(M.screen.state_expired)) this.problems.push(`${where}: its row says "${row.textContent}" after a 410`);
      fireEvent.click(row);
      await flush();
      await this.heldToEnding(`${where}, opened again`, end.kind);
      if (away) reached.expiredAway += 1;
    }
    if (asked() !== before) this.problems.push(`${where}: ${asked() - before} request(s) after a ${end.kind}`);
  }

  async heldToEnding(where: string, kind: '410' | '401'): Promise<void> {
    const said = kind === '401' ? M.review.by_status['401'].unauthenticated.text : M.review.by_status['410'].outputs_unavailable.text;
    if (!(document.body.textContent ?? '').includes(said)) this.problems.push(`${where}: no "${said}" after a ${kind}`);
    if (screen.queryByRole('tablist')) this.problems.push(`${where}: the review is still shown after a ${kind}`);
    for (const doc of DOCS) await this.decide(doc, 'reject');
    await this.decide(UNIT_5A, 'accept');
    await flush();
  }

  checkTab(where: string, doc: DocKey): void {
    const job = this.jobs[this.current];
    const view = job.screenRev === null ? null : job.history.get(job.screenRev) ?? null;   // the state it shows
    if (!view) return;
    const final = job.records.some((r) => r.final);
    // (c) on every unit shown.
    const shown: [UnitKey, HTMLElement | null][] = doc === 'part_a'
      ? [[UNIT_5A, this.stepArea(UNIT_5A)], [UNIT_5B, this.stepArea(UNIT_5B)], ['part_a', this.region('part_a')]]
      : [[doc, this.region(doc)]];
    if (!view.finalised) {
      for (const [unit, area] of shown) {
        if (!area) continue;
        const has = !!area.querySelector(isDoc(unit) ? ':scope > .redecide' : '.redecide');
        if (has !== job.marks.has(unit)) this.problems.push(`${where}: ${unit} ${has ? 'shows' : 'lacks'} its mark`);
        if (has) reached.marks += 1;
      }
    }
    // H1, H2 and H5, each exactly when the model makes it true.
    const controls = this.controls(doc);
    const rendered = !view.finalised && stepsDecided(view.units);
    const last = DOCS.filter((d) => d !== doc).every((d) => view.units[d] !== null);
    const said = controls?.querySelector(':scope > [role="alert"]')?.textContent ?? '';
    const h1 = rendered && last && job.records.some((r) => r.outcome === 'waiting');
    if (said.includes(H1) !== h1) this.problems.push(`${where}: H1 ${h1 ? 'missing' : 'shown'} on ${doc}`);
    const marked = rendered && last ? UNITS.filter((u) => job.marks.has(u) && u !== doc) : [];
    const h5 = marked.length ? fmt(M.screen.redecide_elsewhere, { units: listOfUnits(marked) }) : null;
    const h5Shown = [...(controls?.querySelectorAll(':scope > [role="alert"] p') ?? [])]
      .map((p) => p.textContent ?? '').filter((t) => t.includes('your last decision there may not have been saved'));
    if (JSON.stringify(h5Shown) !== JSON.stringify(h5 ? [h5] : [])) this.problems.push(`${where}: H5 ${JSON.stringify(h5Shown)} on ${doc}, not ${h5}`);
    const h2 = !view.finalised && !final && job.records.some((r) => r.outcome === 'unknown' && !r.final);
    const h2Shown = screen.queryAllByText(H2).length > 0;
    if (h2Shown !== h2) this.problems.push(`${where}: H2 ${h2 ? 'missing' : 'shown'}`);
    reached.h1 += Number(h1);
    reached.h2 += Number(h2);
    reached.h5 += Number(!!h5);
  }
}

// --- the sequences --------------------------------------------------------------------------------------------

/** The twelve core steps: every sequence of length 1 or 2 over them is run (12 + 144 = 156 sequences). */
export const CORE: Step[] = [
  { kind: 'decide', unit: 'part_b', action: 'reject' },
  { kind: 'decide', unit: 'part_b', action: 'edit' },
  { kind: 'decide', unit: 'part_c', action: 'accept' },
  { kind: 'decide', unit: 'part_c', action: 'reject' },
  { kind: 'decide', unit: UNIT_5A, action: 'edit' },
  { kind: 'answer', reply: '201', pick: 'oldest' },
  { kind: 'answer', reply: '409', pick: 'oldest' },
  { kind: 'answer', reply: '422', pick: 'oldest' },
  { kind: 'answer', reply: 'none', pick: 'oldest' },
  { kind: 'leave' },
  { kind: 'try' },
  { kind: 'dismiss' },
];

/** The core sequences run from two starts: a clean one, and one where C, the last document, was confirmed and
 *  refused, so it carries its mark. A finishing decision on its own marked document takes three steps (decide,
 *  refused, decide again), and a core sequence has two at most (decision 49). */
const ADVICE_REJECTED_AND_RECONFIRMED: Step[] = [
  { kind: 'decide', unit: UNIT_5B, action: 'reject' }, { kind: 'answer', reply: '201', pick: 'oldest' },
  { kind: 'decide', unit: UNIT_5B, action: 'accept' }, { kind: 'answer', reply: '201', pick: 'oldest' },
];
export const STARTS: { name: string; steps: Step[] }[] = [
  { name: 'clean', steps: [] },
  { name: 'C refused', steps: [{ kind: 'decide', unit: 'part_c', action: 'accept' }, { kind: 'answer', reply: '409', pick: 'oldest' }] },
  // Codex re-check 2 on PR #34, finding 4: the real finishing path through a step rejection. The server keeps A and B
  // through the advice rejected and confirmed again unchanged, so C's rejection then finishes the review.
  { name: 'the advice rejected and reconfirmed', steps: ADVICE_REJECTED_AND_RECONFIRMED },
];

/** What must be so right after a step of a named path: the document shown, the decisions sent so far, and whether its
 *  controls say H1 or H5 (Codex re-check 3 on PR #34, finding 5: a path's claim is checked at its own step, and not
 *  counted at the end, where a later step can supply it). */
export interface Here { tab: DocKey; posts: number; h1: boolean; h5: boolean }
type Placed = Step & { here?: Here };

/** What is wrong with the screen a step left, held to what its path says of it. */
export function notHere(r: Run, want: Here): string[] {
  const doc = r.tab();
  const said = (doc && r.controls(doc)?.querySelector(':scope > [role="alert"]')?.textContent) ?? '';
  const now: Here = { tab: doc as DocKey, posts: r.api.posts().length, h1: said.includes(H1), h5: said.includes('your last decision there may not have been saved') };
  return (Object.keys(want) as (keyof Here)[]).filter((k) => now[k] !== want[k]).map((k) => `${k} is ${String(now[k])}, not ${String(want[k])}`);
}

/** That path to its end, held first by a record with no answer (H1), then by another unit's mark (H5). */
export const FINISHING_PATHS: { name: string; steps: Placed[] }[] = [
  { name: 'a record outstanding', steps: [...ADVICE_REJECTED_AND_RECONFIRMED,
    { kind: 'decide', unit: 'part_b', action: 'reject' },          // no answer yet
    { kind: 'leave' },
    { kind: 'decide', unit: 'part_c', action: 'reject', here: { tab: 'part_c', posts: 3, h1: true, h5: false } },   // held (b), H1
    { kind: 'answer', reply: '201', pick: 'oldest' },
    { kind: 'leave' },
    { kind: 'decide', unit: 'part_c', action: 'reject', here: { tab: 'part_c', posts: 4, h1: true, h5: false } },   // finishing: sent
    { kind: 'answer', reply: '201', pick: 'oldest' }] },
  { name: 'another unit marked', steps: [...ADVICE_REJECTED_AND_RECONFIRMED,
    { kind: 'decide', unit: UNIT_5A, action: 'accept' }, { kind: 'answer', reply: '409', pick: 'oldest' },   // the list marked
    { kind: 'decide', unit: 'part_c', action: 'reject', here: { tab: 'part_c', posts: 3, h1: false, h5: true } },   // held (c), H5
    { kind: 'tab', doc: 'part_a' }, { kind: 'dismiss' },
    { kind: 'decide', unit: 'part_c', action: 'reject', here: { tab: 'part_c', posts: 4, h1: true, h5: false } },   // finishing: sent
    { kind: 'answer', reply: '201', pick: 'oldest' }] },
];

/** Random part one: one step drawn uniformly from every kind of step, by the seed (decision 48, R-D). */
export function drawnUniformly(rand: () => number): Step {
  const pick = <T,>(xs: readonly T[]): T => xs[Math.floor(rand() * xs.length)];
  const kinds = ['decide', 'answer', 'leave', 'tab', 'generation', 'editor', 'reread', 'try', 'dismiss'] as const;
  const kind = pick(kinds);
  if (kind === 'decide') return { kind, unit: pick(UNITS), action: pick(['accept', 'edit', 'reject'] as const) };
  if (kind === 'answer') return { kind, reply: pick(['201', '409', '422', '410', '401', 'none'] as const), pick: Math.floor(rand() * 1000) };
  if (kind === 'tab') return { kind, doc: pick(DOCS) };
  return { kind } as Step;
}

/** Random part two: one step drawn from every kind of step, by the seed, weighted towards the class's states
 *  (decision 48, R-D; a uniform draw reached re-check 7's path, a marked unit decided again and its 201 heard
 *  after leaving, in none of 1,500 runs of 12 steps): decisions and answers are drawn more often; with a unit of
 *  the shown generation marked, a decision is on a marked unit half the time; a 201 is the likeliest answer, and
 *  the two that end a run (410, 401) the least likely. Every kind of step, unit, action and answer stays drawn. */
export function drawnWeighted(rand: () => number, r: Run): Step {
  const weighted = <T,>(xs: readonly (readonly [T, number])[]): T => {
    let x = rand() * xs.reduce((s, [, w]) => s + w, 0);
    for (const [v, w] of xs) { x -= w; if (x < 0) return v; }
    return xs[xs.length - 1][0];
  };
  const pick = <T,>(xs: readonly T[]): T => xs[Math.floor(rand() * xs.length)];
  const kind = weighted([['decide', 3], ['answer', 3], ['leave', 1.5], ['tab', 1], ['generation', 1], ['editor', 1],
    ['reread', 1], ['try', 1], ['dismiss', 1]] as const);
  if (kind === 'decide') {
    const marked = [...r.jobs[r.current].marks.keys()];
    const unit = marked.length && rand() < 0.5 ? pick(marked) : pick(UNITS);
    return { kind, unit, action: pick(['accept', 'edit', 'reject'] as const) };
  }
  if (kind === 'answer') {
    const reply = weighted([['201', 3], ['409', 1], ['422', 1], ['none', 1.5], ['410', 0.25], ['401', 0.25]] as const);
    return { kind, reply, pick: Math.floor(rand() * 1000) };
  }
  if (kind === 'tab') return { kind, doc: pick(DOCS) };
  return { kind } as Step;
}

export interface Outcome { label: string; failedAt: number | null; problems: string[]; steps: Step[]; finalised: boolean }

/** One run: `next` gives step i, from the run's own state, or null at the end. A run stops at its first
 *  problem; a step that throws is a problem of that step. */
export async function run(next: (r: Run, i: number) => Placed | null, label: string): Promise<Outcome> {
  // Each run is a fresh page: what the per-test setup does (setup.ts), done here for each of the many runs.
  cleanup();
  FakeBroadcastChannel.reset();
  const r = new Run();
  const steps: Step[] = [];
  try {
    await r.start();
    r.check(`${label} at the start`);
    for (let i = 0; r.problems.length === 0; i += 1) {
      const s = next(r, i);
      if (!s) break;
      steps.push(s);
      await r.step(s);
      if (s.here) r.problems.push(...notHere(r, s.here).map((p) => `${label} after step ${i + 1} (${name(s)}): ${p}`));
      if (r.ended) {
        await r.checkEnded(`${label} after step ${i + 1} (${name(s)})`);
        break;
      }
      r.check(`${label} after step ${i + 1} (${name(s)})`);
    }
  } catch (e) {
    r.problems.push(`${label}: step ${steps.length} threw: ${String(e instanceof Error ? e.message : e).split('\n')[0]}`);
  }
  return { label, failedAt: r.problems.length ? steps.length : null, problems: r.problems, steps,
    finalised: !!r.jobs[0]?.server.finalised };
}
export const fixed = (steps: Placed[]) => (_r: Run, i: number) => steps[i] ?? null;

/** A part's verdict, empty when no run failed; and its log line: its runs, how many failed, how long it took,
 *  what it reached and, where one failed, the first (its run, its step, what failed and its steps). */
export function report(part: string, outcomes: Outcome[], started: number): string {
  const failed = outcomes.filter((o) => o.failedAt !== null);
  const first = failed[0];
  const verdict = first
    ? `${failed.length} of ${outcomes.length} runs failed; the first, ${first.label}, at step ${first.failedAt}: `
      + `${first.problems.join('; ')} — steps: ${first.steps.map(name).join(' / ')}`
    : '';
  const seconds = ((performance.now() - started) / 1000).toFixed(1);
  console.log(`${part}: ${outcomes.length} runs, ${failed.length} failed, ${seconds} s; reached ${JSON.stringify(reached)}`
    + (verdict ? `; ${verdict}` : ''));
  return verdict;
}
export const resetReached = () => { for (const k of Object.keys(reached) as (keyof typeof reached)[]) reached[k] = 0; };

export const SEED = 47;
export const UNIFORM_RUNS = 300;
export const WEIGHTED_RUNS = 700;
export const RANDOM_LENGTH = 12;

/** Codex re-check 2 on PR #34, finding 4. The model of the server must be review_app's: held here to what the real
 *  review function answered, from two_documents_decided, in the fixtures tests/build_review_views.py writes. */
export function decisions(units: Record<UnitKey, { action: string; seq: number } | null>): Record<string, string | null> {
  return Object.fromEntries(UNITS.map((u) => [u, units[u] ? `${units[u]?.action}:${units[u]?.seq}` : null]));
}
export function realView(name: ViewName): { rev: number; units: Record<string, string | null>; finals: (string | null)[]; open: boolean; finalised: boolean } {
  const v = viewOf(name);
  return { rev: v.review_rev, units: decisions(Object.fromEntries(UNITS.map((u) => [u, v.units[u].state])) as Record<UnitKey, { action: string; seq: number } | null>),
    finals: DOCS.map((d) => v.units[d].final_text), open: v.documents_open, finalised: v.finalised };
}
