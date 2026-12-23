import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, deferred, fixtures, openReview, openTab, viewOf } from '../test/harness';
import { M, fmt } from './text';
import { UNIT_5A, UNIT_5B } from './types';
import type { DocKey, StepKey } from './types';

const region = (name: string) => screen.getByRole('region', { name });
const medicines = () => region(M.medicines.heading);
const advice = () => region(M.advice.heading);
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const button = (area: HTMLElement, name: string) => within(area).getByRole('button', { name }) as HTMLButtonElement;
const tick = (doc: DocKey) => within(controls(doc)).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(button(area, name));
const change = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });

function editDocument(doc: DocKey) {
  click(controls(doc), M.buttons.edit_document);
  const box = within(region(TITLES[doc])).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
  const value = box.value + '\nSYNTHETIC-CORRECTION';
  change(box, value);
  return value;
}

function expectHeld(doc: DocKey, message?: string) {
  const area = controls(doc);
  if (message) expect(within(area).getByRole('alert').textContent).toContain(message);
  expect(tick(doc).checked).toBe(false);
  expect(tick(doc).disabled).toBe(true);
  for (const name of [M.buttons.confirm_document, M.buttons.reject]) {
    expect(button(area, name).disabled).toBe(true);
    click(area, name);
  }
}

async function displaceLetterEdit(step: StepKey) {
  const view = viewOf('two_documents_decided');
  const api = await openReview(view);
  await openTab(TITLES.part_b);
  click(controls('part_b'), M.buttons.edit_document);
  const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
  expect(box.value).toContain('1 week');
  const correction = box.value.replace('1 week', '2 days');
  change(box, correction);
  await openTab(TITLES.part_c);
  expectHeld('part_c', fmt(M.screen.pending_documents, { documents: 'the GP letter' }));

  // Rejecting a step closes the documents. Reconfirming it unchanged reopens them
  // with the earlier approved letter still in force.
  const rejected = structuredClone(view);
  rejected.review_rev = 5;
  rejected.documents_open = false;
  rejected.units[step].state = { action: 'rejected', seq: 2 };
  const reopened = structuredClone(view);
  reopened.review_rev = 6;
  reopened.units[step].state = { action: step === UNIT_5A ? 'edited' : 'accepted_unchanged', seq: 3 };
  api.onPostReview = (id, body) => {
    api.views[id] = body.action === 'reject' ? rejected : reopened;
    return { status: 201, body: api.views[id] };
  };
  await openTab(TITLES.part_a);
  const area = step === UNIT_5A ? medicines : advice;
  click(area(), M.buttons.reject);
  await screen.findByText(step === UNIT_5A ? M.screen.step_rejected_medicines : M.screen.step_rejected_advice);
  const attest = step === UNIT_5A ? M.screen.attest_medicines : M.screen.attest_advice;
  fireEvent.click(within(area()).getByRole('checkbox', { name: attest }));
  click(area(), step === UNIT_5A ? M.buttons.confirm_medicines : M.buttons.confirm_advice);
  await screen.findByRole('button', { name: M.buttons.confirm_document });
  await openTab(TITLES.part_c);
  expectHeld('part_c', fmt(M.screen.displaced_documents, { documents: 'the GP letter' }));
  expect(screen.queryByRole('button', { name: M.buttons.copy })).toBeNull();
  expect(api.posts().map((p) => p.body)).toEqual([
    expect.objectContaining({ unit: step, action: 'reject', review_rev: 4 }),
    expect.objectContaining({ unit: step, action: 'accept', review_rev: 5 }),
  ]);
  return { api, correction, reopened };
}

describe('a final decision cannot silently discard another change', () => {
  it.each(['lost', 'stale', 'unheard'])('a %s reply to the first GP correction holds release from C', async (outcome) => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.edit_document);
    const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
    const correction = box.value.replace('1 week', '2 days');
    expect(correction).not.toBe(box.value);
    change(box, correction);
    const first = deferred();
    api.onPostReview = () => {
      if (outcome === 'unheard') return first.promise;
      if (outcome === 'stale') return { status: 409, body: fixtures.refusals.stale };
      return 'network';
    };
    fireEvent.click(tick('part_b'));
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    if (outcome === 'unheard') {
      fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
      fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
      await screen.findByRole('tablist');
      await openTab(TITLES.part_b);
    }
    await screen.findByText(M.screen.unsent_unknown);
    expect(region(TITLES.part_b).querySelector('.unsent')?.textContent).toContain('2 days');
    await openTab(TITLES.part_c);
    expectHeld('part_c');
    expect(api.posts()).toHaveLength(1);
    // A fresh attestation on B, with both versions visible, resolves the uncertainty.
    await openTab(TITLES.part_b);
    const checked = structuredClone(view);
    checked.review_rev++;
    checked.units.part_b.state = { action: 'edited', seq: 2 };
    api.onPostReview = () => ({ status: 201, body: checked });
    fireEvent.click(tick('part_b'));
    click(controls('part_b'), M.buttons.confirm_document);
    await waitFor(() => expect(screen.queryByText(M.screen.unsent_unknown)).toBeNull());
    expect(api.posts()[1].body).toMatchObject({ unit: 'part_b', edit: { text: view.units.part_b.final_text } });
    await openTab(TITLES.part_c);
    if (outcome === 'unheard') {
      // Decision 47 (a): the first request keeps its own record until its own answer, so finishing stays held
      // (H1). Its answer then settles it; a refusal older than B's 201 marks nothing.
      expectHeld('part_c', M.screen.unanswered_waiting);
      await act(async () => first.resolve({ status: 409, body: fixtures.refusals.stale }));
      await openTab(TITLES.part_c);
    }
    expect(tick('part_c').disabled).toBe(false);
    expect(button(controls('part_c'), M.buttons.reject).disabled).toBe(false);
  });

  it('a lost correction to approved advice holds final actions until advice is checked again', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => 'network';
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), 'SYNTHETIC-ADVICE');
    fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice(), M.buttons.confirm_advice);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await screen.findByText(M.screen.unsent_unknown);
    await openTab(TITLES.part_c);
    // Its answer said nothing and the revision has not moved: held, with no sentence here; H2 says why above
    // (decision 48, R-C (1) and (4); until then the advice's set-aside text held it, as displaced_advice said).
    expectHeld('part_c');
    expect(within(controls('part_c')).queryByRole('alert')).toBeNull();
    expect(screen.getByText(M.screen.unanswered_unknown)).toBeTruthy();
    expect(api.posts()).toHaveLength(1);
    await openTab(TITLES.part_a);
    const checked = structuredClone(view);
    checked.review_rev++;
    checked.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 2 };
    api.onPostReview = () => ({ status: 201, body: checked });
    fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice(), M.buttons.confirm_advice);
    await waitFor(() => expect(screen.queryByText(M.screen.unsent_unknown)).toBeNull());
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
  });

  it('a lost replacement cannot weaken an automatic hold into ordinary recovery', async () => {
    const { api, correction } = await displaceLetterEdit(UNIT_5B);
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.edit_document);
    change(screen.getByRole('textbox', { name: TITLES.part_b }), correction);
    api.onPostReview = () => 'network';
    fireEvent.click(tick('part_b'));
    click(controls('part_b'), M.buttons.confirm_document);
    await screen.findByText(M.review.lost.unknown);
    expectHeld('part_b');
    expect(button(region(TITLES.part_b), M.buttons.discard_aside).disabled).toBe(false);
    await openTab(TITLES.part_c);
    expectHeld('part_c');
    expect(api.posts()).toHaveLength(3);
  });

  it('a GP edit displaced by 5a still holds both final actions on return until explicitly discarded', async () => {
    const { api } = await displaceLetterEdit(UNIT_5A);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_c);
    expectHeld('part_c');
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.unsent')?.textContent).toContain('2 days');
    // Reconfirming the older hand edit or just opening and closing its editor
    // must not silently acknowledge a correction.
    expectHeld('part_b');
    click(controls('part_b'), M.buttons.edit_document);
    expectHeld('part_b');
    click(controls('part_b'), M.buttons.close_editor);
    expectHeld('part_b');
    click(region(TITLES.part_b), M.buttons.discard_aside);
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
    expect(button(controls('part_c'), M.buttons.reject).disabled).toBe(false);
    expect(api.posts()).toHaveLength(2);
  });

  it('a refreshed view cannot quietly clear a correction to advice on a different unit', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), 'SYNTHETIC-ADVICE');
    api.onPostReview = () => 'network';
    fireEvent.click(within(medicines()).getByRole('checkbox', { name: M.screen.attest_medicines }));
    click(medicines(), M.buttons.confirm_medicines);
    await screen.findByRole('button', { name: M.buttons.discard_aside });
    await openTab(TITLES.part_c);
    expectHeld('part_c', M.screen.displaced_advice);
    await openTab(TITLES.part_a);
    expect(button(advice(), M.buttons.reject).disabled).toBe(true);
    click(advice(), M.buttons.discard_aside);
    // Codex round 1 on PR #34, finding 1: the medicines decision itself was answered with nothing, so finishing
    // stays held until Try again shows a newer version of the review: H2 above, no sentence here (R-C (4)).
    await openTab(TITLES.part_c);
    expectHeld('part_c');
    expect(within(controls('part_c')).queryByRole('alert')).toBeNull();
    const newer = structuredClone(view);
    newer.review_rev = 5;
    api.views[view.job_id] = newer;
    fireEvent.click(screen.getByRole('button', { name: M.buttons.try_again }));
    // The newer view settles it and marks the list, accept or not (decision 48, R-B): H5 until it is dismissed.
    await waitFor(() => expect(within(controls('part_c')).getByRole('alert').textContent)
      .toContain(fmt(M.screen.redecide_elsewhere, { units: 'the medicines list' })));
    expectHeld('part_c');
    await openTab(TITLES.part_a);
    click(medicines(), M.buttons.discard_aside);
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
    expect(api.posts()).toHaveLength(1);
  });

  it('a GP edit displaced by 5b can be reviewed and saved before finalising', async () => {
    const { api, correction, reopened } = await displaceLetterEdit(UNIT_5B);
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.unsent')?.textContent).toContain('2 days');
    click(controls('part_b'), M.buttons.edit_document);
    change(screen.getByRole('textbox', { name: TITLES.part_b }), correction);
    const saved = structuredClone(reopened);
    saved.review_rev = 7;
    saved.units.part_b.final_text = correction;
    saved.units.part_b.state = { action: 'edited', seq: 2 };
    api.onPostReview = () => ({ status: 201, body: saved });
    fireEvent.click(tick('part_b'));
    click(controls('part_b'), M.buttons.confirm_document);
    await screen.findByRole('button', { name: M.buttons.edit_document });
    expect(api.posts()[2].body).toMatchObject({ unit: 'part_b', action: 'edit', edit: { text: correction }, review_rev: 6 });
    expect(region(TITLES.part_b).querySelector('.unsent')).toBeNull();
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
    expect(button(controls('part_c'), M.buttons.reject).disabled).toBe(false);
  });

  it('a removal holds both actions on another tab until explicitly discarded', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: { ...viewOf('finalised_mixed'), job_id: view.job_id } });
    click(medicines(), M.buttons.edit_medicines);
    fireEvent.click(within(medicines()).getAllByRole('button', { name: M.buttons.remove_entry })[0]);
    await openTab(TITLES.part_c);
    expectHeld('part_c', M.screen.pending_medicines);
    expect(api.posts()).toHaveLength(0);
    await openTab(TITLES.part_a);
    click(medicines(), M.buttons.discard_changes);
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
    click(controls('part_c'), M.buttons.reject);
    await screen.findByText(M.screen.complete);
    expect(api.posts().map((p) => p.body)).toEqual([expect.objectContaining({ unit: 'part_c', action: 'reject' })]);
  });

  it('advice can be submitted from its own step while final actions wait', async () => {
    const view = viewOf('before_step_edit');
    const api = await openReview(view);
    const after = viewOf('after_step_edit');
    api.onPostReview = () => ({ status: 201, body: { ...after, job_id: view.job_id } });
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), after.units[UNIT_5B].advice_text);
    await openTab(TITLES.part_c);
    expectHeld('part_c', M.screen.pending_advice);
    expect(api.posts()).toHaveLength(0);
    await openTab(TITLES.part_a);
    fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice(), M.buttons.confirm_advice);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await screen.findByText(M.screen.reset_notice);
    expect(api.posts().map((p) => p.body)).toEqual([expect.objectContaining({ unit: UNIT_5B, action: 'edit' })]);
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
  });

  it('names every other edited document until each is explicitly closed', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    editDocument('part_a');
    await openTab(TITLES.part_b);
    editDocument('part_b');
    await openTab(TITLES.part_c);
    expectHeld('part_c', fmt(M.screen.pending_documents, { documents: 'the discharge summary and the GP letter' }));
    await openTab(TITLES.part_a);
    click(controls('part_a'), M.buttons.close_editor);
    await openTab(TITLES.part_c);
    expectHeld('part_c', fmt(M.screen.pending_documents, { documents: 'the GP letter' }));
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.close_editor);
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(false);
    expect(api.posts()).toHaveLength(0);
  });

  it.each([false, true])('a step change clears the last document tick even after undo, document editor open = %s', async (editing) => {
    const view = viewOf('two_documents_decided');
    view.units.part_a.state = null;
    view.units.part_a.final_text = null;
    view.units.part_c.state = { action: 'rejected', seq: 1 };
    const api = await openReview(view);
    if (editing) editDocument('part_a');
    fireEvent.click(tick('part_a'));
    click(medicines(), M.buttons.edit_medicines);
    click(advice(), M.buttons.edit_advice);
    expect(tick('part_a').checked).toBe(true);
    const dose = within(medicines()).getAllByLabelText(M.medicines.fields.dose)[0] as HTMLInputElement;
    const original = dose.value;
    change(dose, 'SYNTHETIC-CHANGE');
    expectHeld('part_a', M.screen.pending_medicines);
    change(dose, ' ' + original + ' ');
    expect(tick('part_a').disabled).toBe(false);
    expect(tick('part_a').checked).toBe(false);
    fireEvent.click(tick('part_a'));
    change(within(advice()).getByLabelText(M.advice.box_label), 'SYNTHETIC-ADVICE');
    expectHeld('part_a', M.screen.pending_advice);
    click(advice(), M.buttons.close_editor);
    expect(tick('part_a').checked).toBe(false);
    expect(tick('part_a').disabled).toBe(false);
    expect(api.posts()).toHaveLength(0);
  });

  it('clean editors and changes the steps normalise away do not block a final document edit', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    click(controls('part_a'), M.buttons.edit_document);
    click(medicines(), M.buttons.edit_medicines);
    click(medicines(), M.buttons.add_entry);
    const rows = within(medicines()).getAllByRole('button', { name: M.buttons.remove_entry });
    fireEvent.click(rows[rows.length - 1]);
    click(advice(), M.buttons.edit_advice);
    change(within(advice()).getByLabelText(M.advice.box_label), view.units[UNIT_5B].advice_text + ' ');
    await openTab(TITLES.part_c);
    const text = editDocument('part_c');
    const result = viewOf('finalised_mixed');
    result.units.part_c.state = { action: 'edited', seq: 1 };
    result.units.part_c.final_text = text;
    result.units.part_c.can_release = true;
    api.onPostReview = () => ({ status: 201, body: { ...result, job_id: view.job_id } });
    fireEvent.click(tick('part_c'));
    click(controls('part_c'), M.buttons.confirm_document);
    await screen.findByText(M.screen.complete);
    expect(api.posts()).toHaveLength(1);
    expect(api.posts()[0].body).toMatchObject({ unit: 'part_c', action: 'edit', edit: { text } });
  });

  it('Reject applies to the current document including its own open edit', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: { ...viewOf('finalised_mixed'), job_id: view.job_id } });
    await openTab(TITLES.part_c);
    editDocument('part_c');
    click(controls('part_c'), M.buttons.reject);
    await screen.findByText(M.screen.complete);
    expect(api.posts()).toHaveLength(1);
    expect(api.posts()[0].body).toMatchObject({ unit: 'part_c', action: 'reject' });
    expect(api.posts()[0].body).not.toHaveProperty('edit');
  });

  it('rejecting all three documents releases nothing and keeps the other edit open', async () => {
    const view = viewOf('two_rejected');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: { ...viewOf('all_rejected'), job_id: view.job_id } });
    const typed = editDocument('part_a');
    await openTab(TITLES.part_c);
    expect(tick('part_c').disabled).toBe(true);
    click(controls('part_c'), M.buttons.reject);
    await screen.findByText(M.screen.all_rejected);
    expect(tick('part_c').disabled).toBe(true);
    await openTab(TITLES.part_a);
    expect((screen.getByRole('textbox', { name: TITLES.part_a }) as HTMLTextAreaElement).value).toBe(typed);
    expect(tick('part_a').disabled).toBe(false);
  });
});

// Codex round 1 on PR #34, finding 7. CLASS: the screen asks "is this a change?" of typed text by comparing
// it to the letter with what its editor opened, while the server releases a document as it would print it:
// PART C without its draft banner, and the end cut to one line break. So the old letter with space or
// line breaks added counted here as a replacement of a displaced correction, and the server kept the old
// text. Each such tail is no change here, as there. A real change still replaces (the 5b test above).
describe('Codex round 1 on PR #34, finding 7: what the server would release is what is compared', () => {
  it.each([['a final line break', '\n'], ['spaces and a line break', '  \n'], ['two line breaks', '\n\n'], ['a tab', '\t']])(
    'a GP correction displaced by 5a is not replaced by the old letter with %s added', async (_name, tail) => {
      const { api } = await displaceLetterEdit(UNIT_5A);
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.edit_document);
      const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
      change(box, box.value + tail);
      expectHeld('part_b');
      await openTab(TITLES.part_c);
      expectHeld('part_c');
      expect(api.posts()).toHaveLength(2);
    });
});
