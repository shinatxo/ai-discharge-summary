import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { fixtures, openReview, viewOf } from '../test/harness';
import { normalPayload, payloadOf, snapshotOf } from './drafts';
import { M, reviewMessage } from './text';
import { TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { ReviewView, Row } from './types';

/**
 * Codex round 1 on PR #25 (at 9abdca6), 13 Dec 2026; the rulings are Shina's (author/CSO), the
 * same day at about 17:30.
 *
 * P1 1. THE CLASS: every step between a box on the screen and what is sent, for a value that
 * holds a control character once the pictures have been read back (hidden.ts, `typed`). A
 * picture in a box is a control character in the state behind it. Python's strip, which the
 * screen copies to decide what is empty and what has changed, removes a tab and a line break
 * from the ends of a value. So "␉" alone in the dose box was sent as NO dose, and the server
 * recorded the medicine without one; and "␉" after an unchanged value was read as no change,
 * and an accept was sent. Ruled:
 *   - the screen never changes such a value before sending it: it is sent exactly;
 *   - a list, or advice, in which such a value was typed is always sent as an edit: such a
 *     value is compared to the letter (and the "lost edits" warning reads the same comparison);
 *   - the server's typed check then refuses it, with S4 for a field and S5 for the advice;
 *   - a tick given against a value is not carried to that value with a control character added.
 *
 * P1 3. A refusal that lists entries names each one "{name} (entry {n})": the name as the
 * screen draws it, and the number in the entry's heading. Two names can read the same.
 */

const S4 = (field: string, n: number) => `${field} in entry ${n} cannot be saved. It must be 120 characters or fewer, on one line, `
  + 'with no tabs, square brackets or braces, none of the wording this system adds to flag something for you, and no '
  + 'character that cannot be sent (usually from copying and pasting). The drug name cannot be empty.';
const S5 = 'The advice cannot be saved. It must be 4,000 characters or fewer, with no tabs, square brackets or braces, none of '
  + 'the wording this system adds to flag something for you, and no character that cannot be sent (usually from copying and pasting).';

const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const entry = (i: number) => medicines().querySelectorAll('.entry')[i] as HTMLElement;
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const box = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;
const entryTick = (i: number) => within(entry(i)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement;
const adviceBox = () => within(advice()).getByLabelText(M.advice.box_label) as HTMLTextAreaElement;
const labels = M.medicines.fields as Record<string, string>;
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));

type Sent = { unit: string; action: string; edit?: { advice?: string; entries: Record<string, unknown>[] } };
const refusedField = (entryIndex: number, field: string) => ({
  status: 422, body: { ...fixtures.refusals.edit_invalid_held_field, detail: { entry: entryIndex, field } },
});

async function confirmMedicines(): Promise<void> {
  fireEvent.click(tick(medicines(), M.screen.attest_medicines));
  fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
}
async function confirmAdvice(): Promise<void> {
  fireEvent.click(tick(advice(), M.screen.attest_advice));
  fireEvent.click(button(advice(), M.buttons.confirm_advice));
}

// ---------------------------------------------------------------------------------------------

describe('P1 1: a control character in a medicines box is sent exactly, and always as an edit', () => {
  it('Codex: the dose replaced by "␉" alone is sent as a tab, never as no dose; refused with S4; nothing is recorded', async () => {
    const view = viewOf('steps_decided');
    expect(view.units[UNIT_5A].entries[0].dose).toBe('500mg');
    const api = await openReview(view);
    api.onPostReview = () => refusedField(0, 'dose');
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(0, 'Dose'), { target: { value: '␉' } });
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Sent;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries[0].dose).toBe('\t');                    // it was null: the dose removed
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(S4('Dose', 1)));
    // refused: the screen still shows what is recorded, and what was typed stays in its box
    expect(api.gets()).toHaveLength(1);
    expect(medicines().querySelector('pre')?.textContent).toContain('500mg');
    expect(box(0, 'Dose').value).toBe('␉');
  });

  it('Codex: "␉" after an unchanged, unmarked medicine\'s dose is sent as an edit and refused, never as an accept', async () => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => refusedField(0, 'dose');
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(0, 'Dose'), { target: { value: '500mg␉' } });
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Sent;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries[0].dose).toBe('500mg\t');
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(S4('Dose', 1)));
  });

  it.each(TEXT_FIELDS.flatMap((f) => [[f, '␉', '\t'], [f, '␤', '\n'], [f, '␋', '\u000b'], [f, '␡', '\u007f']] as const))(
    'in the box %s, the picture %s after what was there is sent as an edit with that character, to the letter', async (field, picture, character) => {
      const view = viewOf('steps_decided');
      const was = view.units[UNIT_5A].entries[0][field] ?? '';
      const api = await openReview(view);
      api.onPostReview = () => refusedField(0, field);
      fireEvent.click(button(medicines(), M.buttons.edit_medicines));
      fireEvent.change(box(0, labels[field]), { target: { value: `${was}${picture}` } });
      expect(box(0, labels[field]).value).toBe(`${was}${picture}`);
      await confirmMedicines();
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      const body = api.posts()[0].body as Sent;
      expect(body.action).toBe('edit');
      expect(body.edit?.entries[0][field]).toBe(`${was}${character}`);       // a box that was empty: the character alone, never null
      await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(S4(labels[field], 1)));
    });

  it('a picture typed into a field that was clean, before what was there and with spaces round it, is sent as typed', async () => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => refusedField(0, 'frequency');
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(0, 'Frequency'), { target: { value: '  ␉TDS ' } });
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect((api.posts()[0].body as Sent).edit?.entries[0].frequency).toBe('  \tTDS ');   // no trim of it either
  });

  it('the control: spaces typed at the ends of a value are still no change, and an accept is sent', async () => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(0, 'Dose'), { target: { value: '  500mg  ' } });
    fireEvent.change(box(0, 'Route'), { target: { value: '   ' } });
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect((api.posts()[0].body as Sent).action).toBe('accept');
  });

  it('the "lost edits" warning reads the same comparison: a tab added to a dose warns before anything is sent', async () => {
    const view = viewOf('two_documents_decided');
    expect(view.units.part_b.state?.action).toBe('edited');
    const api = await openReview(view);
    api.onPostReview = () => refusedField(0, 'dose');
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    const was = box(0, 'Dose').value;
    fireEvent.change(box(0, 'Dose'), { target: { value: `${was}␉` } });
    await confirmMedicines();
    await settle();
    expect(api.posts()).toHaveLength(0);                              // an accept would have gone straight out
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Sent;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries[0].dose).toBe(`${was}\t`);
  });

  it('a tick given against a value is not carried to that value with a control character added', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => refusedField(1, 'dose');
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(entryTick(1));
    expect(entryTick(1).checked).toBe(true);
    fireEvent.change(box(1, 'Dose'), { target: { value: '2.5mg ' } });       // a space at the end is not a change
    expect(entryTick(1).checked).toBe(true);
    fireEvent.change(box(1, 'Dose'), { target: { value: '2.5mg␉' } });      // a tab at the end is
    expect(entryTick(1).checked).toBe(false);
    for (const i of [2, 3]) fireEvent.click(entryTick(i));
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Sent;
    expect(body.edit?.entries[1]).toMatchObject({ entry_id: 'reconciliation.1', dose: '2.5mg\t', confirmed: false });
  });

  it('the functions between the box and the request keep such a value to the letter', () => {
    const row = (over: Partial<Row>): Row => ({
      key: 'id:reconciliation.0', entry_id: 'reconciliation.0', drug: 'amoxicillin', tag: 'new', dose: '500mg', route: '',
      frequency: 'TDS', previous_dose: '', previous_frequency: '', confirmed: false, tickedFor: null, removed: false, ...over,
    });
    const sent = (over: Partial<Row>) => payloadOf({ status: 'listed', rows: [row(over)] }).entries[0];
    // sent exactly: no null for it, no trim of it
    expect(sent({ dose: '\t' }).dose).toBe('\t');
    expect(sent({ route: '\n' }).route).toBe('\n');
    expect(sent({ dose: ' 500mg\t ' }).dose).toBe(' 500mg\t ');
    expect(sent({ previous_dose: '\u001f' }).previous_dose).toBe('\u001f');
    // what holds no control character is as it was: empty, or spaces only, is null
    expect(sent({ dose: '   ' }).dose).toBeNull();
    expect(sent({ route: '' }).route).toBeNull();
    expect(sent({ dose: ' 500mg ' }).dose).toBe(' 500mg ');
    // compared to the letter
    const same = (a: Partial<Row>, b: Partial<Row>) => normalPayload(payloadOf({ status: 'listed', rows: [row(a)] }))
      === normalPayload(payloadOf({ status: 'listed', rows: [row(b)] }));
    expect(same({ dose: '500mg' }, { dose: ' 500mg ' })).toBe(true);
    expect(same({ dose: '500mg' }, { dose: '500mg\t' })).toBe(false);
    expect(same({ route: '' }, { route: '\t' })).toBe(false);
    expect(same({ route: '' }, { route: '\n' })).toBe(false);
    expect(same({ dose: '500mg\t' }, { dose: '500mg\t ' })).toBe(false);
    expect(same({ dose: '500mg\t' }, { dose: '500mg\t' })).toBe(true);
    expect(same({ dose: '\t' }, { dose: 'null' })).toBe(false);
    // and a tick's snapshot
    expect(snapshotOf(row({ dose: '500mg ' }))).toBe(snapshotOf(row({ dose: '500mg' })));
    expect(snapshotOf(row({ dose: '500mg\t' }))).not.toBe(snapshotOf(row({ dose: '500mg' })));
    expect(snapshotOf(row({ route: '\n' }))).not.toBe(snapshotOf(row({ route: '' })));
  });
});

describe('P1 1: the advice box', () => {
  const draft = 'return to A&E if breathing gets worse';

  it('"␉" alone in place of the advice is sent as an edit with a tab, and refused with S5', async () => {
    const view = viewOf('steps_decided');
    expect(view.units[UNIT_5B].advice_text).toBe(draft);
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_advice });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(adviceBox(), { target: { value: '␉' } });
    await confirmAdvice();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'edit', edit: { advice: '\t' } });
    await waitFor(() => expect(within(advice()).getByRole('alert').textContent).toBe(S5));
  });

  it.each([['␉', '\t'], ['␇', '\u0007'], ['␋', '\u000b'], ['␡', '\u007f']] as const)(
    '"%s" after the unchanged advice is sent as an edit and refused, never as an accept', async (picture, character) => {
      const api = await openReview(viewOf('steps_decided'));
      api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_advice });
      fireEvent.click(button(advice(), M.buttons.edit_advice));
      fireEvent.change(adviceBox(), { target: { value: `${draft}${picture}` } });
      await confirmAdvice();
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'edit', edit: { advice: `${draft}${character}` } });
      await waitFor(() => expect(within(advice()).getByRole('alert').textContent).toBe(S5));
    });

  it('"␉" typed where there was no advice is sent as an edit with a tab, never as an accept of none', async () => {
    const view = viewOf('part_c_blocked');
    expect(view.units[UNIT_5B].advice_text).toBe('');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_advice });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(adviceBox(), { target: { value: '␉' } });
    await confirmAdvice();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'edit', edit: { advice: '\t' } });
  });

  it('the control: spaces and line breaks added at the ends of the advice are still no change', async () => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(adviceBox(), { target: { value: `\n  ${draft}  \n\n` } });
    await confirmAdvice();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect((api.posts()[0].body as Sent).action).toBe('accept');
  });

  it('the "lost edits" warning reads the same comparison for the advice', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_advice });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(adviceBox(), { target: { value: `${view.units[UNIT_5B].advice_text}␉` } });
    await confirmAdvice();
    await settle();
    expect(api.posts()).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect((api.posts()[0].body as Sent).action).toBe('edit');
  });
});

describe('P1 3: a refusal names each entry by its name and the number in its heading', () => {
  const headings = () => Array.from(medicines().querySelectorAll('.entry-head strong')).map((h) => h.textContent as string);
  /** Every "name (entry n)" of a sentence has the heading "Entry n: name" on the screen. */
  const named = (text: string) => Array.from(text.matchAll(/([^,:.]+?) \(entry (\d+)\)/g)).map((m) => `Entry ${m[2]}: ${m[1].trim()}`);

  it('the wording is one key, and an empty name is the entry\'s number alone', () => {
    expect((M.medicines as Record<string, unknown>).entry_named).toBe('{name} (entry {n})');
    const text = (names: string[]) => reviewMessage(409, 'marks_unresolved', { entries: [0, 1] }, { drugNames: names }).text;
    expect(text(['', 'ramipril'])).toBe('2 entries are still marked: Entry 1, ramipril (entry 2). Confirm, change or remove each one.');
    expect(text(['   ', 'ramipril'])).toBe('2 entries are still marked: Entry 1, ramipril (entry 2). Confirm, change or remove each one.');
    expect(text(['amoxicillin'])).toBe('2 entries are still marked: amoxicillin (entry 1), Entry 2. Confirm, change or remove each one.');
    // a name that holds the template's own words is printed, not read
    expect(text(['{n} {name}', 'x'])).toBe('2 entries are still marked: {n} {name} (entry 1), x (entry 2). Confirm, change or remove each one.');
  });

  it('Codex: "Example SR" and "Example␉SR", the second held: each is named as its heading draws it, with its number', async () => {
    const view = viewOf('same_names');
    expect(view.units[UNIT_5A].entries.map((e) => e.drug)).toEqual(['Example SR', 'Example\tSR']);
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_same_names });
    expect(headings()).toEqual(['Entry 1: Example SR', 'Entry 2: Example␉SR']);
    await confirmMedicines();
    const said = '2 entries are still marked: Example SR (entry 1), Example␉SR (entry 2). Confirm, change or remove each one. '
      + 'Example␉SR (entry 2) cannot be confirmed as written: change or remove it.';
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(said));
    expect(named(said)).toEqual(['Entry 1: Example SR', 'Entry 2: Example␉SR', 'Entry 2: Example␉SR']);
    expect((api.posts()[0].body as Sent).action).toBe('accept');
  });

  it('the accept path: the number is the heading\'s', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved });
    await confirmMedicines();
    const said = '3 entries are still marked: ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Confirm, change or remove each one.';
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(said));
    for (const heading of named(said)) expect(headings()).toContain(heading);
    expect(named(said)).toHaveLength(3);
  });

  it('the edit path with an earlier entry removed: the number is still the heading\'s, one lower than before', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_first_removed });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(button(entry(0), M.buttons.remove_entry));
    expect(headings()).toEqual(['Entry 1: ramipril', 'Entry 2: zyxoprine', 'Entry 3: paracetamol']);
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Sent;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries.map((e) => e.drug)).toEqual(['ramipril', 'zyxoprine', 'paracetamol']);   // the list as sent
    expect(fixtures.refusals.marks_unresolved_first_removed.detail).toEqual({ entries: [0, 1, 2] });     // its places
    const said = '3 entries are still marked: ramipril (entry 1), zyxoprine (entry 2), paracetamol (entry 3). Confirm, change or remove each one.';
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(said));
    expect(named(said)).toEqual(headings());
  });

  it('the edit path with an entry removed from the middle and one added: every number is its heading\'s', async () => {
    const api = await openReview(viewOf('fresh'));
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(button(entry(1), M.buttons.remove_entry));
    fireEvent.click(button(medicines(), M.buttons.add_entry));
    fireEvent.change(box(4, 'Medicine'), { target: { value: 'quvalimab' } });
    expect(headings()).toEqual(['Entry 1: amoxicillin', 'Entry 2: zyxoprine', 'Entry 3: paracetamol', 'Entry 4: quvalimab']);
    // what the server answers for the list as sent: its second and third entries are still marked
    api.onPostReview = (_job, sent) => {
      const drugs = (sent as Sent).edit?.entries.map((e) => e.drug);
      expect(drugs).toEqual(['amoxicillin', 'zyxoprine', 'paracetamol', 'quvalimab']);
      return { status: 409, body: { ...fixtures.refusals.marks_unresolved, detail: { entries: [1, 2] } } };
    };
    await confirmMedicines();
    const said = '2 entries are still marked: zyxoprine (entry 2), paracetamol (entry 3). Confirm, change or remove each one.';
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(said));
    for (const heading of named(said)) expect(headings()).toContain(heading);
  });

  it('the status reason names its entries the same way, on the list as sent', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.status_active_first_removed });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(button(entry(0), M.buttons.remove_entry));
    fireEvent.change(within(medicines()).getByRole('combobox', { name: M.medicines.status_label }), { target: { value: 'none_required' } });
    for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    await confirmMedicines();
    const said = 'The status says there are no discharge medicines to list, but the list has medicines that are not stopped or withheld: '
      + 'ramipril (entry 1), zyxoprine (entry 2), paracetamol (entry 3). Change the status or the entries.';
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(said));
    expect(named(said)).toEqual(headings());
    // the reason without a list of entries is as it was
    expect(reviewMessage(409, 'status_contradicts_entries', fixtures.refusals.status_empty.detail, { drugNames: [] }).text).toBe(
      'The status says the medicines are listed, but the list is empty. Add the medicines, or choose "none required" or "not documented".');
  });

  it('every refusal that lists entries, from the server\'s own answers', () => {
    const names = ['amoxicillin', 'ramipril', 'zyxoprine', 'paracetamol'];
    const three = ['amoxicillin', 'ramipril', 'paracetamol'];
    const say = (refusal: { error: string; detail?: unknown }, drugNames: string[]) =>
      reviewMessage(409, refusal.error, refusal.detail as Record<string, unknown>, { drugNames }).text;
    expect(say(fixtures.refusals.marks_unresolved, names)).toContain(': ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). ');
    expect(say(fixtures.refusals.marks_unresolved_one, names)).toBe('1 entry is still marked: ramipril (entry 2). Confirm, change or remove it.');
    expect(say(fixtures.refusals.marks_unresolved_not_typable_one, three)).toContain(': ramipril (entry 2). It cannot');
    expect(say(fixtures.refusals.marks_unresolved_not_typable_all, three)).toContain(': amoxicillin (entry 1), paracetamol (entry 3). They cannot');
    expect(say(fixtures.refusals.marks_unresolved_not_typable_some, names)).toContain('each one. amoxicillin (entry 1), ramipril (entry 2) cannot be confirmed');
    expect(say(fixtures.refusals.status_active, names)).toContain(': amoxicillin (entry 1), ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Change');
  });
});

describe('the fixtures this file rests on are the real review function\'s', () => {
  it('the views are read', async () => {
    const view: ReviewView = viewOf('same_names');
    await openReview(view);
    expect(entry(1).textContent).toContain('Found in: Medicine.');
  });
});
