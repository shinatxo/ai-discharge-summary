import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, deferred, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi, Reply } from '../test/harness';
import { M } from './text';
import { UNIT_5A } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex round 1 on PR #34, finding 1, fixed by design (the 8 Dec rule; decision 44).
 *
 * THE RULE. While any decision this tab sent for a review has no answer, the tab sends no decision that
 * could finish that review, whatever happens to typed text, the open editor, the document shown or the
 * screen (leave and return). The hold clears only on that request's answer, or, when its outcome is
 * unknown, once a read shows a newer revision; a decision the read shows the clinician must check is
 * then decided again or dismissed before finishing (c0e023a's rule).
 *
 * Every test starts from two documents decided (A accepted, B edited, C undecided), so rejecting or
 * confirming C finishes the review.
 */

// The wording ruled on 18 Dec 2026 (decision 44), to the letter; H3 as decision 48 (R-E) words it.
const H1 = 'An earlier decision on this review has not been answered yet. Nothing that would finish the review can be sent until it is.';
const H2 = 'An earlier decision may still take effect. You can keep working, but nothing that would finish the review can be sent until Try again shows a newer version of the review. If it stays unchanged, start a new generation.';
const H3 = 'Check the medicines list above to see whether your last decision was saved. Confirm the list again, or dismiss the correction, before finishing.';
const H4 = 'Check this document to see whether your last decision was saved. Decide it again, or dismiss the correction, before finishing.';
// Decision 45 (19 Dec 2026), to the letter. {units} as the screen names them, joined as listOfDocs joins.
const H5 = (units: string) => `Check ${units}: your last decision there may not have been saved. Decide again, or dismiss the correction, before finishing.`;
const H6 = 'Check the safety-net advice above to see whether your last decision was saved. Decide it again, or dismiss the correction, before finishing.';

const region = (name: string) => screen.getByRole('region', { name });
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(within(area).getByRole('button', { name }));
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const leaveAndReturn = async () => {
  fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
  fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
  await screen.findByRole('tablist');
};

function rejectedB(view: ReviewView): ReviewView {
  const next = structuredClone(view);
  next.review_rev = view.review_rev + 1;
  next.units.part_b.state = { action: 'rejected', seq: 2 };
  next.units.part_b.final_text = null;
  return next;
}

/** Reject B, and hold its answer until the test gives it. */
async function rejectBUnanswered(): Promise<{ api: FakeApi; view: ReviewView; answer: (reply: Reply) => Promise<void> }> {
  const view = viewOf('two_documents_decided');
  const api = await openReview(view);
  const held = deferred();
  api.onPostReview = () => held.promise;
  await openTab(TITLES.part_b);
  click(controls('part_b'), M.buttons.reject);
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  api.onPostReview = () => ({ status: 201, body: rejectedB(view) });
  return { api, view, answer: async (reply) => act(async () => held.resolve(reply)) };
}

/** Remove a medicine (5a), and hold its answer until the test gives it. */
async function removeMedicineUnanswered(): Promise<{ api: FakeApi; view: ReviewView; answer: (reply: Reply) => Promise<void> }> {
  const view = viewOf('two_documents_decided');
  const api = await openReview(view);
  const held = deferred();
  api.onPostReview = () => held.promise;
  const meds = region(M.medicines.heading);
  click(meds, M.buttons.edit_medicines);
  fireEvent.click(within(meds).getAllByRole('button', { name: M.buttons.remove_entry })[0]);
  fireEvent.click(within(meds).getByRole('checkbox', { name: M.screen.attest_medicines }));
  click(meds, M.buttons.confirm_medicines);
  // B is hand-edited, so the 5a change first says which edits it will lose.
  fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5A, action: 'edit' });
  api.onPostReview = () => ({ status: 201, body: view });
  return { api, view, answer: async (reply) => act(async () => held.resolve(reply)) };
}

/** Try to finish the review from C, both ways, and say whether anything was sent. */
async function finishFromC(api: FakeApi): Promise<number> {
  await openTab(TITLES.part_c);
  const before = api.posts().length;
  const area = controls('part_c');
  const tick = within(area).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
  if (!tick.disabled) fireEvent.click(tick);
  for (const name of [M.buttons.confirm_document, M.buttons.reject]) {
    const b = within(area).getByRole('button', { name }) as HTMLButtonElement;
    if (!b.disabled) fireEvent.click(b);
  }
  await settle();
  return api.posts().length - before;
}

describe('finding 1: no decision that could finish the review is sent over an unanswered one', () => {
  it.each([['a rejection of B', rejectBUnanswered], ['a medicine removal', removeMedicineUnanswered]])(
    'Codex\u2019s reproduction, %s: leave, return, reject C: nothing is sent', async (_name, start) => {
      const { api } = await start();
      await leaveAndReturn();
      expect(await finishFromC(api)).toBe(0);
      expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H1);
    });

  it.each([
    ['another document shown', async () => { await openTab(TITLES.part_a); }],
    ['B\u2019s editor opened and closed', async () => {
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.edit_document);
      click(controls('part_b'), M.buttons.close_editor);
    }],
    ['text typed in B and then emptied', async () => {
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.edit_document);
      const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
      fireEvent.change(box, { target: { value: `${box.value}\nSYNTHETIC-CORRECTION` } });
      fireEvent.change(box, { target: { value: '' } });
      click(controls('part_b'), M.buttons.close_editor);
    }],
    ['text typed in B and then made equal to the draft', async () => {
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.edit_document);
      const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
      const draft = box.value;
      fireEvent.change(box, { target: { value: `${draft}\nSYNTHETIC-CORRECTION` } });
      fireEvent.change(box, { target: { value: draft } });
      click(controls('part_b'), M.buttons.close_editor);
    }],
  ])('the hold is not lost by %s', async (_name, act_) => {
    const { api } = await rejectBUnanswered();
    await leaveAndReturn();
    await act_();
    expect(await finishFromC(api)).toBe(0);
  });

  it('control: the answer clears the hold, and C can then be decided', async () => {
    const { api, view, answer } = await rejectBUnanswered();
    await leaveAndReturn();
    expect(await finishFromC(api)).toBe(0);
    await answer({ status: 201, body: rejectedB(view) });
    await settle();
    expect(await finishFromC(api)).toBe(1);
  });

  it('an answer that says nothing: the hold stays, H2 offers Try again, and a newer view asks for B again', async () => {
    const { api, view, answer } = await rejectBUnanswered();
    await leaveAndReturn();
    await answer('network');
    await settle();
    const alert = screen.getAllByRole('alert').find((a) => a.textContent?.includes(H2)) as HTMLElement;
    expect(alert).toBeTruthy();
    expect(within(alert).getByRole('button', { name: M.buttons.try_again })).toBeTruthy();
    expect(await finishFromC(api)).toBe(0);
    // Try again reads a view at the same revision: nothing changes.
    fireEvent.click(within(screen.getAllByRole('alert').find((a) => a.textContent?.includes(H2)) as HTMLElement)
      .getByRole('button', { name: M.buttons.try_again }));
    await settle();
    expect(screen.getAllByRole('alert').some((a) => a.textContent?.includes(H2))).toBe(true);
    expect(await finishFromC(api)).toBe(0);
    // A newer revision: B's decision must be checked, then decided again or dismissed.
    api.views[view.job_id] = rejectedB(view);
    fireEvent.click(within(screen.getAllByRole('alert').find((a) => a.textContent?.includes(H2)) as HTMLElement)
      .getByRole('button', { name: M.buttons.try_again }));
    await settle();
    expect(screen.queryAllByRole('alert').some((a) => a.textContent?.includes(H2))).toBe(false);
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).textContent).toContain(H4);
    click(region(TITLES.part_b), M.buttons.discard_aside);
    expect(await finishFromC(api)).toBe(1);
  });

  it('a known refusal: B must be decided again or dismissed before finishing', async () => {
    const { api, answer } = await rejectBUnanswered();
    await leaveAndReturn();
    await answer({ status: 409, body: { ok: false, error: 'stale' } });
    await settle();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).textContent).toContain(H4);
    click(region(TITLES.part_b), M.buttons.discard_aside);
    expect(await finishFromC(api)).toBe(1);
  });

  it('a medicine removal refused: H3 under the list, dismissed there', async () => {
    const { api, answer } = await removeMedicineUnanswered();
    await leaveAndReturn();
    await answer({ status: 409, body: { ok: false, error: 'stale' } });
    await settle();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_a);
    const meds = region(M.medicines.heading);
    expect(meds.textContent).toContain(H3);
    click(meds, M.buttons.discard_aside);
    expect(await finishFromC(api)).toBe(1);
  });
});

// Decision 45 (TI-W10-30): a known refusal holds finishing whichever screen heard it. Heard by the screen
// that sent it, its own sentence stays on the unit, as the one alert there, and the unit is decided again
// or the correction dismissed before the review can finish.
describe('a known refusal heard by the screen that sent it', () => {
  async function rejectBRefusedHere(): Promise<{ api: FakeApi; view: ReviewView }> {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: { ok: false, error: 'stale' } });
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));    // the one read after the refusal
    await settle();
    return { api, view };
  }

  it('B rejected and refused while it is shown: C stays held until the correction is dismissed', async () => {
    const { api } = await rejectBRefusedHere();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_b);
    const alerts = within(region(TITLES.part_b)).getAllByRole('alert');
    expect(alerts).toHaveLength(1);                                     // its own sentence, not H4 beside it
    expect(alerts[0].textContent).not.toContain(H4);
    click(region(TITLES.part_b), M.buttons.discard_aside);
    expect(await finishFromC(api)).toBe(1);
  });

  it('the same, until B is decided again', async () => {
    const { api, view } = await rejectBRefusedHere();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_b);
    api.onPostReview = () => ({ status: 201, body: { ...structuredClone(view), review_rev: view.review_rev + 1 } });
    fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(await finishFromC(api)).toBe(1);
  });
});

// Decision 45 (TI-W10-31): finding 1's two open items. H5 says, beside a held final control, which other unit
// must be decided again; the advice's decisions with nothing typed are decided again too, with H6 under it.
describe('the units to decide again are named, and the advice is one of them', () => {
  /** Reject the safety-net advice (nothing typed), and hold its answer until the test gives it. */
  async function rejectAdviceUnanswered(): Promise<{ api: FakeApi; view: ReviewView; answer: (reply: Reply) => Promise<void> }> {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const held = deferred();
    api.onPostReview = () => held.promise;
    click(region(M.advice.heading), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: 'select_safety_net', action: 'reject' });
    api.onPostReview = () => ({ status: 201, body: view });
    return { api, view, answer: async (reply) => act(async () => held.resolve(reply)) };
  }

  it.each([
    ['the medicines list', removeMedicineUnanswered],
    ['the safety-net advice', rejectAdviceUnanswered],
    ['the GP letter', rejectBUnanswered],
  ])('H5 names %s on C\u2019s held controls after its decision was refused', async (name, start) => {
    const { api, answer } = await start();
    await leaveAndReturn();
    await answer({ status: 409, body: { ok: false, error: 'stale' } });
    await settle();
    expect(await finishFromC(api)).toBe(0);
    expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H5(name));
  });

  it('a refused rejection of the advice: H6 under it, and finishing held until the correction is dismissed', async () => {
    const { api, answer } = await rejectAdviceUnanswered();
    await leaveAndReturn();
    await answer({ status: 409, body: { ok: false, error: 'stale' } });
    await settle();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_a);
    const advice = region(M.advice.heading);
    expect(advice.textContent).toContain(H6);
    click(advice, M.buttons.discard_aside);
    expect(await finishFromC(api)).toBe(1);
  });

  it('the same, until the advice is decided again', async () => {
    const { api, view, answer } = await rejectAdviceUnanswered();
    await leaveAndReturn();
    await answer({ status: 409, body: { ok: false, error: 'stale' } });
    await settle();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_a);
    api.onPostReview = () => ({ status: 201, body: { ...structuredClone(view), review_rev: view.review_rev + 1 } });
    const advice = region(M.advice.heading);
    fireEvent.click(within(advice).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice, M.buttons.confirm_advice);
    await waitFor(() => expect(api.posts()).toHaveLength(2));         // the refused rejection, then this
    await settle();
    expect(await finishFromC(api)).toBe(1);
  });

  it('an unclear outcome for the advice, then a newer view: H6, and finishing held until dismissed', async () => {
    const { api, view, answer } = await rejectAdviceUnanswered();
    await leaveAndReturn();
    await answer('network');
    await settle();
    expect(await finishFromC(api)).toBe(0);
    api.views[view.job_id] = { ...structuredClone(view), review_rev: view.review_rev + 1 };
    const h2 = screen.getAllByRole('alert').find((a) => a.textContent?.includes(H2)) as HTMLElement;
    fireEvent.click(within(h2).getByRole('button', { name: M.buttons.try_again }));
    await settle();
    expect(await finishFromC(api)).toBe(0);
    await openTab(TITLES.part_a);
    const advice = region(M.advice.heading);
    expect(advice.textContent).toContain(H6);
    click(advice, M.buttons.discard_aside);
    expect(await finishFromC(api)).toBe(1);
  });
});
