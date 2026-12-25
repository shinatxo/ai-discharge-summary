import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { FakeApi, TITLES, deferred, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { Reply, ViewName } from '../test/harness';
import * as draftsModule from './drafts';
import { normalField, payloadOf, rowsFromView } from './drafts';
import { holdsControl } from './hidden';
import raw from './messages.json';
import { M, dispatchMessage } from './text';
import { TEXT_FIELDS, UNIT_5A, UNIT_5B, emptyDrafts } from './types';
import type { DocKey, ReviewView } from './types';
import { readView } from './validate';

/**
 * Codex re-check 2 on PR #22 (at e152bb1): nine findings, each dealt with as its class (the
 * CSO's rulings 1 to 9 of 6 Dec 2026). The test ids (U1.1 ...) are the rows of the tables in
 * the PR body. Each finding was first reproduced here as a failing test.
 */

function later(of: ReviewView, name: ViewName): ReviewView {
  const next = viewOf(name);
  next.job_id = of.job_id;
  return next;
}
function bumped(view: ReviewView, change: (v: ReviewView) => void = () => undefined, by = 1): ReviewView {
  const next = structuredClone(view);
  next.review_rev += by;
  change(next);
  return next;
}

const panel = (doc: DocKey) => screen.getByRole('region', { name: TITLES[doc] });
const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const editor = (doc: DocKey) => within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
const adviceBox = () => within(advice()).getByLabelText('Advice for this patient') as HTMLTextAreaElement;
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const body = (api: FakeApi, i = 0) => api.posts()[i].body as Record<string, any>;
const alerts = () => screen.queryAllByRole('alert').map((a) => a.textContent ?? '');
/** Every alert in `area`, by its sentence, in the order shown. Decision 48 (R-B, 19 Dec 2026): a decision refused,
 *  or answered with nothing and then passed by a newer view, marks its unit, so the unit's decide-again sentence
 *  (H3, H4, H6) stands with what the screen says of the answer. Each test names every alert (re-check 10). */
const alertsIn = (area: HTMLElement) => within(area).queryAllByRole('alert').map((a) => (a.querySelector('p') ?? a).textContent ?? '');
const H3 = M.medicines.redecide;
const H4 = M.screen.redecide_document;
const H6 = M.advice.redecide;
const entry = (i: number) => medicines().querySelectorAll('.entry')[i] as HTMLElement;
const entryTick = (i: number) => within(entry(i)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement;
const field = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;
const openMedicines = () => fireEvent.click(button(medicines(), 'Edit medicines'));

const TYPED = 'This is what you typed. Check the screen above to see whether it was saved.';
const LOST_UNKNOWN = 'The connection failed. The screen shows what is recorded. Check it before you make the change again.';
const FAILED_UNKNOWN = 'The server did not answer clearly. The screen shows what is recorded. Check it before you make the change again.';
const VERSION = 'These drafts cannot be shown, because this screen and the server are at different versions. Reload the page and start a new generation, or write the documents by hand.';
const UNCERTAIN = 'The server did not answer clearly, so the generation may have started. It will not appear in this list. Press Generate drafts again to start a new one.';
const COULD_NOT_START = 'The generation could not be started. Press Generate drafts again.';
// The three server strings the block check uses (pinned to the server by pytest).
const HEAD_5A = 'MEDICATIONS:';
const HEAD_5B = 'SAFETY NET:';
const LABEL_LINE = 'Standard seek-help line in the patient version (fixed wording, not from the notes):';
const BOM = '﻿';

async function typeInDocument(doc: DocKey, change: (text: string) => string): Promise<string> {
  await openTab(TITLES[doc]);
  fireEvent.click(button(own(doc), 'Edit document'));
  const typed = change(editor(doc).value);
  fireEvent.change(editor(doc), { target: { value: typed } });
  return typed;
}
const nothingSaysRecorded = () => {
  expect(document.body.textContent).not.toMatch(/was recorded/);
  expect(document.body.textContent).not.toContain('The screen shows it.');
};
const aside = (within_: HTMLElement) => ({
  caption: within_.querySelector(':scope > .unsent p')?.textContent ?? null,
  text: within_.querySelector(':scope > .unsent pre')?.textContent ?? null,
});
const readable = (view: ReviewView) => readView(structuredClone(view) as unknown, view.job_id) !== null;

/** The view gives PART A's two step units twice: in `blocks`, and among the blocks the document must keep
 *  (W10 PR B2). A test that moves one moves the other, so that the view is refused for the reason the test
 *  is about and not because the two disagree. `grew`: lines added (or, below 0, taken out) at line `at`. */
function inStep(view: ReviewView, at = Infinity, grew = 0): void {
  const a = view.units.part_a;
  const unit = { medications: UNIT_5A, safety_net: UNIT_5B } as const;
  a.required_blocks = a.required_blocks.map((b) => (b.block === 'medications' || b.block === 'safety_net'
    ? { block: b.block, ...(a.blocks as NonNullable<typeof a.blocks>)[unit[b.block]] }
    : b.start_line >= at ? { ...b, start_line: b.start_line + grew, end_line: b.end_line + grew } : b));
}

/** Put another 5b block into PART A, as the review function would have rendered it. */
function reblock(view: ReviewView, block: string[], unit: Partial<ReviewView['units'][typeof UNIT_5B]>): ReviewView {
  const a = view.units.part_a;
  const blocks = a.blocks as NonNullable<typeof a.blocks>;
  const lines = a.text.split('\n');
  const range = blocks[UNIT_5B];
  const grew = block.length - (range.end_line - range.start_line);
  lines.splice(range.start_line, range.end_line - range.start_line, ...block);
  a.text = lines.join('\n');
  if (blocks[UNIT_5A].start_line > range.start_line) {
    blocks[UNIT_5A].start_line += grew;
    blocks[UNIT_5A].end_line += grew;
  }
  range.end_line = range.start_line + block.length;
  inStep(view, range.start_line, grew);
  Object.assign(view.units[UNIT_5B], unit);
  return view;
}
const editedAdvice = (view: ReviewView, text: string): ReviewView => {
  const pinned = view.units[UNIT_5B].pinned_line as string;
  const block = text === '' ? [HEAD_5B, pinned] : [HEAD_5B, ...text.split('\n'), '', LABEL_LINE, pinned];
  return reblock(view, block, { advice_text: text, edited: true });
};

async function openUnreadable(view: ReviewView): Promise<FakeApi> {
  const api = startApp();
  api.jobs.push(view.job_id);
  api.onGetReview = () => ({ status: 200, body: view });
  await generate('LABEL-A');
  await waitFor(() => expect(alerts().join(' ')).toContain(VERSION));
  return api;
}

// =============================================================================================
// Ruling 1 (finding 1): a step control shows its own step
// =============================================================================================

describe('U1 (finding 1): each step block is the block review_render renders for that unit', () => {
  type Change = (v: ReviewView, lines: string[], b: Record<string, { start_line: number; end_line: number }>) => void;
  const changed = (name: ViewName, change: Change): ReviewView => {
    const view = viewOf(name);
    const lines = view.units.part_a.text.split('\n');
    const before = lines.length;
    const at = (view.units.part_a.blocks as NonNullable<typeof view.units.part_a.blocks>)[UNIT_5B].start_line;
    change(view, lines, view.units.part_a.blocks as unknown as Record<string, { start_line: number; end_line: number }>);
    view.units.part_a.text = lines.join('\n');
    inStep(view, at, lines.length - before);
    return view;
  };
  const swap: Change = (_v, _l, b) => { [b[UNIT_5A], b[UNIT_5B]] = [b[UNIT_5B], b[UNIT_5A]]; };

  it('U1.1 Codex\'s case: the two ranges swapped: no review screen, no unit, nothing sent', async () => {
    const api = await openUnreadable(changed('steps_decided', swap));
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.queryByRole('region', { name: M.advice.heading })).toBeNull();
    expect(screen.queryByRole('region', { name: M.medicines.heading })).toBeNull();
    expect(api.posts()).toHaveLength(0);
  });

  const BAD: [string, ViewName, Change][] = [
    ['U1.1 the two ranges swapped', 'fresh', swap],
    ['U1.2 5a starts one line late', 'fresh', (_v, _l, b) => { b[UNIT_5A].start_line += 1; }],
    ['U1.2 5a starts one line early', 'fresh', (_v, _l, b) => { b[UNIT_5A].start_line -= 1; }],
    ['U1.2 5a is on other text', 'fresh', (_v, _l, b) => { b[UNIT_5A] = { start_line: 0, end_line: 3 }; }],
    ['U1.2 5a starts on the safety-net heading', 'fresh', (_v, _l, b) => {
      const at = b[UNIT_5B].start_line;
      b[UNIT_5B] = { ...b[UNIT_5A] };
      b[UNIT_5A] = { start_line: at, end_line: at + 2 };
    }],
    ['U1.3 5b starts one line late', 'fresh', (_v, _l, b) => { b[UNIT_5B].start_line += 1; }],
    ['U1.3 5b starts one line early', 'fresh', (_v, _l, b) => { b[UNIT_5B].start_line -= 1; }],
    ['U1.4 5a is the heading alone', 'fresh', (_v, _l, b) => { b[UNIT_5A].end_line = b[UNIT_5A].start_line + 1; }],
    ['U1.5 5b ends one line early', 'fresh', (_v, _l, b) => { b[UNIT_5B].end_line -= 1; }],
    ['U1.5 5b runs one line on', 'fresh', (_v, _l, b) => { b[UNIT_5B].end_line += 1; }],
    ['U1.6 the draft\'s advice: the pinned label line is another line', 'fresh', (_v, l, b) => { l[b[UNIT_5B].end_line - 2] = 'Another line:'; }],
    ['U1.6 the draft\'s advice: the blank line is missing', 'fresh', (_v, l, b) => {
      l.splice(b[UNIT_5B].end_line - 3, 1);
      b[UNIT_5B].end_line -= 1;
    }],
    ['U1.6 the draft\'s advice: the last line is not the pinned line', 'fresh', (v) => { v.units[UNIT_5B].pinned_line = 'Call the ward.'; }],
    ['U1.6 the draft\'s advice: no line before the blank line, the label and the pinned line', 'fresh', (_v, l, b) => {
      l.splice(b[UNIT_5B].start_line + 1, 1);
      b[UNIT_5B].end_line -= 1;
    }],
    ['U1.6 the draft with no advice: the line under the heading is not the pinned line', 'part_c_blocked', (v) => { v.units[UNIT_5B].pinned_line = 'Call the ward.'; }],
    ['U1.7 edited advice: advice_text is not the block\'s lines', 'after_step_edit', (v) => { v.units[UNIT_5B].advice_text = 'Other advice.'; }],
    ['U1.7 edited advice: one line of the block is changed', 'after_step_edit', (_v, l, b) => { l[b[UNIT_5B].start_line + 1] += '!'; }],
    ['U1.7 edited advice: a line added to the block', 'after_step_edit', (_v, l, b) => {
      l.splice(b[UNIT_5B].start_line + 2, 0, 'And one more line.');
      b[UNIT_5B].end_line += 1;
    }],
    ['U1.7 edited advice: the label line is missing', 'after_step_edit', (_v, l, b) => {
      l.splice(b[UNIT_5B].end_line - 2, 1);
      b[UNIT_5B].end_line -= 1;
    }],
    ['U1.8 edited advice that is empty, with a longer block', 'after_step_edit', (v) => { v.units[UNIT_5B].advice_text = ''; }],
    ['U1.8 "edited" is a string', 'fresh', (v) => { (v.units[UNIT_5B] as any).edited = 'false'; }],
    ['U1.8 "edited" is missing', 'fresh', (v) => { delete (v.units[UNIT_5B] as any).edited; }],
  ];

  it.each(BAD)('%s: the view cannot be read', (_name, view, change) => {
    expect(readable(viewOf(view))).toBe(true);              // the control: the view as the server built it
    expect(readable(changed(view, change))).toBe(false);
  });

  it('U1.9 every view the real function built is read, and each unit is drawn once under its own heading', async () => {
    for (const name of Object.keys(fixtures.views) as ViewName[]) expect([name, readable(viewOf(name))]).toEqual([name, true]);
    for (const name of ['fresh', 'after_step_edit', 'part_c_blocked', 'medicines_edited'] as const) {
      await openReview(viewOf(name));
      expect(screen.getAllByRole('region', { name: M.medicines.heading })).toHaveLength(1);
      expect(screen.getAllByRole('region', { name: M.advice.heading })).toHaveLength(1);
      expect(medicines().querySelector('pre')?.textContent?.split('\n')[0]).toBe(HEAD_5A);
      expect(advice().querySelector('pre')?.textContent?.split('\n')[0]).toBe(HEAD_5B);
      cleanup();
    }
  });

  it.each([
    ['the medications heading', HEAD_5A],
    ['the safety-net heading', `Rest.\n${HEAD_5B}\nDrink.`],
    ['the pinned label line', `Rest.\n${LABEL_LINE}`],
    ['the pinned line itself', `${viewOf('fresh').units[UNIT_5B].pinned_line}\nRest.`],
    ['blank lines between', 'Rest.\n\n\nDrink.'],
    ['a line of the medicines box', '- Amoxicillin 500mg TDS — NEW'],
  ])('U1.10 edited advice that holds %s as its own lines is read', (_name, text) => {
    expect(readable(editedAdvice(viewOf('steps_decided'), text))).toBe(true);
  });

  it('U1.11 edited advice that is empty is read: the block is the heading and the pinned line', () => {
    expect(readable(editedAdvice(viewOf('steps_decided'), ''))).toBe(true);
  });

  it('U1.12 the three server strings the check uses are in the messages file', () => {
    const rules = raw.rules as Record<string, unknown>;
    expect(rules.step_block_headings).toEqual({ [UNIT_5A]: HEAD_5A, [UNIT_5B]: HEAD_5B });
    expect(rules.pinned_label_line).toBe(LABEL_LINE);
  });
});

// =============================================================================================
// Ruling 2 (findings 2 and 4): no "recorded" after a lost or failed answer
// =============================================================================================

describe('U2 (findings 2 and 4): after a lost or failed answer nothing says the decision was recorded', () => {
  it('U2.1 Codex\'s case: an advice edit with no answer, and the view shows the same advice text: cannot tell, and the typed text stays', async () => {
    const view = viewOf('before_step_edit');
    const api = await openReview(view);
    const typed = 'Come back if you feel worse.';
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: typed } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => 'network';
    const after = later(view, 'after_step_edit');
    expect(after.units[UNIT_5B].advice_text).toBe(typed);
    api.views[view.job_id] = after;
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(alertsIn(advice())).toEqual([H6, LOST_UNKNOWN]);
    expect(aside(advice())).toEqual({ caption: TYPED, text: typed });
    nothingSaysRecorded();
  });

  it('U2.2 Codex\'s second case: a medicines accept with no answer, and the view shows a newer decision on the same hash: cannot tell', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => 'network';
    api.views[view.job_id] = bumped(view, (v) => { v.units[UNIT_5A].state = { action: 'edited', seq: 2 }; });
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(body(api).action).toBe('accept');
    expect(alertsIn(medicines())).toEqual([H3, LOST_UNKNOWN]);
    nothingSaysRecorded();
  });

  it('U2.3 a rejection of PART C with no answer, and the view shows it rejected: cannot tell', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_c);
    api.onPostReview = () => 'network';
    api.views[view.job_id] = later(view, 'finalised_mixed');
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(alerts()).toContain(LOST_UNKNOWN);
    nothingSaysRecorded();
  });

  it('U2.3 an accept of PART A with no answer, and the view shows it accepted: cannot tell', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    api.views[view.job_id] = later(view, 'one_document_decided');
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(alertsIn(panel('part_a'))).toEqual([LOST_UNKNOWN, H4]);
    nothingSaysRecorded();
  });

  it('U2.3 a medicines list with no answer, and the view shows that list: cannot tell', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => 'network';
    const recorded = later(view, 'steps_decided');                 // the list with all three confirmed
    recorded.review_rev = 1;
    recorded.units[UNIT_5B].state = null;
    recorded.documents_open = false;
    api.views[view.job_id] = recorded;
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    // Codex round 1 on PR #34, finding 1: the newer view leaves the list's outcome unclear, so the list is
    // also to be confirmed again or the correction dismissed (H3). "Recorded" is still never said.
    expect(alertsIn(medicines())).toEqual([H3, LOST_UNKNOWN]);
    nothingSaysRecorded();
  });

  const REPLIES: [string, Reply, string][] = [
    ['no answer', 'network', LOST_UNKNOWN],
    ['a 500', { status: 500, body: { ok: false, error: 'review_write_failed' } }, FAILED_UNKNOWN],
    ['a 502 nobody can read', { status: 502, raw: '<html>Bad Gateway</html>' }, FAILED_UNKNOWN],
  ];

  async function editOfB(api: FakeApi, view: ReviewView, reply: Reply, after: ReviewView | null): Promise<string> {
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    const typed = later(view, 'two_documents_decided').units.part_b.final_text as string;
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => reply;
    if (after) api.views[view.job_id] = after;
    const reads = api.gets('/review').length;
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(reads + 1));
    await settle();
    return typed;
  }

  it.each(REPLIES)('U2.3 an edit of PART B, %s, and the view shows exactly the text that was sent: cannot tell, and the typed text stays', async (_name, reply, said) => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = await editOfB(api, view, reply, later(view, 'two_documents_decided'));
    expect(panel('part_b').textContent).toContain('improving on treatment');          // the view does hold it
    expect(alertsIn(panel('part_b'))).toEqual([said, H4]);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    nothingSaysRecorded();
    expect(document.body.textContent).not.toContain('It was not saved');
  });

  async function twoGenerations(one: ReviewView): Promise<FakeApi> {
    const api = startApp();
    api.queue(one);
    api.queue(viewOf('fresh'));
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    return api;
  }
  async function awayAndBack(): Promise<void> {
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
  }

  it('U2.4 a later view, after a return, holds the decision: still cannot tell, and the typed text is still there', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = await editOfB(api, one, 'network', null);
    expect(alertsIn(panel('part_b'))).toEqual([LOST_UNKNOWN]);                  // not settled yet: H2 says it above
    api.views[one.job_id] = later(one, 'two_documents_decided');          // the write lands after the first read
    await awayAndBack();
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain('improving on treatment');
    expect(alertsIn(panel('part_b'))).toEqual([LOST_UNKNOWN, H4]);           // the newer view settles it: H4
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    nothingSaysRecorded();
  });

  it('U2.5 Codex\'s finding 4: a PART B edit is lost and shown, then an advice edit is lost and resets PART B: the reset notice, and nothing says "recorded"', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const two = later(view, 'two_documents_decided');
    await editOfB(api, view, 'network', two);
    await openTab(TITLES.part_a);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    const reset = later(view, 'after_step_edit');
    reset.review_rev = two.review_rev + 1;
    api.views[view.job_id] = reset;
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(3));
    await settle();
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain(M.screen.reset_notice);
    expect(alertsIn(panel('part_b'))).toEqual([LOST_UNKNOWN, H4]);
    nothingSaysRecorded();
  });

  it('U2.6 the sentence and the typed text stay through a 201 on ANOTHER unit; U2.7 they go when the unit is decided again here', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = await editOfB(api, view, 'network', null);
    const said = () => alertsIn(panel('part_b'));
    expect(said()).toEqual([LOST_UNKNOWN]);
    // U2.6: PART C is rejected, and the server records it.
    const rejected = bumped(view, (v) => { v.units.part_c.state = { action: 'rejected', seq: 1 }; });
    api.onPostReview = () => ({ status: 201, body: rejected });
    await openTab(TITLES.part_c);
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(panel('part_c').textContent).toContain(M.screen.rejected));
    await openTab(TITLES.part_b);
    // C's 201 is a view beyond the revision B's edit was sent at: B's outcome is settled, and B marked (R-B).
    expect(said()).toEqual([LOST_UNKNOWN, H4]);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    // U2.7: PART B is decided again from this screen.
    const decided = bumped(rejected, (v) => { v.units.part_b.state = { action: 'rejected', seq: 1 }; });
    api.onPostReview = () => ({ status: 201, body: decided });
    fireEvent.click(button(own('part_b'), M.buttons.reject));
    await waitFor(() => expect(panel('part_b').textContent).toContain(M.screen.rejected));
    expect(said()).toEqual([]);                                             // and the later 201 clears B's mark
    expect(panel('part_b').querySelector('.unsent')).toBeNull();
  });

  it('U2.10 the two "recorded" sentences are gone from the messages file', () => {
    expect(Object.keys(M.review.lost)).toEqual(['unknown']);
    expect(Object.keys(M.review.failed)).toEqual(['unknown']);
    expect(JSON.stringify(M)).not.toMatch(/was recorded/);
    expect(JSON.stringify(M)).not.toContain('The screen shows it.');
  });

  it('U2.11 nothing is left that decides "recorded"', () => {
    expect(Object.keys(draftsModule)).not.toContain('outcomeOf');
    expect(Object.keys(draftsModule)).not.toContain('sameList');
    expect(Object.keys({ ...emptyDrafts(), recovery: { part_b: { kind: 'lost', said: '' } } }.recovery.part_b)).toEqual(['kind', 'said']);
  });

  it('U2.12 a stale refusal, and the view already holds the same text: the stale sentence, and the caption makes no claim', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = await editOfB(api, view, { status: 409, body: fixtures.refusals.stale }, later(view, 'two_documents_decided'));
    expect(within(panel('part_b')).getByRole('alert').textContent).toBe(M.review.by_status['409'].stale.text);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    expect(document.body.textContent).not.toContain('It was not saved');
    nothingSaysRecorded();
  });

  it('U2.12 the same, with space typed at the end: the texts are compared as the server stores them', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    const typed = `${(after.units.part_b.final_text as string).trimEnd()}   \n\n`;
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.views[view.job_id] = after;
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed }));
  });

  it('U2.12 a stale refusal of an advice edit, and the view already holds the same advice: the caption makes no claim', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: '  Come back if you feel worse.  ' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.views[view.job_id] = bumped(editedAdvice(structuredClone(view), 'Come back if you feel worse.'));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(aside(advice())).toEqual({ caption: TYPED, text: '  Come back if you feel worse.  ' }));
    expect(within(advice()).getByRole('alert').textContent).toBe(M.review.by_status['409'].stale.text);
  });

  it('U2.12 a stale refusal of an advice edit, and the view holds other advice: captioned as typed (since re-check 5, decision C; it was "It was not saved.")', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.views[view.job_id] = bumped(editedAdvice(structuredClone(view), 'Rest at home.'));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(aside(advice())).toEqual({ caption: TYPED, text: 'Come back if you feel worse.' }));
  });

  it('U2.12 a stale refusal, and the view holds other text: the stale sentence, and the text captioned as typed (since re-check 5, decision C)', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const other = later(view, 'two_documents_decided');
    other.units.part_b.final_text = `${other.units.part_b.final_text}Another line.\n`;
    const typed = await editOfB(api, view, { status: 409, body: fixtures.refusals.stale }, other);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('U2.12 text set aside from a closed editor, and a later view holds the same text: the caption makes no claim', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: after.units.part_b.final_text as string } });
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b')).caption).toBe(TYPED);
    api.onPostReview = () => ({ status: 201, body: after });           // PART B recorded with that text, as another tab's would be
    await openTab(TITLES.part_c);
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await openTab(TITLES.part_b);
    await waitFor(() => expect(aside(panel('part_b')).caption).toBe(TYPED));
    expect(document.body.textContent).not.toContain('It was not saved');
  });
});

// =============================================================================================
// Ruling 3 (finding 3): a decision in flight is kept with the generation
// =============================================================================================

describe('U3 (finding 3): text typed for a decision whose answer this screen never heard is never called "not saved"', () => {
  async function twoGenerations(one: ReviewView, strict = false): Promise<FakeApi> {
    const api = startApp({ strict });
    api.queue(one);
    api.queue(viewOf(one.job_id === viewOf('fresh').job_id ? 'part_c_blocked' : 'fresh'));     // another generation, another id
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    return api;
  }
  async function leave(): Promise<void> {
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
  }
  async function comeBack(): Promise<void> {
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
  }
  async function leaveForTwo(): Promise<void> {
    fireEvent.click(screen.getByRole('button', { name: /LABEL-TWO-BB/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
  }
  const postsOf = (api: FakeApi, view: ReviewView) => api.posts().filter((c) => c.path.includes(view.job_id));
  /** Type in a document's editor and press Confirm; the reply is the test's to give. */
  async function sendEdit(api: FakeApi, one: ReviewView, doc: DocKey, reply: Promise<Reply>): Promise<string> {
    const typed = await typeInDocument(doc, (t) => `${t}\nTYPED-AND-SENT-${doc}`);
    fireEvent.click(tick(own(doc), M.screen.attest_document));
    api.onPostReview = () => reply;
    const sent = postsOf(api, one).length;
    fireEvent.click(button(own(doc), M.buttons.confirm_document));
    await waitFor(() => expect(postsOf(api, one)).toHaveLength(sent + 1));
    return typed;
  }
  const expectTypedAside = (doc: DocKey, typed: string, said: string[] = []) => {
    expect(aside(panel(doc))).toEqual({ caption: TYPED, text: typed });
    expect(document.body.textContent).not.toContain('It was not saved');
    expect(alertsIn(panel(doc))).toEqual(said);       // no sentence on the unit about the answer; H4 where it is marked
    expect(within(panel(doc)).queryByRole('textbox', { name: TITLES[doc] })).toBeNull();   // and not back in an open editor
  };

  /** The text was saved by an answer this screen did not hear: nothing is set aside, nothing says that it was not saved,
   *  no sentence stands on the unit, and no editor is open again. Each on its own (Codex re-check 3 on PR #34, finding 8:
   *  the set-aside text gone says nothing of the other three). */
  const expectSettledAsSaved = (doc: DocKey) => {
    expect(panel(doc).querySelector('.unsent')).toBeNull();
    expect(document.body.textContent).not.toContain('It was not saved');
    expect(alertsIn(panel(doc))).toEqual([]);
    expect(within(panel(doc)).queryByRole('textbox', { name: TITLES[doc] })).toBeNull();
  };

  const SAVED: [string, Reply | null][] = [
    ['U3.1 Codex\'s case: the reply is a 201', null],          // the 201 is built in the test
    ['U3.2 the reply is lost', 'network'],
  ];
  it.each(SAVED)('%s, and the edit was recorded: the saved text is on screen, and the typed text is captioned as typed', async (_name, lost) => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const slow = deferred();
    const typed = await sendEdit(api, one, 'part_b', slow.promise);
    await leave();
    const after = later(one, 'two_documents_decided');
    api.views[one.job_id] = after;
    slow.resolve(lost ?? { status: 201, body: after });
    await settle();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain('improving on treatment');           // the saved correction
    // Lost: the return's newer view settles it, and B is marked (decision 48, R-B). A 201 settles it as saved, and
    // since Codex re-check 2 on PR #34 (finding 3; decision 58) the text it saved is no longer set aside once a view
    // at its revision is shown, as when the screen that sent it hears it.
    if (lost) expectTypedAside('part_b', typed, [H4]);
    else expectSettledAsSaved('part_b');
  });

  it('U3.3 the reply has not come on return, and nothing is recorded yet: the typed text is set aside, captioned as typed', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = await sendEdit(api, one, 'part_b', deferred().promise);
    await leave();
    await comeBack();
    await openTab(TITLES.part_b);
    expectTypedAside('part_b', typed);
  });

  it('U3.4 the reply is a stale refusal that arrives after leaving: captioned as typed, and no sentence', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const slow = deferred();
    const typed = await sendEdit(api, one, 'part_b', slow.promise);
    await leave();
    slow.resolve({ status: 409, body: fixtures.refusals.stale });
    await settle();
    await comeBack();
    await openTab(TITLES.part_b);
    expectTypedAside('part_b', typed, [H4]);                // refused, wherever heard: B is marked (R-B)
  });

  it('U3.5 an advice edit in flight: the typed advice is set aside under the advice unit, captioned as typed', async () => {
    const one = viewOf('steps_decided');
    const api = await twoGenerations(one);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Rest, and drink plenty.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => deferred().promise;
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(postsOf(api, one)).toHaveLength(1));
    expect(body(api).action).toBe('edit');
    await leave();
    await comeBack();
    expect(aside(advice())).toEqual({ caption: TYPED, text: 'Rest, and drink plenty.' });
    expect(within(advice()).queryByRole('alert')).toBeNull();
    expect(within(advice()).queryByLabelText('Advice for this patient')).toBeNull();
    expect(document.body.textContent).not.toContain('It was not saved');
  });

  it.each(['part_a', 'part_c'] as const)('U3.6 an edit of %s in flight: as for PART B', async (doc) => {
    const one = viewOf('steps_decided');
    const api = await twoGenerations(one);
    const typed = await sendEdit(api, one, doc, deferred().promise);
    await leave();
    await comeBack();
    await openTab(TITLES[doc]);
    expectTypedAside(doc, typed);
  });

  it('U3.7 a medicines list in flight: no text, no sentence, the editor closed, the list from the view', async () => {
    const one = viewOf('fresh');
    const api = await twoGenerations(one);
    openMedicines();
    fireEvent.change(field(0, 'Dose'), { target: { value: '250mg' } });
    for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => deferred().promise;
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(postsOf(api, one)).toHaveLength(1));
    expect(body(api).action).toBe('edit');
    await leave();
    await comeBack();
    expect(within(medicines()).queryByRole('button', { name: 'Discard changes' })).toBeNull();
    expect(within(medicines()).queryByLabelText('Dose')).toBeNull();
    expect([1, 2, 3].map((i) => entryTick(i).checked)).toEqual([false, false, false]);
    expect(within(medicines()).queryByRole('alert')).toBeNull();
    expect(document.querySelector('.unsent')).toBeNull();
  });

  it('U3.8 an accept in flight: nothing is set aside and there is no sentence', async () => {
    const one = viewOf('steps_decided');
    const api = await twoGenerations(one);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    api.onPostReview = () => deferred().promise;
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(postsOf(api, one)).toHaveLength(1));
    await leave();
    await comeBack();
    expect(document.querySelector('.unsent')).toBeNull();
    expect(within(panel('part_a')).queryByRole('alert')).toBeNull();
  });

  it('U3.9 text in ANOTHER document\'s editor was never sent: when the view changes under it, it is set aside, captioned as typed (since re-check 5, decision C)', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const other = await typeInDocument('part_c', (t) => `${t}\nNEVER-SENT`);
    const slow = deferred();
    const typed = await sendEdit(api, one, 'part_b', slow.promise);
    await leave();
    const after = later(one, 'two_documents_decided');
    after.units.part_c.sha256 = 'c'.repeat(64);                    // PART C is no longer what that text was typed against
    api.views[one.job_id] = after;
    slow.resolve({ status: 201, body: after });
    await settle();
    await comeBack();
    await openTab(TITLES.part_c);
    expect(aside(panel('part_c'))).toEqual({ caption: TYPED, text: other });
    // B's own text was saved by the 201 the screen did not hear: settled once its view is shown (re-check 2, finding 3).
    await openTab(TITLES.part_b);
    expectSettledAsSaved('part_b');
    expect(typed).not.toBe(other);
  });

  it('U3.10 leave and return twice: still captioned as typed', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = await sendEdit(api, one, 'part_b', deferred().promise);
    await leave();
    await comeBack();
    await leaveForTwo();
    await comeBack();
    await openTab(TITLES.part_b);
    expectTypedAside('part_b', typed);
  });

  it('U3.11 newer text typed after the return and set aside is not replaced by the older text on a second return', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    await sendEdit(api, one, 'part_b', deferred().promise);
    await leave();
    await comeBack();
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: 'NEWER-TEXT-NEVER-SENT' } });
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'NEWER-TEXT-NEVER-SENT' });
    await leaveForTwo();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'NEWER-TEXT-NEVER-SENT' });
  });

  it('U3.12 an answer heard in this mount leaves nothing in flight: after a 201 nothing is set aside on return', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const after = later(one, 'two_documents_decided');
    api.views[one.job_id] = after;
    await sendEdit(api, one, 'part_b', Promise.resolve({ status: 201, body: after }));
    await waitFor(() => expect(panel('part_b').textContent).toContain(M.screen.held));
    await leave();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(panel('part_b').querySelector('.unsent')).toBeNull();
  });

  it('U3.12 an answered refusal heard in this mount keeps its text, captioned as typed, through a return (since re-check 5, decision C)', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = await sendEdit(api, one, 'part_b', Promise.resolve({ status: 409, body: fixtures.refusals.stale }));
    await waitFor(() => expect(aside(panel('part_b')).caption).toBe(TYPED));
    await leave();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('U3.13 after the return the unit is decided again from this screen: the set-aside text goes', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = await sendEdit(api, one, 'part_b', deferred().promise);
    await leave();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    const decided = bumped(one, (v) => { v.units.part_b.state = { action: 'rejected', seq: 1 }; });
    api.onPostReview = () => ({ status: 201, body: decided });
    fireEvent.click(button(own('part_b'), M.buttons.reject));
    await waitFor(() => expect(panel('part_b').textContent).toContain(M.screen.rejected));
    expect(panel('part_b').querySelector('.unsent')).toBeNull();
  });

  it('U3.14 Codex\'s case under React StrictMode', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one, true);
    const slow = deferred();
    const typed = await sendEdit(api, one, 'part_b', slow.promise);
    await leave();
    const after = later(one, 'two_documents_decided');
    api.views[one.job_id] = after;
    slow.resolve({ status: 201, body: after });
    await settle();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain('improving on treatment');
    // Settled by the 201 the screen did not hear, once its view is shown (Codex re-check 2 on PR #34, finding 3).
    expectSettledAsSaved('part_b');
    expect(typed.length).toBeGreaterThan(0);
  });
});

// =============================================================================================
// Ruling 4 (finding 5): one normalisation for what is sent
// =============================================================================================

describe('U4 (finding 5): a field is sent as null exactly when the server would call it empty', () => {
  const RAMIPRIL = 1;                                   // a marked entry of the fresh view, with no route

  it('U4.1 Codex\'s case: U+FEFF pasted into an empty route, the entry ticked: the route is sent as typed, in an edit', async () => {
    const view = viewOf('fresh');
    expect(view.units[UNIT_5A].entries[RAMIPRIL].route).toBeNull();
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    openMedicines();
    fireEvent.change(field(RAMIPRIL, 'Route'), { target: { value: BOM } });
    for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api).action).toBe('edit');
    expect(body(api).edit.entries[RAMIPRIL].route).toBe(BOM);
  });

  const rowsWith = (f: (typeof TEXT_FIELDS)[number], value: string) => {
    const rows = rowsFromView(viewOf('fresh'));
    rows[RAMIPRIL] = { ...rows[RAMIPRIL], [f]: value };
    return payloadOf({ status: 'listed', rows }).entries[RAMIPRIL][f];
  };

  it.each(TEXT_FIELDS)('U4.2 U+FEFF alone in the %s field is sent as typed', (f) => {
    expect(rowsWith(f, BOM)).toBe(BOM);
  });

  it('U4.3 space, U+FEFF, space is sent as typed', () => {
    expect(rowsWith('route', ` ${BOM} `)).toBe(` ${BOM} `);
  });

  it.each([['ordinary space', '   '], ['a no-break space', ' '], ['U+0085', '\u0085'], ['the empty string', '']])(
    'U4.4 %s only is sent as null', (_name, value) => {
      expect(rowsWith('route', value)).toBeNull();
    });

  // Codex round 1 on PR #25, P1 1 (the author's ruling 1 of 13 Dec 2026). Python's strip removes a
  // tab and U+001F, so the server's rule calls these empty, and until then they were sent as null:
  // a tab picture typed in place of a dose removed the dose. A value that holds a control
  // character is sent exactly, and the server refuses it (round1.test.tsx has the class).
  it.each([['a tab and a no-break space', '\t '], ['U+001F', '\u001f'], ['a tab', '\t'], ['a line break', '\n']])(
    'U4.4 %s only is NOT sent as null: it is sent exactly', (_name, value) => {
      expect(rowsWith('route', value)).toBe(value);
    });

  it('U4.5 for every value: null exactly when the server\'s rule says empty and it holds no control character, and otherwise as typed', () => {
    const values = ['', ' ', BOM, ` ${BOM}`, `${BOM}\t`, '\u0085', '\u001c\u001d', ' ', '​', 'oral', ' oral ', '　', '0'];
    for (const value of values) {
      const sent = rowsWith('dose', value);
      expect([value, sent === null]).toEqual([value, normalField(value) === null && !holdsControl(value)]);
      if (sent !== null) expect(sent).toBe(value);
    }
  });

  it('U4.6 no trim(), trimStart() or trimEnd() in the source but the label check and the lost-edits list', () => {
    const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
    const found: string[] = [];
    for (const [path, text] of Object.entries(sources)) {
      if (path.includes('.test.') || path.startsWith('../test/')) continue;
      text.split('\n').forEach((line) => {
        const code = line.replace(/\/\/.*$/, '');
        for (const _hit of code.match(/\.trim(Start|End)?\(/g) ?? []) found.push(`${path}: ${line.trim()}`);
      });
    }
    expect(Object.keys(sources).length).toBeGreaterThan(15);
    expect(found.sort()).toEqual([
      '../components/GenerateForm.tsx: const ready = !unsafeDirection && label.trim().length > 0 && pyStrip(notes).length > 0;',
      '../components/GenerateForm.tsx: const sentLabel = label.trim();',
      "./drafts.ts: const visible = out.filter((l) => l.line.trim() !== '');",
    ]);
  });
});

// =============================================================================================
// Ruling 5 (finding 6): one entry, one row
// =============================================================================================

describe('U5 (finding 6): no two rows of the medicines list share a key', () => {
  it('U5.1 Codex\'s case: two marked entries share an id: no review screen, and nothing is sent', async () => {
    const view = viewOf('fresh');
    const entries = view.units[UNIT_5A].entries;
    expect(entries[1].marks.length && entries[2].marks.length).toBeTruthy();
    entries[2].entry_id = entries[1].entry_id;
    const api = await openUnreadable(view);
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(api.posts()).toHaveLength(0);
  });

  it.each([
    ['two unmarked entries share an id', (e: ReviewView['units'][typeof UNIT_5A]['entries']) => { e[1].entry_id = e[0].entry_id; }],
    ['three entries share an id', (e) => { e[1].entry_id = e[0].entry_id; e[2].entry_id = e[0].entry_id; }],
    ['the two are not next to each other', (e) => { e[3].entry_id = e[0].entry_id; }],
  ] as [string, (e: ReviewView['units'][typeof UNIT_5A]['entries']) => void][])('U5.2 %s: the view cannot be read', (_name, change) => {
    const view = viewOf('steps_decided');
    change(view.units[UNIT_5A].entries);
    expect(readable(view)).toBe(false);
  });

  it('U5.3 two entries the clinician added (no id) are two rows', () => {
    const view = viewOf('medicines_edited');
    const entries = view.units[UNIT_5A].entries;
    expect(entries[4].entry_id).toBeNull();
    entries.push({ ...structuredClone(entries[4]), drug: 'invented-second' });
    expect(readable(view)).toBe(true);
    const keys = rowsFromView(view).map((r) => r.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it.each(['added-4', 'added:4', 'id:reconciliation.1'])('U5.4 an entry whose id is "%s" does not share another row\'s key', (id) => {
    const view = viewOf('medicines_edited');
    expect(view.units[UNIT_5A].entries[4].entry_id).toBeNull();          // the row whose key is its place, 4
    view.units[UNIT_5A].entries[0].entry_id = id;
    expect(readable(view)).toBe(true);
    const keys = rowsFromView(view).map((r) => r.key);
    expect(new Set(keys).size).toBe(keys.length);
  });

  it.each(['new-5', 'new:5'])('U5.4 an entry whose id is "%s": typing in the row added in the editor changes that row only', async (id) => {
    const view = viewOf('medicines_edited');
    expect(view.units[UNIT_5A].entries).toHaveLength(5);
    view.units[UNIT_5A].entries[0].entry_id = id;
    await openReview(view);
    openMedicines();
    const first = field(0, 'Medicine').value;
    fireEvent.click(button(medicines(), M.buttons.add_entry));
    fireEvent.change(field(5, 'Medicine'), { target: { value: 'typed-in-the-new-row' } });
    expect(field(5, 'Medicine').value).toBe('typed-in-the-new-row');
    expect(field(0, 'Medicine').value).toBe(first);
  });
});

// =============================================================================================
// Ruling 7 (finding 8): the view's own tick comes back with its values
// =============================================================================================

describe('U7 (finding 8): an entry the view records as confirmed is confirmed whenever it has the view\'s values', () => {
  const RAMIPRIL = 1;
  async function open(): Promise<{ api: FakeApi; view: ReviewView }> {
    const view = viewOf('medicines_edited');
    expect(view.units[UNIT_5A].entries[RAMIPRIL]).toMatchObject({ clinician: 'confirmed', dose: '2.5mg', marks: [] });
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    openMedicines();
    return { api, view };
  }
  async function confirm(api: FakeApi): Promise<Record<string, any>> {
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    return body(api);
  }

  it('U7.1 Codex\'s case: change its dose, discard: nothing differs from the view, so Confirm is an accept', async () => {
    const { api, view } = await open();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    fireEvent.click(button(medicines(), 'Discard changes'));
    expect(await confirm(api)).toEqual({ unit: UNIT_5A, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[UNIT_5A].sha256, contract: M.rules.contract });
  });

  it('U7.1 change its dose, discard, then change another entry: it is sent as confirmed', async () => {
    const { api } = await open();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    fireEvent.click(button(medicines(), 'Discard changes'));
    openMedicines();
    fireEvent.change(field(0, 'Dose'), { target: { value: '750mg' } });
    const sent = await confirm(api);
    expect(sent.action).toBe('edit');
    expect(sent.edit.entries[RAMIPRIL]).toMatchObject({ dose: '2.5mg', confirmed: true });
  });

  it('U7.2 change its dose and type the dose back: nothing differs from the view, so Confirm is an accept', async () => {
    const { api } = await open();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg' } });
    expect((await confirm(api)).action).toBe('accept');
  });

  it('U7.3 remove it and put it back: nothing differs from the view, so Confirm is an accept', async () => {
    const { api } = await open();
    fireEvent.click(button(entry(RAMIPRIL), 'Remove entry'));
    fireEvent.click(button(medicines(), 'Put back'));
    expect((await confirm(api)).action).toBe('accept');
  });

  it('U7.5 a recorded tick that can be unticked (a marked entry, which no view of the server\'s is) is unticked when the clinician unticks it', async () => {
    const view = viewOf('medicines_edited');
    view.units[UNIT_5A].entries[RAMIPRIL].marks = ['notes_disagree'];
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    fireEvent.click(entryTick(RAMIPRIL));
    expect(entryTick(RAMIPRIL).checked).toBe(false);
    const sent = await confirm(api);
    expect(sent.edit.entries[RAMIPRIL].confirmed).toBe(false);
  });

  it('U7.4 change its dose and leave it changed: sent with the new dose, and not as confirmed', async () => {
    const { api } = await open();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    const sent = await confirm(api);
    expect(sent.action).toBe('edit');
    expect(sent.edit.entries[RAMIPRIL]).toMatchObject({ dose: '5mg', confirmed: false });
  });
});

// =============================================================================================
// Ruling 8 (finding 9): a dispatch code at another status is an answer this app cannot read
// =============================================================================================

describe('U8 (finding 9): a dispatch code counts only with the status the dispatcher sends it with', () => {
  it.each([[502, 'worker_invoke_failed'], [503, 'dispatch_failed'], [500, 'worker_invoke_failed'], [504, 'dispatch_failed']] as const)(
    'U8.1 a %i with %s: the uncertain sentence', (status, code) => {
      expect(dispatchMessage(status, code)).toBe(UNCERTAIN);
    });

  it.each([[500, 'dispatch_failed'], [503, 'worker_invoke_failed']] as const)('U8.1 a %i with %s: could not be started', (status, code) => {
    expect(dispatchMessage(status, code)).toBe(COULD_NOT_START);
  });
});
