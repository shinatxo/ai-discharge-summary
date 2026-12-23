import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { TITLES, deferred, openReview, openTab, viewOf } from '../test/harness';
import { M, warningHeading } from './text';
import { UNIT_5A, UNIT_5B } from './types';

const region = (name: string) => screen.getByRole('region', { name });
const meds = () => region(M.medicines.heading);
const advice = () => region(M.advice.heading);
const button = (area: HTMLElement, name: string) => within(area).getByRole('button', { name }) as HTMLButtonElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(button(area, name));
const change = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
const tick = (area: HTMLElement, name: string) => fireEvent.click(within(area).getByRole('checkbox', { name }));
const row = (i: number) => meds().querySelectorAll<HTMLElement>('li.entry')[i];

it('describes cleared advice as a review decision without attributing it to the notes', async () => {
  const v = viewOf('part_c_blocked');
  Object.assign(v.units[UNIT_5B], { edited: true, advice_text: '', state: { action: 'edited', seq: 1 } });
  await openReview(v);
  expect(advice().textContent).toContain(M.advice.cleared);
  expect(advice().textContent).not.toContain(M.advice.empty);
});

it('warns about the whole saved edit when the comparison is too large, and allows cancellation', async () => {
  const v = viewOf('before_step_edit');
  v.units.part_b.final_text = v.units.part_b.text + 'extra\n'.repeat(600);
  const api = await openReview(v);
  click(advice(), M.buttons.edit_advice);
  change(within(advice()).getByRole('textbox'), 'New advice');
  tick(advice(), M.screen.attest_advice);
  click(advice(), M.buttons.confirm_advice);
  const dialog = screen.getByRole('alertdialog');
  expect(dialog.textContent).toContain(M.screen.lost_too_large);
  expect(dialog.querySelector('ins,del')).toBeNull();
  click(dialog, M.buttons.lost_cancel);
  expect(api.posts()).toHaveLength(0);
  expect(screen.queryByRole('alertdialog')).toBeNull();
});

it('restores a confirm tick for exactly the values the server marked, skipping removed rows', async () => {
  const v = viewOf('steps_decided');
  const entry = v.units[UNIT_5A].entries[1];
  Object.assign(entry, { clinician: 'edited', dose: '1 mg', marks: [], not_typable_fields: [] });
  const api = await openReview(v);
  const first = deferred();
  api.onPostReview = () => first.promise;
  click(meds(), M.buttons.edit_medicines);
  click(row(0), M.buttons.remove_entry);
  const dose = () => within(row(1)).getByLabelText(M.medicines.fields.dose);
  change(dose(), '2.5 mg');
  tick(meds(), M.screen.attest_medicines);
  click(meds(), M.buttons.confirm_medicines);
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  const tab = screen.getByRole('tab', { name: TITLES.part_b }) as HTMLButtonElement;
  expect(tab.disabled).toBe(true);
  fireEvent.click(tab);
  first.resolve({ status: 409, body: { ok: false, error: 'marks_unresolved', detail: { entries: [0] } } });
  await screen.findByText(M.medicines.restored);
  expect(tab.disabled).toBe(false);
  tick(row(1), M.medicines.confirm_tick);
  tick(meds(), M.screen.attest_medicines);
  click(meds(), M.buttons.confirm_medicines);
  await waitFor(() => expect(api.posts()).toHaveLength(2));
  expect(api.posts()[1].body).toMatchObject({ edit: { entries: expect.arrayContaining([
    expect.objectContaining({ entry_id: entry.entry_id, dose: '2.5 mg', confirmed: true }),
  ]) } });
  change(dose(), '1.5 mg');
  expect(within(row(1)).queryByRole('checkbox')).toBeNull();
});

it('caps active medicines including restorations, but allows replacement at the limit', async () => {
  const v = viewOf('steps_decided');
  const list = v.units[UNIT_5A];
  list.entries = Array.from({ length: 60 }, (_, i) => ({ ...list.entries[0], entry_id: 'reconciliation.' + i }));
  await openReview(v);
  click(meds(), M.buttons.edit_medicines);
  expect(button(meds(), M.buttons.add_entry).disabled).toBe(true);
  click(row(0), M.buttons.remove_entry);
  expect(button(meds(), M.buttons.add_entry).disabled).toBe(false);
  click(meds(), M.buttons.add_entry);
  expect(button(row(0), M.buttons.put_back).disabled).toBe(true);
  click(row(1), M.buttons.remove_entry);
  expect(button(row(0), M.buttons.put_back).disabled).toBe(false);
});

it.each(['change', 'close'])('clears a heading refusal on advice %s', async (action) => {
  const api = await openReview(viewOf('steps_decided'));
  api.onPostReview = () => ({ status: 422, body: { ok: false, error: 'advice_not_readable' } });
  click(advice(), M.buttons.edit_advice);
  const box = within(advice()).getByRole('textbox');
  change(box, 'URGENT');
  tick(advice(), M.screen.attest_advice);
  click(advice(), M.buttons.confirm_advice);
  const refusal = M.review.by_status['422'].advice_not_readable.text;
  await screen.findByText(refusal);
  if (action === 'change') change(box, 'Example advice');
  else click(advice(), M.buttons.close_editor);
  expect(screen.queryByText(refusal)).toBeNull();
});

it.each([true, false])('resubmits the canonical 60,001-character final without its extra LF, editor %s', async (edit) => {
  const v = viewOf('steps_decided');
  const saved = 'a'.repeat(59999) + '𝟙';
  Object.assign(v.units.part_b, { final_text: saved + '\n', state: { action: 'edited', seq: 1 } });
  const api = await openReview(v);
  api.onPostReview = () => ({ status: 201, body: { ...v, review_rev: v.review_rev + 1 } });
  await openTab(TITLES.part_b);
  const area = region(TITLES.part_b);
  if (edit) click(area, M.buttons.edit_document);
  tick(area, M.screen.attest_document);
  click(area, M.buttons.confirm_document);
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  expect(api.posts()[0].body).toMatchObject({ action: 'edit', edit: { text: saved } });
});

it('warns before final rejection of A and next to the releasable GP letter', async () => {
  const v = viewOf('steps_decided');
  Object.assign(v.units.part_b, { state: { action: 'accepted_unchanged', seq: 1 }, final_text: v.units.part_b.text });
  v.units.part_c.state = { action: 'rejected', seq: 1 };
  const api = await openReview(v);
  expect(screen.getByText(M.screen.gp_only)).toBeTruthy();
  const final = structuredClone(v);
  final.units.part_a.state = { action: 'rejected', seq: 1 };
  final.units.part_b.can_release = true;
  Object.assign(final, { finalised: true, finalised_at: '2026-12-15T10:00:00Z', documents_open: false, review_rev: v.review_rev + 1 });
  api.onPostReview = () => ({ status: 201, body: final });
  click(region(TITLES.part_a).querySelector(':scope > .controls') as HTMLElement, M.buttons.reject);
  await waitFor(() => expect(screen.queryByText(M.screen.gp_only)).toBeNull());
  await openTab(TITLES.part_b);
  expect(screen.getByText(M.screen.gp_only)).toBeTruthy();
  expect(warningHeading('B', 'opening', v.units.part_b.text)).toBe('Opening paragraph of the GP letter');
});
