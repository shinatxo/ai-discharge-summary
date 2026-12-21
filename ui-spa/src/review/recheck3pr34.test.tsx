import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, deferred, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi } from '../test/harness';
import { M } from './text';
import { UNIT_5B } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex re-check 3 on PR #34 (at 9848501), the screen's findings, each reproduced before its fix (decision 60; the
 * plan approved in decision 61). Every test starts from an invented generation in the fixtures; every typed value is
 * invented.
 */

const STALE = { status: 409, body: { ok: false, error: 'stale' } };
const DISPLACED = M.screen.displaced_text;

const region = (name: string) => screen.getByRole('region', { name });
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const button = (area: HTMLElement, name: string) => within(area).getByRole('button', { name }) as HTMLButtonElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(button(area, name));
const change = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const advice = () => region(M.advice.heading);
const docBox = (doc: DocKey) => screen.getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
const adviceBox = () => within(advice()).getByLabelText(M.advice.box_label) as HTMLTextAreaElement;
const tickBox = (area: HTMLElement, name: string) => within(area).getByRole('checkbox', { name }) as HTMLInputElement;
const asideIn = (area: HTMLElement) => area.querySelector('.unsent pre')?.textContent ?? null;
const dismissals = (area: HTMLElement) => within(area).queryAllByRole('button', { name: M.buttons.discard_aside });
const leave = async () => {
  fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
  await settle();
};
const comeBack = async () => {
  fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
  await screen.findByRole('tablist');
  await settle();
};
/** The server's next view: one revision on. */
function next(view: ReviewView, edit: (v: ReviewView) => void = () => undefined): ReviewView {
  const v = structuredClone(view);
  v.review_rev = view.review_rev + 1;
  edit(v);
  return v;
}

// ---- A2, finding 1 --------------------------------------------------------------------------------------------------
// CLASS: a hold that an answer makes untrue, but that only the next view taken ends.

/** A correction typed in the GP letter, displaced by the advice's rejection refused as stale, the advice's own mark
 *  dismissed; then typed again and sent, its answer held; the screen left. Returns what the rest needs. */
async function displacedLetterResentAndLeft() {
  const base = viewOf('two_documents_decided');
  const api = await openReview(base);
  await openTab(TITLES.part_b);
  click(controls('part_b'), M.buttons.edit_document);
  const typed = docBox('part_b').value.replace('in 1 week', 'in 3 days');
  expect(typed).toContain('GP to recheck U&E in 3 days.');
  change(docBox('part_b'), typed);
  await openTab(TITLES.part_a);
  const refreshed = next(base, (v) => { v.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 2 }; });
  api.views[base.job_id] = refreshed;
  api.onPostReview = () => STALE;
  click(advice(), M.buttons.reject);
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  await settle();
  fireEvent.click(dismissals(advice())[0]);
  await openTab(TITLES.part_b);
  expect(region(TITLES.part_b).textContent).toContain(DISPLACED);
  click(controls('part_b'), M.buttons.edit_document);
  change(docBox('part_b'), typed);
  fireEvent.click(tickBox(controls('part_b'), M.screen.attest_document));
  const answer = deferred();
  api.onPostReview = () => answer.promise;
  click(controls('part_b'), M.buttons.confirm_document);
  await waitFor(() => expect(api.posts()).toHaveLength(2));
  await leave();
  const saved = next(refreshed, (v) => { v.units.part_b.state = { action: 'edited', seq: 2 }; v.units.part_b.final_text = typed; });
  return { api, saved, typed, answer };
}

/** PART C confirmed: how many requests that sent. */
async function finishFromC(api: FakeApi): Promise<number> {
  await openTab(TITLES.part_c);
  const before = api.posts().length;
  api.onPostReview = () => new Promise(() => undefined);
  const tick = tickBox(controls('part_c'), M.screen.attest_document);
  if (!tick.disabled) fireEvent.click(tick);
  const confirm = button(controls('part_c'), M.buttons.confirm_document);
  if (!confirm.disabled) fireEvent.click(confirm);
  await settle();
  return api.posts().length - before;
}

describe('re-check 3, finding 1: a 201 settles the text it saved as soon as it is heard, against the revision on screen', () => {
  it('Codex\u2019s steps: the saved letter is on screen, then its delayed 201 comes: the correction goes, and C is sent with no further read', async () => {
    const { api, saved, typed, answer } = await displacedLetterResentAndLeft();
    api.views[saved.job_id] = saved;                                       // committed; the answer is still on its way
    await comeBack();
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.doc-text')?.textContent).toBe(typed);     // the saved text, shown
    expect(region(TITLES.part_b).textContent).toContain(DISPLACED);        // true until its answer is heard
    const reads = api.gets().length;
    await act(async () => answer.resolve({ status: 201, body: saved }));
    await settle();
    expect(asideIn(region(TITLES.part_b))).toBeNull();
    expect(region(TITLES.part_b).textContent).not.toContain(DISPLACED);
    expect(dismissals(region(TITLES.part_b))).toHaveLength(0);
    expect(await finishFromC(api)).toBe(1);
    expect(api.gets()).toHaveLength(reads);
  });

  it('the safety-net advice, the same: its hold ends with the 201, and its controls are free', async () => {
    const base = viewOf('two_documents_decided');
    const api = await openReview(base);
    const typed = 'Return if the SYNTHETIC cough gets worse.';
    click(advice(), M.buttons.edit_advice);
    change(adviceBox(), typed);
    const refreshed = next(base);
    api.views[base.job_id] = refreshed;
    api.onPostReview = () => STALE;
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);                           // refused: every open editor is set aside
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    await openTab(TITLES.part_a);
    expect(advice().textContent).toContain(DISPLACED);
    click(advice(), M.buttons.edit_advice);
    change(adviceBox(), typed);
    fireEvent.click(tickBox(advice(), M.screen.attest_advice));
    const answer = deferred();
    api.onPostReview = () => answer.promise;
    click(advice(), M.buttons.confirm_advice);
    fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));      // the GP letter is hand-edited
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await leave();
    const saved = { ...viewOf('after_step_edit'), job_id: base.job_id, review_rev: refreshed.review_rev + 1 };
    api.views[base.job_id] = saved;
    await comeBack();
    expect(asideIn(advice())).toBe(typed);
    expect(tickBox(advice(), M.screen.attest_advice).disabled).toBe(true);                 // held: displaced
    const reads = api.gets().length;
    await act(async () => answer.resolve({ status: 201, body: saved }));
    await settle();
    expect(asideIn(advice())).toBeNull();
    expect(advice().textContent).not.toContain(DISPLACED);
    expect(tickBox(advice(), M.screen.attest_advice).disabled).toBe(false);
    expect(button(advice(), M.buttons.reject).disabled).toBe(false);
    expect(api.gets()).toHaveLength(reads);
  });

  it('partner: text typed after that decision stays when its 201 comes', async () => {
    const { api, saved, answer } = await displacedLetterResentAndLeft();
    api.views[saved.job_id] = saved;
    await comeBack();
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.edit_document);
    const later = `${docBox('part_b').value}\nSYNTHETIC-TYPED-LATER`;
    change(docBox('part_b'), later);
    click(controls('part_b'), M.buttons.close_editor);
    expect(asideIn(region(TITLES.part_b))).toBe(later);
    await act(async () => answer.resolve({ status: 201, body: saved }));
    await settle();
    expect(asideIn(region(TITLES.part_b))).toBe(later);
  });

  it('partner: a 201 ahead of the view on screen settles nothing until a view at its revision is shown', async () => {
    const { api, saved, typed, answer } = await displacedLetterResentAndLeft();
    await comeBack();                                                      // the view before the decision
    await openTab(TITLES.part_b);
    expect(asideIn(region(TITLES.part_b))).toBe(typed);
    api.views[saved.job_id] = saved;
    await act(async () => answer.resolve({ status: 201, body: saved }));
    await settle();
    expect(region(TITLES.part_b).querySelector('.doc-text')?.textContent).not.toBe(typed); // not shown saved yet
    expect(asideIn(region(TITLES.part_b))).toBe(typed);                    // so it stays where it can be read
    await leave();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.doc-text')?.textContent).toBe(typed);
    expect(asideIn(region(TITLES.part_b))).toBeNull();
  });
});
