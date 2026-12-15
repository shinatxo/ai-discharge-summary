import { fireEvent, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, openReview, openTab, viewOf } from '../test/harness';
import { M, fmt } from './text';
import { UNIT_5B } from './types';
import type { DocKey } from './types';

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

function expectHeld(doc: DocKey, message: string) {
  const area = controls(doc);
  expect(within(area).getByRole('alert').textContent).toContain(message);
  expect(tick(doc).checked).toBe(false);
  expect(tick(doc).disabled).toBe(true);
  for (const name of [M.buttons.confirm_document, M.buttons.reject]) {
    expect(button(area, name).disabled).toBe(true);
    click(area, name);
  }
}

describe('a final decision cannot silently discard another change', () => {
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
