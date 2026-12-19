import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { FakeApi, TITLES, deferred, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { Reply, ViewName } from '../test/harness';
import { M } from './text';
import { UNIT_5A, UNIT_5B } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex re-check 3 on PR #22 (at 94ab599): the CSO's rulings of 6 Dec 2026. Finding 1 goes
 * to a follow-up for the review function (decision A). Here: finding 2 (ruling 2), and
 * findings 3 and 5 (ruling 3). The test ids (W2.1 ...) are the rows of the tables in the PR
 * body. Each finding was first reproduced here as a failing test.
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
const entry = (i: number) => medicines().querySelectorAll('.entry')[i] as HTMLElement;
const entryTick = (i: number) => within(entry(i)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement;
const field = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;
const openMedicines = () => fireEvent.click(button(medicines(), 'Edit medicines'));
const aside = (within_: HTMLElement) => ({
  caption: within_.querySelector(':scope > .unsent p')?.textContent ?? null,
  text: within_.querySelector(':scope > .unsent pre')?.textContent ?? null,
});
const NONE = { caption: null, text: null };

const TYPED = 'This is what you typed. Check the screen above to see whether it was saved.';
const STALE = { status: 409, body: fixtures.refusals.stale } as Reply;

/** Open a document's editor, put `text` in it, and press Confirm. */
async function sendEdit(api: FakeApi, doc: DocKey, text: string | null, reply: Reply | Promise<Reply>): Promise<void> {
  await openTab(TITLES[doc]);
  fireEvent.click(button(own(doc), 'Edit document'));
  if (text !== null) fireEvent.change(editor(doc), { target: { value: text } });
  fireEvent.click(tick(own(doc), M.screen.attest_document));
  api.onPostReview = () => reply;
  const sent = api.posts().length;
  fireEvent.click(button(own(doc), M.buttons.confirm_document));
  await waitFor(() => expect(api.posts()).toHaveLength(sent + 1));
  await settle();
}
/** A decision on PART A that the clinician did not type anything for. */
async function rejectA(api: FakeApi, reply: Reply): Promise<void> {
  await openTab(TITLES.part_a);
  api.onPostReview = () => reply;
  const sent = api.posts().length;
  const reads = api.gets('/review').length;
  fireEvent.click(button(own('part_a'), M.buttons.reject));
  await waitFor(() => expect(api.posts()).toHaveLength(sent + 1));
  await waitFor(() => expect(api.gets('/review').length).toBeGreaterThan(reads));
  await settle();
}

// =============================================================================================
// Ruling 2 (finding 2): a tick the clinician took off stays off
// =============================================================================================

describe('W2 (finding 2): a recorded tick the clinician took off does not come back by itself', () => {
  const RAMIPRIL = 1;
  /** A confirmed entry that still has a checkbox: a view of the server's never has one
   *  (review_render clears the marks when it confirms), so this view is made by hand. */
  async function open(): Promise<{ api: FakeApi; view: ReviewView }> {
    const view = viewOf('medicines_edited');
    expect(view.units[UNIT_5A].entries[RAMIPRIL]).toMatchObject({ clinician: 'confirmed', dose: '2.5mg' });
    view.units[UNIT_5A].entries[RAMIPRIL].marks = ['notes_disagree'];
    const api = await openReview(view);
    api.onPostReview = () => STALE;
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    return { api, view };
  }
  const untick = () => {
    fireEvent.click(entryTick(RAMIPRIL));
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  };

  it('W2.1 Codex\'s case: untick, then Discard changes: still off, and the entry is sent as not confirmed', async () => {
    const { api } = await open();
    openMedicines();
    untick();
    fireEvent.click(button(medicines(), 'Discard changes'));
    expect(entryTick(RAMIPRIL).checked).toBe(false);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api).action).toBe('edit');
    expect(body(api).edit.entries[RAMIPRIL]).toMatchObject({ dose: '2.5mg', confirmed: false });
  });

  it('W2.2 Codex\'s second case: untick, then a space added to its dose: still off', async () => {
    await open();
    openMedicines();
    untick();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg ' } });
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('W2.3 untick, then its dose changed and typed back: still off', async () => {
    await open();
    openMedicines();
    untick();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg' } });
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('W2.4 untick, then the entry removed and put back: still off', async () => {
    await open();
    openMedicines();
    untick();
    fireEvent.click(button(entry(RAMIPRIL), 'Remove entry'));
    fireEvent.click(button(medicines(), 'Put back'));
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('W2.5 untick with the editor closed, then the editor opened and closed with nothing changed: still off', async () => {
    await open();
    untick();
    openMedicines();
    fireEvent.click(button(medicines(), 'Discard changes'));
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('W2.5 untick, Discard changes, then the editor opened again and a space added to its dose: still off', async () => {
    await open();
    openMedicines();
    untick();
    fireEvent.click(button(medicines(), 'Discard changes'));
    openMedicines();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg ' } });
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('W2.6 the clinician ticks it again: on, and the view\'s tick comes back with its values as before', async () => {
    await open();
    openMedicines();
    untick();
    fireEvent.click(entryTick(RAMIPRIL));
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    expect(entryTick(RAMIPRIL).checked).toBe(false);
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg' } });
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    fireEvent.click(button(medicines(), 'Discard changes'));
    expect(entryTick(RAMIPRIL).checked).toBe(true);
  });

  it('W2.7 a new view starts the editor again: the view\'s tick is the view\'s', async () => {
    const { api, view } = await open();
    untick();
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { v.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 1 }; }) });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(advice().textContent).toContain(M.screen.step_confirmed));
    expect(entryTick(RAMIPRIL).checked).toBe(true);
  });

  it('W2.7 the same with the editor open: after the new view the untick is no longer held against the row', async () => {
    const { api, view } = await open();
    openMedicines();
    untick();
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { v.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 1 }; }) });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(advice().textContent).toContain(M.screen.step_confirmed));
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '5mg' } });
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg' } });
    expect(entryTick(RAMIPRIL).checked).toBe(true);
  });
});

// =============================================================================================
// Ruling 3 (findings 3 and 5): every aside is made one way
// =============================================================================================

describe('W3 (findings 3 and 5): only typed changes are set aside, and never as "not saved" beside the same text', () => {
  const finalOf = (view: ReviewView) => later(view, 'two_documents_decided').units.part_b.final_text as string;

  it('W3.1 Codex\'s finding 3: sent without its last newline and lost, shown saved; the editor opened, the newline removed, the editor closed: captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    const typed = finalOf(view).replace(/\n$/, '');
    expect(`${typed}\n`).toBe(after.units.part_b.final_text);
    api.views[view.job_id] = after;
    await sendEdit(api, 'part_b', typed, 'network');
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    fireEvent.click(button(own('part_b'), 'Edit document'));
    expect(editor('part_b').value).toBe(`${typed}\n`);                 // the saved text, with the newline the server added
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    expect(document.body.textContent).not.toContain('It was not saved');
  });

  // Codex re-check 1 on PR #34, re-check 4 (decision 48): what is set aside is asked by typedChanged, the
  // way the server would release a document or clean the advice. Text the server would store as the view
  // holds it is no change, so it sets nothing aside (until 114767c it was set aside, captioned as typed).
  it('W3.2 a document\'s editor closed on text the view holds for it, as the server stores it: nothing set aside', async () => {
    const view = viewOf('two_documents_decided');
    await openReview(view);
    await openTab(TITLES.part_b);
    const typed = `${(view.units.part_b.final_text as string).trimEnd()}   \n\n`;
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b'))).toEqual(NONE);
  });

  it('W3.2 the advice editor closed on the advice the view holds, with space typed round it: nothing set aside', async () => {
    const view = viewOf('steps_decided');
    await openReview(view);
    const typed = `  ${view.units[UNIT_5B].advice_text}  \n`;
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: typed } });
    fireEvent.click(button(advice(), 'Close editor'));
    expect(aside(advice())).toEqual(NONE);
  });

  it('W3.3 an editor closed on other text: captioned as typed, as every aside (since re-check 5, decision C; it was "It was not saved.") (a document; the advice)', async () => {
    await openReview(viewOf('two_documents_decided'));
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: 'OTHER TEXT' } });
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'OTHER TEXT' });
    await openTab(TITLES.part_a);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Other advice.' } });
    fireEvent.click(button(advice(), 'Close editor'));
    expect(aside(advice())).toEqual({ caption: TYPED, text: 'Other advice.' });
  });

  it('W3.3 an editor opened and closed with nothing typed sets nothing aside (a document; the advice)', async () => {
    await openReview(viewOf('two_documents_decided'));
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b'))).toEqual(NONE);
    await openTab(TITLES.part_a);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.click(button(advice(), 'Close editor'));
    expect(aside(advice())).toEqual(NONE);
  });

  /** A PART B edit whose answer is lost: its text is set aside, captioned as typed. Then
   *  PART B's editor is opened again and NOTHING is typed in it. */
  async function lostThenReopened(): Promise<{ api: FakeApi; view: ReviewView; typed: string }> {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = `${view.units.part_b.text}\nA-CORRECTION-TYPED-AND-SENT`;
    await sendEdit(api, 'part_b', typed, 'network');
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    fireEvent.click(button(own('part_b'), 'Edit document'));
    return { api, view, typed };
  }

  it('W3.4 Codex\'s finding 5: then a decision on PART A is lost: PART B\'s set-aside text is as it was', async () => {
    const { api, typed } = await lostThenReopened();
    await rejectA(api, 'network');
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('W3.5 then a decision on PART A is refused (stale): PART B\'s set-aside text is as it was', async () => {
    const { api, typed } = await lostThenReopened();
    await rejectA(api, STALE);
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('W3.6 then a view moves the untouched editor\'s base: PART B\'s set-aside text is as it was', async () => {
    const { api, view, typed } = await lostThenReopened();
    const moved = bumped(view, (v) => {
      v.units.part_a.state = { action: 'rejected', seq: 2 };
      v.units.part_b.sha256 = 'b'.repeat(64);
    });
    await openTab(TITLES.part_a);
    api.onPostReview = () => ({ status: 201, body: moved });
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(panel('part_a').textContent).toContain(M.screen.rejected));
    await openTab(TITLES.part_b);
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();   // the editor did start again
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('W3.7 the same for the advice: an advice edit is lost, the advice editor opened and nothing typed, another decision lost', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Rest, and drink plenty.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => 'network';
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(aside(advice())).toEqual({ caption: TYPED, text: 'Rest, and drink plenty.' }));
    fireEvent.click(button(advice(), 'Edit advice'));
    await rejectA(api, 'network');
    expect(aside(advice())).toEqual({ caption: TYPED, text: 'Rest, and drink plenty.' });
  });

  it('W3.7 and a view that moves the untouched advice editor\'s base leaves the advice\'s set-aside text as it was', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Rest, and drink plenty.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => 'network';
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(aside(advice())).toEqual({ caption: TYPED, text: 'Rest, and drink plenty.' }));
    fireEvent.click(button(advice(), 'Edit advice'));
    const moved = bumped(view, (v) => {
      v.units.part_a.state = { action: 'rejected', seq: 1 };
      v.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 2 };
    });
    api.onPostReview = () => ({ status: 201, body: moved });
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(panel('part_a').textContent).toContain(M.screen.rejected));
    expect(within(advice()).queryByLabelText('Advice for this patient')).toBeNull();          // the editor did start again
    expect(aside(advice())).toEqual({ caption: TYPED, text: 'Rest, and drink plenty.' });
  });

  it('W3.8 an editor with a change of its own does replace it: the newer text', async () => {
    const { api } = await lostThenReopened();
    fireEvent.change(editor('part_b'), { target: { value: 'NEWER-TEXT-NEVER-SENT' } });
    await rejectA(api, 'network');
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'NEWER-TEXT-NEVER-SENT' });
  });

  it('W3.9 a lost accept of a unit that has text set aside: the text is as it was', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = `${view.units.part_b.text}\nA-CORRECTION-TYPED-AND-SENT`;
    await sendEdit(api, 'part_b', typed, 'network');
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(body(api, 1).action).toBe('accept');
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('W3.9 a document confirmed again as its edited text, from a closed editor, and lost: nothing was typed, so nothing is set aside', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_b);
    api.onPostReview = () => 'network';
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(body(api)).toMatchObject({ action: 'edit', edit: { text: view.units.part_b.final_text } });
    expect(aside(panel('part_b'))).toEqual(NONE);
  });

  it('W3.10 an open editor confirmed with its text as it opened, and lost: nothing is set aside', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await sendEdit(api, 'part_b', null, 'network');
    expect(body(api)).toMatchObject({ action: 'edit', edit: { text: view.units.part_b.final_text } });
    expect(aside(panel('part_b'))).toEqual(NONE);
  });

  it('W3.11 the same decision in flight when the screen is left: nothing is set aside on return', async () => {
    const one = viewOf('two_documents_decided');
    const api = startApp();
    api.queue(one);
    api.queue(viewOf('fresh'));
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    await sendEdit(api, 'part_b', null, deferred().promise);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual(NONE);
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
  });

  it('W3.13 one function writes the set-aside text, and nothing else does', () => {
    const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
    const writes: string[] = [];
    for (const [path, text] of Object.entries(sources)) {
      if (path.includes('.test.') || path.startsWith('../test/')) continue;
      text.split('\n').forEach((line) => {
        if (/\.unsent\[[^\]]+\]\s*=[^=]/.test(line.replace(/\/\/.*$/, ''))) writes.push(`${path}: ${line.trim()}`);
      });
    }
    expect(writes).toHaveLength(1);
    expect(writes[0]).toMatch(/^\.\/drafts\.ts: /);
  });
});
