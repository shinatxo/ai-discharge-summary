import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, deferred, fixtures, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi, Reply } from '../test/harness';
import { LIMIT_VARS, M, fmt } from './text';
import { UNIT_5A } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex re-check 2 on PR #34 (at f26903b), the screen's findings, each reproduced before its fix (decision 52; the
 * plan approved in decision 58). Every test starts from an invented generation in the fixtures; every typed value
 * is invented.
 */

const H2 = M.screen.unanswered_unknown;
const STALE = { status: 409, body: { ok: false, error: 'stale' } };

const region = (name: string) => screen.getByRole('region', { name });
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const button = (area: HTMLElement, name: string) => within(area).getByRole('button', { name }) as HTMLButtonElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(button(area, name));
const change = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const alertsWith = (text: string) => screen.queryAllByRole('alert').filter((a) => a.textContent?.includes(text));
const meds = () => region(M.medicines.heading);
const advice = () => region(M.advice.heading);

/** The advice confirmed unchanged and answered with nothing: H2 shows, and nothing could finish. */
async function adviceAnsweredWithNothing(api: FakeApi): Promise<void> {
  const before = api.posts().length;
  api.onPostReview = () => 'network';
  fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
  click(advice(), M.buttons.confirm_advice);
  await waitFor(() => expect(api.posts()).toHaveLength(before + 1));
  await settle();
}

/** A medicines change while the GP letter is hand-edited: the lost-edits dialog opens and waits. */
async function openTheLostEditsDialog(): Promise<void> {
  await openTab(TITLES.part_a);
  click(meds(), M.buttons.edit_medicines);
  change(within(meds()).getAllByRole('textbox', { name: M.medicines.fields.dose })[0], 'SYNTHETIC-DOSE 2mg');
  fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
  click(meds(), M.buttons.confirm_medicines);
  await screen.findByRole('alertdialog');
}

/** Every control on the page that is not the dialog's own, and not one that leaves the screen (the generation
 *  list, Start another generation, Sign out). */
function controlsOutsideTheDialog(): HTMLElement[] {
  const dialog = screen.getByRole('alertdialog');
  const nav = screen.getByRole('navigation');
  return ([...document.querySelectorAll('button, input, textarea, select')] as HTMLElement[])
    .filter((el) => !dialog.contains(el) && !nav.contains(el))
    .filter((el) => el.textContent !== M.buttons.another && el.textContent !== 'Sign out');
}
const enabled = (els: HTMLElement[]) => els.filter((el) => !(el as HTMLButtonElement).disabled)
  .map((el) => `${el.tagName.toLowerCase()} ${el.getAttribute('aria-label') ?? el.textContent ?? ''}`.slice(0, 80));

// ---- (iii) finding 7 -----------------------------------------------------------------------------------------------
// CLASS: a control outside the lost-edits dialog that can send, read or change the review's state while the dialog
// holds the screen (round 1 finding 4's class: nothing changes between a decision being built and being sent).

describe('re-check 2, finding 7: nothing outside the lost-edits dialog acts while it is open', () => {
  it('H2\u2019s Try again is disabled while the dialog waits: no read is sent, and the waiting change is still sent', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    await adviceAnsweredWithNothing(api);
    expect(alertsWith(H2)).toHaveLength(1);
    await openTheLostEditsDialog();
    const tryAgain = button(alertsWith(H2)[0], M.buttons.try_again);
    expect(tryAgain.disabled).toBe(true);
    const reads = api.gets().length;
    fireEvent.click(tryAgain);
    await settle();
    expect(api.gets()).toHaveLength(reads);
    expect(screen.getByRole('alertdialog')).toBeTruthy();
    const posts = api.posts().length;
    api.onPostReview = () => STALE;
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(posts + 1));
  });

  it.each([
    ['H2 shown', 'h2'],
    ['the advice marked (refused 409), its Dismiss offered', 'mark'],
    ['PART A\u2019s correction set aside by a refusal, its Dismiss offered', 'aside'],
    ['PART A\u2019s editor open with typed text', 'editor'],
  ] as const)('with %s, every control outside the dialog is disabled while it is open', async (_name, state) => {
    const api = await openReview(viewOf('two_documents_decided'));
    if (state === 'h2') await adviceAnsweredWithNothing(api);
    if (state === 'editor' || state === 'aside') {
      click(controls('part_a'), M.buttons.edit_document);
      const box = screen.getByRole('textbox', { name: TITLES.part_a }) as HTMLTextAreaElement;
      change(box, `${box.value}\nSYNTHETIC-PART-A-CORRECTION`);
    }
    if (state === 'mark' || state === 'aside') {
      api.onPostReview = () => STALE;
      fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
      click(advice(), M.buttons.confirm_advice);
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      await settle();
      expect(within(advice()).getAllByRole('button', { name: M.buttons.discard_aside }).length).toBeGreaterThan(0);
    }
    if (state === 'aside') {
      expect(within(region(TITLES.part_a)).getAllByRole('button', { name: M.buttons.discard_aside }).length).toBeGreaterThan(0);
    }
    await openTheLostEditsDialog();
    expect(enabled(controlsOutsideTheDialog())).toEqual([]);
  });
});

// ---- (i) findings 1 and 2 -----------------------------------------------------------------------------------------
// CLASS: a stored sentence that describes one view (the list or the text as it was sent, or "the screen (now) shows
// what is recorded") is shown while the screen shows another view.

const H3 = M.medicines.redecide;
const H4 = M.screen.redecide_document;
const H6 = M.advice.redecide;
const BY = M.review.by_status;
const doseInEntry1 = fmt(M.review.edit_invalid.entry_field, { ...LIMIT_VARS, field: M.medicines.fields.dose, n: 1 });

/** The view another tab leaves: the medicines list confirmed again there (the same list, a new decision). */
function listReconfirmedElsewhere(view: ReviewView): ReviewView {
  const next = structuredClone(view);
  next.review_rev = view.review_rev + 1;
  next.units[UNIT_5A].state = { action: 'edited', seq: 2 };
  return next;
}
const tryAgainInH2 = async () => {
  fireEvent.click(button(alertsWith(H2)[0], M.buttons.try_again));
  await settle();
};
const textOf = (name: string) => region(name).textContent ?? '';

describe('re-check 2, finding 1: a refusal that names entries or a text does not outlive its view', () => {
  it('Codex\u2019s steps: entry 1 removed, a bad dose on the new entry 1 refused 422; the list confirmed again elsewhere, Try again: the sentence goes, H3 stays', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await adviceAnsweredWithNothing(api);
    api.onPostReview = () => ({ status: 422, body: { ok: false, error: 'edit_invalid', detail: { entry: 0, field: 'dose' } } });
    click(meds(), M.buttons.edit_medicines);
    fireEvent.click(within(meds()).getAllByRole('button', { name: M.buttons.remove_entry })[0]);
    change(within(meds()).getAllByRole('textbox', { name: M.medicines.fields.dose })[0], 'SYNTHETIC [2] mg');
    fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
    click(meds(), M.buttons.confirm_medicines);
    fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(textOf(M.medicines.heading)).toContain(doseInEntry1);       // true of the list as it was sent: ramipril
    api.views[view.job_id] = listReconfirmedElsewhere(view);
    await tryAgainInH2();
    expect(within(meds()).getAllByRole('listitem')[0].textContent).toContain('amoxicillin');   // entry 1 again
    expect(textOf(M.medicines.heading)).not.toContain(doseInEntry1);
    expect(textOf(M.medicines.heading)).toContain(H3);
  });

  it('"1 entry is still marked" goes when Try again shows the review again at the same revision (the ticks reset); H3 stays', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    await adviceAnsweredWithNothing(api);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_one });
    fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
    click(meds(), M.buttons.confirm_medicines);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(textOf(M.medicines.heading)).toContain('1 entry is still marked');
    await tryAgainInH2();
    expect(textOf(M.medicines.heading)).not.toContain('1 entry is still marked');
    expect(textOf(M.medicines.heading)).toContain(H3);
  });

  it.each([
    ['413', { status: 413, body: fixtures.refusals.payload_too_large }, BY['413'].payload_too_large.text],
    ['422 text', { status: 422, body: fixtures.refusals.edit_invalid_text }, fmt(M.review.edit_invalid.text, LIMIT_VARS)],
  ] as const)('a GP letter edit refused %s, then a newer view: the sentence goes, H4 stays', async (_name, reply, said) => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await adviceAnsweredWithNothing(api);
    api.onPostReview = () => reply as Reply;
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.edit_document);
    const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
    change(box, `${box.value}\nSYNTHETIC-GP-CORRECTION`);
    fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(textOf(TITLES.part_b)).toContain(said);
    api.views[view.job_id] = listReconfirmedElsewhere(view);
    await tryAgainInH2();
    expect(textOf(TITLES.part_b)).not.toContain(said);
    expect(textOf(TITLES.part_b)).toContain(H4);
  });

  it('the advice refused 422, then a newer view: the sentence goes, H6 stays', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => 'network';
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    await openTab(TITLES.part_a);
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_advice });
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), 'Return if the SYNTHETIC cough gets worse.');
    fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice(), M.buttons.confirm_advice);
    fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));   // the GP letter is hand-edited
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    const said = fmt(M.review.edit_invalid.advice, LIMIT_VARS);
    expect(textOf(M.advice.heading)).toContain(said);
    api.views[view.job_id] = listReconfirmedElsewhere(view);
    await tryAgainInH2();
    expect(textOf(M.advice.heading)).not.toContain(said);
    expect(textOf(M.advice.heading)).toContain(H6);
  });

  it('unit_order (decision 58, ruling 1) belongs to its view: a GP letter rejection refused, then Try again: it goes, H4 stays', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    await adviceAnsweredWithNothing(api);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.unit_order });
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(textOf(TITLES.part_b)).toContain(BY['409'].unit_order.text);
    await tryAgainInH2();
    expect(textOf(TITLES.part_b)).not.toContain(BY['409'].unit_order.text);
    expect(textOf(TITLES.part_b)).toContain(H4);
  });

  it('partner: a sentence about the request only stays through a newer view', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await adviceAnsweredWithNothing(api);
    api.onPostReview = () => ({ status: 422, body: { ok: false, error: 'render_failed' } });
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.edit_document);
    const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
    change(box, `${box.value}\nSYNTHETIC-GP-CORRECTION`);
    fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    const said = BY['422'].render_failed.text;
    expect(textOf(TITLES.part_b)).toContain(said);
    api.views[view.job_id] = listReconfirmedElsewhere(view);
    await tryAgainInH2();
    expect(textOf(TITLES.part_b)).toContain(said);
  });

  it('partner: a content sentence stays while the view is the same (another document shown and back)', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    api.onPostReview = () => ({ status: 413, body: fixtures.refusals.payload_too_large });
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.edit_document);
    const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
    change(box, `${box.value}\nSYNTHETIC-GP-CORRECTION`);
    fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    await openTab(TITLES.part_a);
    await openTab(TITLES.part_b);
    expect(textOf(TITLES.part_b)).toContain(BY['413'].payload_too_large.text);
  });
});

describe('re-check 2, finding 2: "the screen shows what is recorded" waits for the view it describes', () => {
  it.each([
    ['409 stale', STALE as Reply, BY['409'].stale.text],
    ['409 review_record_exists', { status: 409, body: { ok: false, error: 'review_record_exists' } } as Reply, BY['409'].review_record_exists.text],
    ['no answer', 'network' as Reply, M.review.lost.unknown],
    ['a 500', { status: 500, body: { ok: false, error: 'review_error' } } as Reply, M.review.failed.unknown],
  ])('the GP letter rejected and answered %s: nothing says so while the read is unanswered; its view brings the sentence', async (_name, reply, said) => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_b);
    api.onPostReview = () => reply;
    const read = deferred();
    api.onGetReview = () => read.promise;
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(document.body.textContent).not.toContain(said);
    await act(async () => read.resolve({ status: 200, body: listReconfirmedElsewhere(view) }));
    await settle();
    expect(textOf(TITLES.part_b)).toContain(said);
  });

  it('a 409 stale whose read brings an older view (ignored): the sentence is not shown; H4 is', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_b);
    api.onPostReview = () => STALE;
    const older = { ...viewOf('one_document_decided'), job_id: view.job_id };
    api.onGetReview = () => ({ status: 200, body: older });
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(document.body.textContent).not.toContain(BY['409'].stale.text);
    expect(textOf(TITLES.part_b)).toContain(H4);
  });
});

// ---- (ii) finding 3 -------------------------------------------------------------------------------------------------
// CLASS: one correction on a unit held by two records that are resolved apart (the displaced flag on its set-aside
// text, and the unit's mark), or settled differently by which screen hears its answer.

const DISPLACED = M.screen.displaced_text;
const CORRECTION = 'SYNTHETIC-GP-CORRECTION';
const alertsIn = (area: HTMLElement) => within(area).queryAllByRole('alert').map((a) => (a.querySelector('p') ?? a).textContent ?? '');
const dismissals = (area: HTMLElement) => within(area).queryAllByRole('button', { name: M.buttons.discard_aside });
const leave = () => fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
const comeBack = async () => {
  fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
  await screen.findByRole('tablist');
  await settle();
};
function step(view: ReviewView, change: (v: ReviewView) => void): ReviewView {
  const next = structuredClone(view);
  next.review_rev = view.review_rev + 1;
  change(next);
  return next;
}
const ADVICE = 'select_safety_net' as const;

/** Codex's path: B's correction typed and left open; 5b rejected (B's editor closes: displaced) and confirmed again;
 *  B's editor opened again and the same correction typed. Returns the views, the editor's text and the API. */
async function displacedCorrectionRetyped() {
  const base = viewOf('two_documents_decided');
  const api = await openReview(base);
  await openTab(TITLES.part_b);
  click(controls('part_b'), M.buttons.edit_document);
  const first = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
  change(first, `${first.value}\n${CORRECTION}`);
  await openTab(TITLES.part_a);
  const rejected = step(base, (v) => { v.units[ADVICE].state = { action: 'rejected', seq: 2 }; v.documents_open = false; });
  const again = step(rejected, (v) => { v.units[ADVICE].state = { action: 'accepted_unchanged', seq: 3 }; v.documents_open = true; });
  api.onPostReview = () => ({ status: 201, body: rejected });
  click(advice(), M.buttons.reject);
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  await settle();
  api.onPostReview = () => ({ status: 201, body: again });
  fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
  click(advice(), M.buttons.confirm_advice);
  await waitFor(() => expect(api.posts()).toHaveLength(2));
  await settle();
  await openTab(TITLES.part_b);
  expect(alertsIn(region(TITLES.part_b))).toEqual([DISPLACED]);           // the correction, displaced
  click(controls('part_b'), M.buttons.edit_document);
  const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
  change(box, `${box.value}\n${CORRECTION}`);
  fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
  return { api, base, again, typed: box.value };
}
async function finishFromC(api: FakeApi): Promise<number> {
  await openTab(TITLES.part_c);
  const before = api.posts().length;
  api.onPostReview = () => new Promise(() => undefined);
  const tick = within(controls('part_c')).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
  if (!tick.disabled) fireEvent.click(tick);
  const confirm = button(controls('part_c'), M.buttons.confirm_document);
  if (!confirm.disabled) fireEvent.click(confirm);
  await settle();
  return api.posts().length - before;
}

describe('re-check 2, finding 3: one correction carries one hold, with one alert and one Dismiss', () => {
  it('Codex\u2019s path, resubmitted and refused 409 stale: the refusal\u2019s own sentence is the one alert; one Dismiss frees C', async () => {
    const { api, again } = await displacedCorrectionRetyped();
    api.onPostReview = () => STALE;
    api.views[again.job_id] = listReconfirmedElsewhere(again);
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(3));
    await settle();
    const b = region(TITLES.part_b);
    expect(alertsIn(b)).toEqual([BY['409'].stale.text]);                    // decision 58, ruling 2: no displaced_text
    expect(dismissals(b)).toHaveLength(1);
    fireEvent.click(dismissals(b)[0]);
    await settle();
    expect(dismissals(region(TITLES.part_b))).toHaveLength(0);
    expect(alertsIn(region(TITLES.part_b))).not.toContain(DISPLACED);
    expect(await finishFromC(api)).toBe(1);
  });

  it('the same answered with nothing and passed by a newer view: displaced_text is the one alert about it, never H4; one Dismiss', async () => {
    const { api, again } = await displacedCorrectionRetyped();
    api.onPostReview = () => 'network';
    api.views[again.job_id] = listReconfirmedElsewhere(again);
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(3));
    await settle();
    const b = region(TITLES.part_b);
    expect(alertsIn(b)).toEqual([DISPLACED, M.review.lost.unknown]);
    expect(dismissals(b)).toHaveLength(1);
    fireEvent.click(dismissals(b)[0]);
    await settle();
    expect(dismissals(region(TITLES.part_b))).toHaveLength(0);
    expect(await finishFromC(api)).toBe(1);
  });

  it('partner: with both holds, an unchanged resubmission is still held until the Dismiss', async () => {
    const { api, again } = await displacedCorrectionRetyped();
    api.onPostReview = () => STALE;
    api.views[again.job_id] = listReconfirmedElsewhere(again);
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(3));
    await settle();
    click(controls('part_b'), M.buttons.edit_document);
    fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
    expect(button(controls('part_b'), M.buttons.confirm_document).disabled).toBe(true);
  });

  it('the safety-net advice: a displaced correction resubmitted and refused shows one alert and one Dismiss', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), 'Return if the SYNTHETIC cough gets worse.');
    api.onPostReview = () => STALE;
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);                            // refused: every open editor is set aside
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    await openTab(TITLES.part_a);
    expect(alertsIn(advice())).toEqual([DISPLACED]);
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), 'Return if the SYNTHETIC cough gets worse.');
    fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice(), M.buttons.confirm_advice);
    fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(alertsIn(advice())).toEqual([BY['409'].stale.text]);
    expect(dismissals(advice())).toHaveLength(1);
  });
});

describe('re-check 2, finding 3 (the case Codex left aside): a 201 heard after leaving settles the correction it saved', () => {
  it('left before the answer, returned after it: the saved correction is not held again', async () => {
    const { api, again, typed } = await displacedCorrectionRetyped();
    const answer = deferred();
    api.onPostReview = () => answer.promise;
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(3));
    leave();
    await settle();
    const saved = step(again, (v) => { v.units.part_b.state = { action: 'edited', seq: 2 }; v.units.part_b.final_text = typed; });
    api.views[again.job_id] = saved;
    await act(async () => answer.resolve({ status: 201, body: saved }));
    await settle();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(alertsIn(region(TITLES.part_b))).not.toContain(DISPLACED);
    expect(dismissals(region(TITLES.part_b))).toHaveLength(0);
    expect(await finishFromC(api)).toBe(1);
  });

  it('returned before the answer: the text stays aside until a view at the 201\u2019s revision is shown, then it goes', async () => {
    const { api, again, typed } = await displacedCorrectionRetyped();
    const answer = deferred();
    api.onPostReview = () => answer.promise;
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(3));
    leave();
    await settle();
    await comeBack();                                                          // reads the view before the 201
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.unsent pre')?.textContent).toBe(typed);   // kept: not yet shown saved
    const saved = step(again, (v) => { v.units.part_b.state = { action: 'edited', seq: 2 }; v.units.part_b.final_text = typed; });
    api.views[again.job_id] = saved;
    await act(async () => answer.resolve({ status: 201, body: saved }));
    await settle();
    leave();
    await settle();
    await comeBack();
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.unsent')).toBeNull();
    expect(await finishFromC(api)).toBe(1);
  });
});
