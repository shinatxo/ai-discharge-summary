import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { fixtures, openReview, viewOf } from '../test/harness';
import { shown, typed } from './hidden';
import { M, reviewMessage } from './text';
import { TEXT_FIELDS, UNIT_5A, UNIT_5B } from './types';
import type { ReviewView } from './types';
import { readView } from './validate';

/**
 * W10 PR B: a value the draft wrote (ADR-013, "PR B: a value the draft wrote"; the rules, the
 * sentences S1-S8 and the rulings on the plan are Shina's, author/CSO, 13 Dec 2026).
 *
 * The server decides which entries could not have been typed, and whether the draft's advice
 * can be confirmed (tests/test_review_values.py holds every trigger). The screen's part:
 *   - an entry with the review's mark shows S2 in place of the marked sentence, S1 among its
 *     reasons with the fields the view names, and NO confirm tick;
 *   - the editor never sends a value the clinician did not see: a hidden character in a box is
 *     drawn as its control picture, one for one, and what is drawn is what is sent;
 *   - a held value typed again without its hidden character is a change, and is sent as one;
 *   - the advice unit shows S6 when the view says the draft's advice cannot be confirmed.
 * The views and refusals are the real review function's (tests/build_review_views.py).
 */

const S1 = (fields: string) => 'This entry cannot be confirmed as written. Something in it could not have been typed here: '
  + 'square brackets, braces, a tab, a line break or another hidden character, more than 120 characters in one box, or '
  + `wording this system adds to flag something for you (such as "source not verified — check the notes"). Found in: ${fields}.`;
const S2 = 'This entry is marked. Check it against the notes, then change it or remove it.';
const MARKED = 'This entry is marked. Check it against the notes, then confirm, change or remove it.';
const S4 = (field: string, n: number) => `${field} in entry ${n} cannot be saved. It must be 120 characters or fewer, on one line, `
  + 'with no tabs, square brackets or braces, none of the wording this system adds to flag something for you, and no '
  + 'character that cannot be sent (usually from copying and pasting). The drug name cannot be empty.';
const S5 = 'The advice cannot be saved. It must be 4,000 characters or fewer, with no tabs, square brackets or braces, none of '
  + 'the wording this system adds to flag something for you, and no character that cannot be sent (usually from copying and pasting).';
const S6 = 'This advice cannot be confirmed as written. Something in it could not have been typed here: square brackets, '
  + 'braces, a tab or another hidden character, more than 4,000 characters, or wording this system adds to flag something '
  + 'for you. Change it with Edit advice, or reject it.';
const S7 = 'The patient version still has a note meant for you: square brackets, or wording this system adds to flag something '
  + 'for you. The patient version cannot contain either. Remove each one from the text. If one is in the medicines or the '
  + 'advice, change the medicines list or the safety-net advice instead.';
const S8 = 'The document cannot be saved. It cannot be empty, must be 60,000 characters or fewer, and cannot contain double '
  + 'braces or a character that cannot be sent (usually from copying and pasting; retype that part).';

const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const entry = (i: number) => medicines().querySelectorAll('.entry')[i] as HTMLElement;
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const box = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;
const ticksOf = (i: number) => within(entry(i)).queryAllByRole('checkbox', { name: M.medicines.confirm_tick });
const adviceBox = () => within(advice()).getByLabelText(M.advice.box_label) as HTMLTextAreaElement;
const count = (text: string, part: string) => text.split(part).length - 1;

type Edit = { unit: string; action: string; edit?: { entries: Record<string, unknown>[] } };

// ---------------------------------------------------------------------------------------------

describe('a hidden character is drawn as its control picture, one for one', () => {
  it('every control character has a picture, the picture reads back as the character, and nothing else changes', () => {
    const controls = [...Array(32).keys(), 127].map((c) => String.fromCharCode(c));
    const pictures = controls.map((c) => shown(c));
    expect(new Set(pictures).size).toBe(33);
    for (const [i, c] of controls.entries()) {
      expect(pictures[i]).toHaveLength(1);
      expect(pictures[i]).not.toBe(c);
      expect(pictures[i].charCodeAt(0)).toBeGreaterThanOrEqual(0x2400);
      expect(pictures[i].charCodeAt(0)).toBeLessThanOrEqual(0x2424);
      expect(typed(pictures[i])).toBe(c);
    }
    expect(shown('OD\tfor 5 days\nthen stop')).toBe('OD␉for 5 days␤then stop');
    expect(typed('OD␉for 5 days␤then stop')).toBe('OD\tfor 5 days\nthen stop');
    expect(shown('5mg\u007f')).toBe('5mg␡');
    const plain = 'Amoxicillin 500 mg — café  \u0085  😀';
    expect(shown(plain)).toBe(plain);
    expect(typed(plain)).toBe(plain);
    const all = controls.join('x');
    expect(typed(shown(all))).toBe(all);
    expect(shown(all)).toHaveLength(all.length);
  });

  it('with the line break kept (a box of several lines), every other control character is still drawn', () => {
    expect(shown('Rest.\nCall\tthe ward\u0007.', { keepLineBreaks: true })).toBe('Rest.\nCall␉the ward␇.');
    expect(typed('Rest.\nCall␉the ward␇.')).toBe('Rest.\nCall\tthe ward\u0007.');
  });
});

describe('S1, S2: an entry that cannot be confirmed as written', () => {
  it('shows S2 in place of the marked sentence, S1 with the fields the view names, and no confirm tick', async () => {
    await openReview(viewOf('held_entries'));
    const texts = [0, 1, 2, 3].map((i) => entry(i).textContent as string);
    // the first carries no mark of the draft's own; the second does (the notes disagree)
    expect(texts[0]).toContain(S2);
    expect(texts[0]).toContain(S1('Dose'));
    expect(texts[1]).toContain(S2);
    expect(texts[1]).toContain(S1('Frequency, Previous dose'));
    expect(texts[1]).toContain(M.medicines.marks.notes_disagree);
    for (const i of [0, 1]) {
      expect(texts[i]).not.toContain(MARKED);
      expect(ticksOf(i)).toHaveLength(0);
      expect(count(texts[i], 'This entry cannot be confirmed as written.')).toBe(1);
    }
    // every other marked entry is as it was
    for (const i of [2, 3]) {
      expect(texts[i]).toContain(MARKED);
      expect(texts[i]).not.toContain(S2);
      expect(texts[i]).not.toContain('This entry cannot be confirmed as written.');
      expect(ticksOf(i)).toHaveLength(1);
    }
    // no placeholder is left in what is shown
    expect(medicines().textContent).not.toMatch(/\{\w+\}/);
  });

  it.each(TEXT_FIELDS.map((f) => [f, (M.medicines.fields as Record<string, string>)[f]] as const))(
    'S1 names the field %s by its label on the screen: %s', async (field, label) => {
      const view = viewOf('held_one');
      view.units[UNIT_5A].entries[1].not_typable_fields = [field];
      await openReview(view);
      expect(entry(1).textContent).toContain(S1(label));
      expect(entry(0).textContent).not.toContain('cannot be confirmed as written');
    });

  it('once each such entry has been changed, nothing of the mark is left', async () => {
    await openReview(viewOf('held_entries_changed'));
    expect(medicines().textContent).not.toContain(S2);
    expect(medicines().textContent).not.toContain('cannot be confirmed as written');
    expect(entry(0).textContent).toContain(M.medicines.state_edited);
    expect(entry(1).textContent).toContain(M.medicines.state_edited);
  });
});

describe('the editor never sends a value the clinician did not see', () => {
  it('a box that holds a tab or a line break shows each one, and a value with one at its end shows that too', async () => {
    const view = viewOf('held_entries');
    expect(view.units[UNIT_5A].entries[1].frequency).toBe('OD\tfor 5 days\nthen stop');
    expect(view.units[UNIT_5A].entries[1].previous_dose).toBe('5mg\t');            // as the draft wrote it: not stripped
    await openReview(view);
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    expect(box(1, 'Frequency').value).toBe('OD␉for 5 days␤then stop');
    expect(box(1, 'Previous dose').value).toBe('5mg␉');
    expect(box(0, 'Dose').value).toBe('500mg (source not verified — check the notes)');
    expect(box(2, 'Dose').value).toBe('10mg');
  });

  it('sent untouched from the open editor, the held values go as they are and the refusal is S4', async () => {
    const api = await openReview(viewOf('held_entries'));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_held_field });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    for (const i of [2, 3]) fireEvent.click(ticksOf(i)[0]);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Edit;
    expect(body.action).toBe('edit');
    // exactly what the boxes showed, picture for character: never a value with the break dropped
    expect(body.edit?.entries[1].frequency).toBe('OD\tfor 5 days\nthen stop');
    expect(body.edit?.entries[1].previous_dose).toBe('5mg\t');
    expect(body.edit?.entries[0].dose).toBe('500mg (source not verified — check the notes)');
    expect(body.edit?.entries.map((e) => e.confirmed)).toEqual([false, false, true, true]);
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(S4('Dose', 1)));
  });

  it('with each picture deleted and the wording taken out, the change is sent as an edit of those fields', async () => {
    const view = viewOf('held_entries');
    const api = await openReview(view);
    const after = viewOf('held_entries_changed');
    after.job_id = view.job_id;
    api.onPostReview = () => ({ status: 201, body: after });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(0, 'Dose'), { target: { value: '500mg' } });
    fireEvent.change(box(1, 'Frequency'), { target: { value: 'OD' } });
    fireEvent.change(box(1, 'Previous dose'), { target: { value: '5mg' } });
    expect(box(1, 'Previous dose').value).toBe('5mg');
    for (const i of [2, 3]) fireEvent.click(ticksOf(i)[0]);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Edit;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries[0]).toMatchObject({ entry_id: 'reconciliation.0', dose: '500mg', confirmed: false });
    expect(body.edit?.entries[1]).toMatchObject({ entry_id: 'reconciliation.1', frequency: 'OD', previous_dose: '5mg', confirmed: false });
    await waitFor(() => expect(entry(0).textContent).toContain(M.medicines.state_edited));
    expect(medicines().textContent).not.toContain(S2);
  });

  it('a value typed again without the hidden character at its end is a change, and is sent as an edit (ruling 9)', async () => {
    // The only fault is a tab at the END of the dose. Compared as the server strips a field, "500mg"
    // is the same value, and an accept used to be sent: refused for ever, whatever was typed.
    const view = viewOf('held_one');
    view.units[UNIT_5A].entries[1].dose = '500mg\t';
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    expect(box(1, 'Dose').value).toBe('500mg␉');
    fireEvent.change(box(1, 'Dose'), { target: { value: '500mg' } });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Edit;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries[1]).toMatchObject({ entry_id: 'reconciliation.1', dose: '500mg' });
  });

  it('a held value that is over the limit only by the spaces at its ends: the same text without them is sent as an edit', async () => {
    // No hidden character here, so nothing but the comparison to the letter of a HELD field makes
    // this an edit: compared as the server strips a field, the two are the same value.
    const text = 'x'.repeat(119);
    const view = viewOf('held_one');
    view.units[UNIT_5A].entries[1].dose = `${text}  `;
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    expect(box(1, 'Dose').value).toBe(`${text}  `);
    fireEvent.change(box(1, 'Dose'), { target: { value: text } });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as Edit;
    expect(body.action).toBe('edit');
    expect(body.edit?.entries[1]).toMatchObject({ entry_id: 'reconciliation.1', dose: text });
  });

  it('a picture typed into a box is the character it stands for, a pasted tab is shown, and both are sent as they are', async () => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_field });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(0, 'Dose'), { target: { value: '250mg␉stat' } });        // the picture, typed
    fireEvent.change(box(0, 'Frequency'), { target: { value: 'TDS\tdaily' } });   // a tab, pasted
    expect(box(0, 'Dose').value).toBe('250mg␉stat');
    expect(box(0, 'Frequency').value).toBe('TDS␉daily');
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const sent = (api.posts()[0].body as Edit).edit?.entries[0];
    expect(sent?.dose).toBe('250mg\tstat');
    expect(sent?.frequency).toBe('TDS\tdaily');
  });
});

describe('S3: the still-marked refusal', () => {
  const drugNames = ['amoxicillin', 'ramipril', 'paracetamol'];

  it('(a) one entry, and it cannot be confirmed as written', () => {
    expect(reviewMessage(409, 'marks_unresolved', fixtures.refusals.marks_unresolved_not_typable_one.detail, { drugNames })).toEqual({
      text: '1 entry is still marked: ramipril (entry 2). It cannot be confirmed as written: change or remove it.', after: 'stay',
    });
  });

  it('(b) several, and none of them can be', () => {
    expect(reviewMessage(409, 'marks_unresolved', fixtures.refusals.marks_unresolved_not_typable_all.detail, { drugNames }).text).toBe(
      '2 entries are still marked: amoxicillin (entry 1), paracetamol (entry 3). They cannot be confirmed as written: change or remove each one.');
  });

  it('(c) several, and some of them cannot be: "them" for more than one, "it" for one', () => {
    const names = ['amoxicillin', 'ramipril', 'zyxoprine', 'paracetamol'];
    expect(reviewMessage(409, 'marks_unresolved', fixtures.refusals.marks_unresolved_not_typable_some.detail, { drugNames: names }).text).toBe(
      '4 entries are still marked: amoxicillin (entry 1), ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). '
      + 'Confirm, change or remove each one. amoxicillin (entry 1), ramipril (entry 2) cannot be confirmed as written: change or remove them.');
    expect(reviewMessage(409, 'marks_unresolved', { entries: [0, 1, 2], not_typable: [2] }, { drugNames }).text).toBe(
      '3 entries are still marked: amoxicillin (entry 1), ramipril (entry 2), paracetamol (entry 3). Confirm, change or remove each one. '
      + 'paracetamol (entry 3) cannot be confirmed as written: change or remove it.');
  });

  it('is unchanged when no named entry has the mark, and an index that names no marked entry is not read', () => {
    const names = ['amoxicillin', 'ramipril', 'zyxoprine', 'paracetamol'];
    expect(fixtures.refusals.marks_unresolved.detail).toEqual({ entries: [1, 2, 3] });
    expect(reviewMessage(409, 'marks_unresolved', fixtures.refusals.marks_unresolved.detail, { drugNames: names }).text).toBe(
      '3 entries are still marked: ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Confirm, change or remove each one.');
    expect(reviewMessage(409, 'marks_unresolved', { entries: [1], not_typable: [] }, { drugNames: names }).text).toBe(
      '1 entry is still marked: ramipril (entry 2). Confirm, change or remove it.');
    expect(reviewMessage(409, 'marks_unresolved', { entries: [1, 2], not_typable: [0, 'x', 7] }, { drugNames: names }).text).toBe(
      '2 entries are still marked: ramipril (entry 2), zyxoprine (entry 3). Confirm, change or remove each one.');
  });

  it('on the screen: Confirm medicines with such an entry untouched is refused with the names from the screen', async () => {
    const api = await openReview(viewOf('held_entries'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_not_typable_some });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(
      '4 entries are still marked: amoxicillin (entry 1), ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). '
      + 'Confirm, change or remove each one. amoxicillin (entry 1), ramipril (entry 2) cannot be confirmed as written: change or remove them.'));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5A, action: 'accept' });
  });

  it('on the screen: one entry and it is such an entry', async () => {
    const api = await openReview(viewOf('held_one'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_not_typable_one });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(
      '1 entry is still marked: ramipril (entry 2). It cannot be confirmed as written: change or remove it.'));
  });
});

describe('S6: the draft\'s advice that cannot be confirmed as written', () => {
  it('is said on the advice unit before any button is pressed; Confirm advice is not disabled by it', async () => {
    const view = viewOf('advice_not_typable');
    expect(view.units[UNIT_5B].can_confirm).toBe(false);
    await openReview(view);
    expect(advice().textContent).toContain(S6);
    expect(within(advice()).queryByRole('alert')).toBeNull();
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    expect(button(advice(), M.buttons.confirm_advice).disabled).toBe(false);
    expect(button(advice(), M.buttons.edit_advice).disabled).toBe(false);
    expect(button(advice(), M.buttons.reject).disabled).toBe(false);
  });

  it('Confirm advice is refused with S6, and the sentence stands once', async () => {
    const api = await openReview(viewOf('advice_not_typable'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.advice_not_typable });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(within(advice()).getByRole('alert').textContent).toBe(S6));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'accept' });
    expect(count(advice().textContent as string, 'This advice cannot be confirmed as written.')).toBe(1);
    expect(reviewMessage(409, 'advice_not_typable')).toEqual({ text: S6, after: 'stay' });
  });

  it.each(['fresh', 'steps_decided', 'after_step_edit', 'part_c_blocked', 'held_entries'] as const)(
    'is not said where the view says the advice can be confirmed: %s', async (name) => {
      const view = viewOf(name);
      expect(view.units[UNIT_5B].can_confirm).toBe(true);
      await openReview(view);
      expect(advice().textContent).not.toContain('cannot be confirmed as written');
    });

  it('Edit advice opens on the draft\'s words; with the brackets taken out the change is sent as an edit', async () => {
    const view = viewOf('advice_not_typable');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    expect(adviceBox().value).toBe('return [see the leaflet] if breathing gets worse');
    expect(advice().textContent).toContain('Up to 4,000 characters. No tabs, square brackets or braces, and none of the wording this system adds to flag something for you. No line may look like a heading:');
    fireEvent.change(adviceBox(), { target: { value: 'Return if your breathing gets worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'edit', edit: { advice: 'Return if your breathing gets worse.' } });
  });

  it('a hidden character in the draft\'s advice is drawn in the advice box, and deleting its picture takes it out of what is sent', async () => {
    const view = viewOf('advice_not_typable');
    const with_ = (text: string) => view.units.part_a.text.split('return [see the leaflet] if breathing gets worse').join(text);
    // (the same view with a bell in the advice where the bracket was: PART A prints the advice it records)
    view.units[UNIT_5B].advice_text = 'return\u0007 to the ward if breathing gets worse';
    view.units.part_a.text = with_('return\u0007 to the ward if breathing gets worse');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    expect(adviceBox().value).toBe('return␇ to the ward if breathing gets worse');
    fireEvent.change(adviceBox(), { target: { value: 'return to the ward if breathing gets worse\nRest.' } });
    expect(adviceBox().value).toBe('return to the ward if breathing gets worse\nRest.');   // a line break is a line break here
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({
      unit: UNIT_5B, action: 'edit', edit: { advice: 'return to the ward if breathing gets worse\nRest.' },
    });
  });
});

describe('S4, S5, S7, S8: the refusals of a save', () => {
  it('each is the sentence ruled on 13 Dec 2026, with the server\'s limits', () => {
    expect(reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_held_field.detail).text).toBe(S4('Dose', 1));
    expect(reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_field.detail).text).toBe(S4('Dose', 3));
    expect(reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_advice.detail).text).toBe(S5);
    expect(reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_text.detail).text).toBe(S8);
    expect(reviewMessage(422, 'clinician_note_in_part_c', {}).text).toBe(S7);
    expect(fixtures.refusals.clinician_note_in_part_c).toEqual({ ok: false, error: 'clinician_note_in_part_c' });
  });
});

describe('a view is read only if what it says about the mark is whole', () => {
  const read = (change: (v: ReviewView) => void, name: 'held_entries' | 'fresh' = 'held_entries') => {
    const view = viewOf(name);
    change(view);
    return readView(JSON.parse(JSON.stringify(view)), view.job_id);
  };
  type Loose = Record<string, unknown>;

  it('the real views are read', () => {
    for (const name of ['held_entries', 'held_entries_changed', 'held_one', 'advice_not_typable', 'fresh'] as const) {
      expect(readView(viewOf(name), viewOf(name).job_id)).not.toBeNull();
    }
  });

  it.each([
    ['an entry without the list of fields', (v: ReviewView) => { delete (v.units[UNIT_5A].entries[2] as unknown as Loose).not_typable_fields; }],
    ['fields that are not a list of names', (v: ReviewView) => { (v.units[UNIT_5A].entries[0] as unknown as Loose).not_typable_fields = 'dose'; }],
    ['a field this app has no label for', (v: ReviewView) => { v.units[UNIT_5A].entries[0].not_typable_fields = ['strength']; }],
    ['the tag named as a field', (v: ReviewView) => { v.units[UNIT_5A].entries[0].not_typable_fields = ['tag']; }],
    ['the mark with no field named', (v: ReviewView) => { v.units[UNIT_5A].entries[0].not_typable_fields = []; }],
    ['a field named on an entry without the mark', (v: ReviewView) => { v.units[UNIT_5A].entries[2].not_typable_fields = ['dose']; }],
    ['no word on whether the advice can be confirmed', (v: ReviewView) => { delete (v.units[UNIT_5B] as unknown as Loose).can_confirm; }],
    ['a word on it that is not true or false', (v: ReviewView) => { (v.units[UNIT_5B] as unknown as Loose).can_confirm = 'no'; }],
  ] as [string, (v: ReviewView) => void][])('not read: %s', (_name, change) => {
    expect(read(change)).toBeNull();
  });
});
