import { act, cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { fixtures, openReview, viewOf } from '../test/harness';
import type { FakeApi, Reply } from '../test/harness';
import { LIMIT_VARS, M, fmt } from './text';
import { UNIT_5A } from './types';
import type { ReviewView } from './types';
import { readView } from './validate';

/**
 * Codex re-check 4 on PR #34 (at c8935ac), the screen's findings, each reproduced before its fix (decision 63; the plan
 * approved in decision 65). Every test starts from an invented generation in the fixtures; every typed value is invented.
 */

const H3 = M.medicines.redecide;
const BY = M.review.by_status;
const FIELDS = M.medicines.fields;

const meds = () => screen.getByRole('region', { name: M.medicines.heading });
const entry = (n: number) => meds().querySelectorAll('ol.entries > li')[n] as HTMLElement;
const box = (n: number, label: string) => within(entry(n)).getByLabelText(label) as HTMLInputElement;
const type = (n: number, label: string, value: string) => fireEvent.change(box(n, label), { target: { value } });
const press = (area: HTMLElement, name: string) => fireEvent.click(within(area).getByRole('button', { name }));
const tick = (n: number) => fireEvent.click(within(entry(n)).getByRole('checkbox', { name: M.medicines.confirm_tick }));
const dismissals = () => within(meds()).queryAllByRole('button', { name: M.buttons.discard_aside });
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const editorOpen = () => within(meds()).queryByRole('button', { name: M.buttons.discard_changes }) !== null;
/** Every alert on the medicines unit, in the order drawn: a refusal's sentence, or H3 with its Dismiss button. */
const alerts = () => within(meds()).queryAllByRole('alert').map((a) => a.querySelector('p')?.textContent ?? a.textContent);

/** The list confirmed as it stands on the screen, and answered. */
async function confirmList(api: FakeApi, reply: Reply): Promise<void> {
  const before = api.posts().length;
  api.onPostReview = () => reply;
  fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
  press(meds(), M.buttons.confirm_medicines);
  await waitFor(() => expect(api.posts()).toHaveLength(before + 1));
  await settle();
}

const refusal = (status: number, error: string, detail?: unknown): Reply =>
  ({ status, body: { ok: false, error, ...(detail === undefined ? {} : { detail }) } });

// ---- A2, finding 2 --------------------------------------------------------------------------------------------------
// CLASS: a refusal on 5a whose sentence is about the edit that was sent, still shown once that edit is gone from the
// screen, in the place of H3. Two kinds: every 413, and the four that say the change could not be built (decision 65).

const OF_THE_EDIT: [string, Reply, string][] = [
  ['413 payload_too_large', { status: 413, body: fixtures.refusals.payload_too_large }, BY['413'].payload_too_large.text],
  ['413 review_state_too_large', { status: 413, body: fixtures.refusals.review_state_too_large }, BY['413'].review_state_too_large.text],
  ...(['render_failed', 'placeholder_unfilled', 'pinned_line_missing', 'block_not_found'] as const).map(
    (code): [string, Reply, string] => [`422 ${code}`, refusal(422, code), BY['422'][code].text]),
];

/** The first entry's dose changed, confirmed, and refused: the refusal is the unit's one alert. */
async function doseRefused(reply: Reply, says: string): Promise<{ api: FakeApi; was: string }> {
  const api = await openReview(viewOf('fresh'));
  press(meds(), M.buttons.edit_medicines);
  const was = box(0, FIELDS.dose).value;
  type(0, FIELDS.dose, 'SYNTHETIC-DOSE');
  await confirmList(api, reply);
  expect(alerts()).toEqual([says]);
  return { api, was };
}

/** The three marked entries of `fresh` ticked in the open editor, and nothing else done: Discard changes keeps the
 *  ticks, so it leaves the list as it was. */
async function ticksRefused(reply: Reply, says: string, ticked = [1, 2, 3]): Promise<FakeApi> {
  const api = await openReview(viewOf('fresh'));
  press(meds(), M.buttons.edit_medicines);
  for (const n of ticked) tick(n);
  await confirmList(api, reply);
  expect(alerts()).toEqual([says]);
  return api;
}
const ticks = () => [1, 2, 3].map((n) => (within(entry(n)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement).checked);

describe('re-check 4, finding 2: a refusal about the edit that was sent goes with that edit, on the medicines list', () => {
  describe.each(OF_THE_EDIT)('%s', (_name, reply, says) => {
    it('Codex\u2019s steps: the dose restored, then Discard changes: it is gone at the first, and H3 shows with its mark', async () => {
      const { api, was } = await doseRefused(reply, says);
      type(0, FIELDS.dose, was);
      expect(alerts()).toEqual([H3]);
      press(meds(), M.buttons.discard_changes);
      expect(editorOpen()).toBe(false);
      expect(alerts()).toEqual([H3]);
      expect(dismissals()).toHaveLength(1);
      expect([api.posts().length, api.gets().length]).toEqual([1, 1]);       // nothing is sent or read for it
    });

    it('Discard changes with the dose still changed: gone, and H3 shows', async () => {
      await doseRefused(reply, says);
      press(meds(), M.buttons.discard_changes);
      expect(alerts()).toEqual([H3]);
      expect(dismissals()).toHaveLength(1);
    });

    it('Discard changes that leaves the list as it was (only ticks were given): gone all the same', async () => {
      await ticksRefused(reply, says);
      press(meds(), M.buttons.discard_changes);
      expect(ticks()).toEqual([true, true, true]);                           // the same list, on the screen
      expect(alerts()).toEqual([H3]);
      expect(dismissals()).toHaveLength(1);
    });

    it('the view read again: gone, as every sentence about what was sent', async () => {
      const view = viewOf('fresh');
      const api = await openReview(view);
      api.onPostReview = () => 'network';                                    // the advice, answered with nothing: H2
      const advice = screen.getByRole('region', { name: M.advice.heading });
      press(advice, M.buttons.reject);
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      await settle();
      press(meds(), M.buttons.edit_medicines);
      type(0, FIELDS.dose, 'SYNTHETIC-DOSE');
      await confirmList(api, reply);
      expect(alerts()).toEqual([says]);
      fireEvent.click(screen.getByRole('button', { name: M.buttons.try_again }));
      await waitFor(() => expect(api.gets().length).toBeGreaterThan(2));
      await settle();
      expect(alerts()).toEqual([H3]);
    });

    it('the control: it stays while the list is as it was sent (the attestation ticked again)', async () => {
      await doseRefused(reply, says);
      fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
      expect(alerts()).toEqual([says]);
    });
  });

  // Still true of the list on the screen, so Discard changes that leaves that list as it was does not clear them
  // (decision 65, ruling 4).
  const OF_THE_LIST: [string, Reply, string][] = [
    ['marks_unresolved', refusal(409, 'marks_unresolved', { entries: [3] }),
      fmt(M.review.marks_unresolved_one, { names: 'paracetamol (entry 4)' })],
    ['status_contradicts_entries', refusal(409, 'status_contradicts_entries', { reason: 'listed_without_entries', entries: [] }),
      M.review.reasons.listed_without_entries],
    ['edit_invalid naming a box', refusal(422, 'edit_invalid', { entry: 3, field: 'dose' }),
      fmt(M.review.edit_invalid.entry_field, { ...LIMIT_VARS, field: FIELDS.dose, n: 4 })],
  ];
  it.each(OF_THE_LIST)('partner: %s stays through Discard changes that leaves the list as it was, and goes when the list changes', async (_name, reply, says) => {
    await ticksRefused(reply, says, [1, 2]);                                 // some of the marked entries, not the last
    press(meds(), M.buttons.discard_changes);
    expect(ticks()).toEqual([true, true, false]);
    expect(alerts()).toEqual([says]);
    tick(3);
    expect(alerts()).toEqual([H3]);
  });

  // About the request alone, or the unit's count: nothing done to the list makes it untrue (decision 58).
  const STAYS: [string, Reply, string][] = [
    ['409 review_limit', refusal(409, 'review_limit'), BY['409'].review_limit.text],
    ['400 bad_request', refusal(400, 'bad_request'), BY['400'].bad_request.text],
    ['422 edit_invalid with a field that is not an entry\u2019s', refusal(422, 'edit_invalid', { field: 'entries' }), M.review.edit_invalid.other],
  ];
  it.each(STAYS)('partner: %s stays through both', async (_name, reply, says) => {
    const { was } = await doseRefused(reply, says);
    type(0, FIELDS.dose, was);
    expect(alerts()).toEqual([says]);
    press(meds(), M.buttons.discard_changes);
    expect(alerts()).toEqual([says]);
  });
});

// ---- A1, finding 1 --------------------------------------------------------------------------------------------------
// CLASS: what the draft says of one medicine (its marks, its warnings, its citations) shown under another medicine's
// name, because the clinician changed the name: not saved yet, or saved. The marks and the evidence stay, and one new
// sentence (H7, decision 63) says whose they are.

const H7 = (drug: string) => `The draft wrote this entry for ${drug}. Any warning or citation from the draft below is about ${drug}.`;
const H7_BEGINS = 'The draft wrote this entry for ';
const TWICE = 'This medicine is in the list more than once.';
const DISAGREE = 'The notes disagree about this medicine.';
const CITED = 'What the draft cited from the notes';

const text = (n: number) => entry(n).textContent as string;
const count = (whole: string, part: string) => whole.split(part).length - 1;
/** These, each once, in this order down the entry. */
function inOrder(n: number, ...parts: string[]): void {
  const at = parts.map((p) => { expect([p, count(text(n), p)]).toEqual([p, 1]); return text(n).indexOf(p); });
  expect(at).toEqual([...at].sort((a, b) => a - b));
}
const edit = () => press(meds(), M.buttons.edit_medicines);
const rename = (n: number, name: string) => type(n, FIELDS.drug, name);
const entries = (v: ReviewView) => v.units[UNIT_5A].entries;

describe('re-check 4, finding 1: what the draft says of one medicine is not shown as another\u2019s', () => {
  it('Codex\u2019s steps: amoxicillin removed and ramipril renamed amoxicillin, not saved: H7 stands above the mark, the reason and the citations', async () => {
    await openReview(viewOf('fresh'));
    edit();
    press(entry(0), M.buttons.remove_entry);
    rename(1, 'amoxicillin');
    inOrder(1, 'Entry 1: amoxicillin', H7('ramipril'), M.medicines.marked_entry, DISAGREE, CITED, '"ramipril 5mg OD"');
    expect(count(meds().textContent as string, H7_BEGINS)).toBe(1);          // no other entry says it, the removed one included
  });

  it('a confirmed entry renamed: H7 stands above its fail-safe reason and its citation', async () => {
    await openReview(viewOf('medicines_edited'));
    edit();
    rename(3, 'invented-other');
    inOrder(3, 'Entry 4: invented-other', H7('paracetamol'), M.medicines.failsafe.documented_cite_not_naming_drug, CITED);
  });

  it('the same, renamed to a name already in the list: "more than once" is about the name now in the box, and stands above H7', async () => {
    await openReview(viewOf('medicines_edited'));
    edit();
    rename(3, 'zyxoprine');
    inOrder(3, 'Entry 4: zyxoprine', TWICE, H7('paracetamol'), M.medicines.failsafe.documented_cite_not_naming_drug, CITED);
    inOrder(2, 'Entry 3: zyxoprine', TWICE, CITED);                           // the other of the pair keeps its own name
    expect(text(2)).not.toContain(H7_BEGINS);
  });

  it('a marked entry renamed to a name already in the list: above H7, and so above the mark', async () => {
    await openReview(viewOf('fresh'));
    edit();
    rename(1, 'amoxicillin');
    inOrder(1, 'Entry 2: amoxicillin', TWICE, H7('ramipril'), DISAGREE, CITED);
  });

  it('partner: with no other name on it, "more than once" stays where it was, below the mark', async () => {
    await openReview(viewOf('two_alike'));
    for (const n of [1, 2]) expect(text(n)).not.toContain(H7_BEGINS);
    inOrder(2, 'Entry 3: ramipril', M.medicines.marked_entry, TWICE, CITED);
    edit();
    inOrder(2, 'Entry 3: ramipril', M.medicines.marked_entry, TWICE, CITED);
  });

  it('a cleared name is another name', async () => {
    await openReview(viewOf('fresh'));
    edit();
    rename(1, '');
    inOrder(1, 'Entry 2', H7('ramipril'), DISAGREE, CITED);
    rename(1, '   ');
    inOrder(1, 'Entry 2', H7('ramipril'), DISAGREE, CITED);
  });

  it('a rename already SAVED: the draft\u2019s citations stand under H7, with the editor closed', async () => {
    const view = viewOf('renamed');
    expect(entries(view)[0]).toMatchObject({ drug: 'amoxicillin', clinician: 'edited' });
    await openReview(view);
    inOrder(0, 'Entry 1: amoxicillin', M.medicines.state_edited, H7('ramipril'), CITED, '"ramipril 5mg OD"');
    expect(count(meds().textContent as string, H7_BEGINS)).toBe(1);
  });

  it('a saved rename edited again: H7 still names the draft\u2019s medicine, goes when its name is typed back, and comes back on Discard changes', async () => {
    await openReview(viewOf('renamed'));
    edit();
    inOrder(0, H7('ramipril'), CITED);
    rename(0, 'invented-third');
    inOrder(0, 'Entry 1: invented-third', H7('ramipril'), CITED);
    rename(0, 'ramipril');
    expect(text(0)).not.toContain(H7_BEGINS);
    press(meds(), M.buttons.discard_changes);
    inOrder(0, 'Entry 1: amoxicillin', H7('ramipril'), CITED);
  });

  it.each([
    ['case', 'RamiPRIL', false], ['outer spaces', '  ramipril  ', false], ['a space Python strips and the browser does not', 'ramipril\u0085', false],
    ['a mark the browser strips and Python does not', 'ramipril\ufeff', true], ['an inner space', 'rami pril', true],
  ] as const)('names are compared as the duplicate check compares them: %s', async (_name, typed, differs) => {
    await openReview(viewOf('fresh'));
    edit();
    rename(1, typed);
    expect(text(1).includes(H7('ramipril'))).toBe(differs);
    expect(text(1).includes(H7_BEGINS)).toBe(differs);
  });

  it('a name no clinician could have typed is drawn in H7 as the heading draws it', async () => {
    await openReview(viewOf('same_names'));
    expect(text(1)).toContain('Entry 2: Example\u2409SR');
    expect(text(1)).not.toContain(H7_BEGINS);
    edit();
    rename(1, 'Example SR');
    inOrder(1, 'Entry 2: Example SR', H7('Example\u2409SR'), CITED);
  });

  it('an entry whose citations block shows only "The draft cited no line" says it too (decision 65, ruling 2)', async () => {
    const view = viewOf('fresh');
    Object.assign(entries(view)[0], { cites: [], cites_omitted: 0 });
    await openReview(view);
    edit();
    rename(0, 'invented-other');
    inOrder(0, H7('amoxicillin'), CITED, M.medicines.cites_none);
  });

  it('partners: not on an untouched list, an entry with another value changed, an entry added by hand, nor a removed one', async () => {
    await openReview(viewOf('fresh'));
    expect(meds().textContent).not.toContain(H7_BEGINS);
    edit();
    type(1, FIELDS.dose, 'SYNTHETIC-DOSE');
    press(meds(), M.buttons.add_entry);
    rename(4, 'invented-added');
    expect(meds().textContent).not.toContain(H7_BEGINS);
    rename(2, 'invented-other');
    expect(count(meds().textContent as string, H7_BEGINS)).toBe(1);
    press(entry(2), M.buttons.remove_entry);
    expect(meds().textContent).not.toContain(H7_BEGINS);
    press(entry(2), M.buttons.put_back);
    inOrder(2, 'Entry 3: invented-other', H7('zyxoprine'), CITED);
  });

  it('a finished review draws no medicines list, so nothing the draft said of an entry is there to misname', async () => {
    for (const name of ['finalised_all', 'named_twice_finished'] as const) {
      const view = viewOf(name);
      expect(view.finalised).toBe(true);
      await openReview(view);
      expect(screen.queryByRole('region', { name: M.medicines.heading })).toBeNull();
      for (const said of [H7_BEGINS, CITED, TWICE]) expect(document.body.textContent).not.toContain(said);
      cleanup();
    }
  });

  it('a view is read only if each entry the draft wrote names its medicine, and no added one does', () => {
    const read = (change: (e: Record<string, unknown>[]) => void) => {
      const view = viewOf('named_twice');
      change(entries(view) as unknown as Record<string, unknown>[]);
      return readView(view, view.job_id) !== null;
    };
    expect(read(() => undefined)).toBe(true);
    expect(entries(viewOf('named_twice')).map((e) => e.draft_drug)).toEqual(['amoxicillin', 'ramipril', 'zyxoprine', 'paracetamol', null]);
    expect(read((e) => { delete e[1].draft_drug; })).toBe(false);
    expect(read((e) => { e[1].draft_drug = null; })).toBe(false);
    expect(read((e) => { e[1].draft_drug = 7; })).toBe(false);
    expect(read((e) => { e[4].draft_drug = 'invented'; })).toBe(false);
    expect(read((e) => { delete e[4].draft_drug; })).toBe(false);
  });
});

// ---- TI-W10-68 (decision 65, ruling 3) ------------------------------------------------------------------------------
// CLASS: a warning about the list as it now stands, hidden with an entry's own checks. Ruling 11 (5 Dec 2026) hides the
// checks of an entry changed or added by hand, because they describe values that are no longer there. "This medicine is
// in the list more than once." describes the list, and the view works it out for these entries too (decision 44).

describe('TI-W10-68: one name in the list twice, both entries changed or added by hand', () => {
  const says = () => entries(viewOf('named_twice')).map((_, n) => count(text(n), TWICE));

  it('saved, with the editor closed: each says it, once, and no other entry does', async () => {
    const view = viewOf('named_twice');
    expect(entries(view).map((e) => [e.clinician, e.checks.length])).toEqual(
      [['edited', 1], ['confirmed', 0], ['confirmed', 0], ['confirmed', 0], ['added', 1]]);
    await openReview(view);
    expect(says()).toEqual([1, 0, 0, 0, 1]);
  });

  it.each([['edited', 'edited'], ['edited', 'added'], ['added', 'added']] as const)('%s and %s: both say it', async (first, second) => {
    const view = viewOf('named_twice');
    const list = entries(view);
    for (const [e, how] of [[list[0], first], [list[4], second]] as const) {
      e.clinician = how;
      if (how === 'added') Object.assign(e, { entry_id: null, draft_drug: null, cites: [], cites_omitted: 0 });
      else if (e.entry_id === null) Object.assign(e, { entry_id: 'reconciliation.4', draft_drug: 'invented-fifth' });
    }
    await openReview(view);
    expect(says()).toEqual([1, 0, 0, 0, 1]);
  });

  it('every other check, and every fail-safe reason, stays hidden on such an entry (ruling 11)', async () => {
    const view = viewOf('named_twice');
    for (const n of [0, 4]) {
      entries(view)[n].checks = Object.keys(M.medicines.checks);
      entries(view)[n].failsafe_reasons = Object.keys(M.medicines.failsafe);
    }
    await openReview(view);
    expect(says()).toEqual([1, 0, 0, 0, 1]);
    const hidden = [...Object.values(M.medicines.checks), ...Object.values(M.medicines.failsafe)].filter((x) => x !== TWICE);
    for (const n of [0, 4]) expect(hidden.filter((x) => text(n).includes(x))).toEqual([]);
  });

  it('with the editor open it follows the rows on the screen, once on an entry; Discard changes brings back the saved list\u2019s', async () => {
    await openReview(viewOf('named_twice'));
    edit();
    expect(says()).toEqual([1, 0, 0, 0, 1]);
    rename(4, 'invented-other');
    expect(says()).toEqual([0, 0, 0, 0, 0]);
    rename(4, ' RAMIPRIL ');
    expect(says()).toEqual([0, 1, 0, 0, 1]);
    press(entry(1), M.buttons.remove_entry);
    expect(says()).toEqual([0, 0, 0, 0, 0]);
    press(meds(), M.buttons.discard_changes);
    expect(says()).toEqual([1, 0, 0, 0, 1]);
  });

  it('it is drawn as on an entry the clinician only confirmed, and above H7 where both show', async () => {
    const view = viewOf('named_twice');
    entries(view)[1].checks = ['duplicate_drug'];                          // confirmed unchanged: shown before this round too
    await openReview(view);
    const drawn = (n: number) => Array.from(entry(n).querySelectorAll('ul.checks'), (ul) => ul.outerHTML);
    expect(drawn(1)).toHaveLength(1);
    expect(drawn(4)).toEqual(drawn(1));
    expect(drawn(0)).toEqual(drawn(1));
    inOrder(0, 'Entry 1: quvalimab', TWICE, H7('amoxicillin'), CITED);     // a renamed entry
    edit();
    inOrder(0, 'Entry 1: quvalimab', TWICE, H7('amoxicillin'), CITED);
  });
  // (A finished review draws no medicines list, for these entries as for untouched ones: finding 1's test above.)
});
