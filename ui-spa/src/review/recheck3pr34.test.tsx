import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, deferred, fixtures, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi } from '../test/harness';
import { shown } from './hidden';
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

// ---- A1, finding 2 --------------------------------------------------------------------------------------------------
// CLASS: a sentence about what the screen shows, or what happened to an editor, shown when that is not so on screen.

const REFRESH = {
  'refused as stale': { reply: STALE, said: M.review.by_status['409'].stale.text },
  'refused, a record exists': {
    reply: { status: 409, body: { ok: false, error: 'review_record_exists' } }, said: M.review.by_status['409'].review_record_exists.text,
  },
  'given no answer': { reply: 'network' as const, said: M.review.lost.unknown },
  'answered 500': { reply: { status: 500, body: {} }, said: M.review.failed.unknown },
};
const answers = Object.entries(REFRESH).map(([name, r]) => [name, r] as const);
const list = () => region(M.medicines.heading);
const entryAt = (i: number) => list().querySelectorAll('li.entry')[i] as HTMLElement;
const field = (i: number, name: string) => within(entryAt(i)).getByRole('textbox', { name }) as HTMLInputElement;
const changeWord = (i: number) => within(entryAt(i)).getByRole('combobox', { name: M.medicines.tag_label }) as HTMLSelectElement;
const FIELDS = M.medicines.fields;

/** The unit's Reject answered with `reply`; the read after it brings the next revision. */
async function refused(reply: (typeof REFRESH)[keyof typeof REFRESH]['reply'], area: () => HTMLElement, tab: DocKey) {
  const base = viewOf('two_documents_decided');
  const api = await openReview(base);
  await openTab(TITLES[tab]);
  api.views[base.job_id] = next(base);
  api.onPostReview = () => reply;
  click(area(), M.buttons.reject);
  await waitFor(() => expect(api.posts()).toHaveLength(1));
  await settle();
  return api;
}

describe('re-check 3, finding 2: "The screen shows what is recorded" only while it does', () => {
  it.each(answers)('the GP letter, %s: the sentence goes while its editor holds a change, and the mark\u2019s own sentence stays', async (_n, r) => {
    await refused(r.reply, () => controls('part_b'), 'part_b');
    const panel = () => region(TITLES.part_b).textContent;
    expect(panel()).toContain(r.said);
    click(controls('part_b'), M.buttons.edit_document);
    expect(panel()).toContain(r.said);                                     // nothing changed: still what is recorded
    const opened = docBox('part_b').value;
    change(docBox('part_b'), `${opened}\nSYNTHETIC-LOCAL`);
    expect(panel()).not.toContain(r.said);
    expect(panel()).toContain(M.screen.redecide_document);
    change(docBox('part_b'), opened);                                      // undone
    expect(panel()).toContain(r.said);
    change(docBox('part_b'), `${opened}\nSYNTHETIC-LOCAL`);
    click(controls('part_b'), M.buttons.close_editor);
    expect(panel()).toContain(r.said);
  });

  it.each(answers)('the medicines list, %s: the same', async (_n, r) => {
    await refused(r.reply, list, 'part_a');
    expect(list().textContent).toContain(r.said);
    click(list(), M.buttons.edit_medicines);
    expect(list().textContent).toContain(r.said);
    const dose = field(1, FIELDS.dose).value;
    change(field(1, FIELDS.dose), '7.5mg');
    expect(list().textContent).not.toContain(r.said);
    expect(list().textContent).toContain(M.medicines.redecide);
    change(field(1, FIELDS.dose), dose);
    expect(list().textContent).toContain(r.said);
    click(entryAt(1), M.buttons.remove_entry);
    expect(list().textContent).not.toContain(r.said);
    click(list(), M.buttons.discard_changes);
    expect(list().textContent).toContain(r.said);
  });

  it.each(answers)('the safety-net advice, %s: the same', async (_n, r) => {
    await refused(r.reply, advice, 'part_a');
    expect(advice().textContent).toContain(r.said);
    click(advice(), M.buttons.edit_advice);
    expect(advice().textContent).toContain(r.said);
    const opened = adviceBox().value;
    change(adviceBox(), `${opened} SYNTHETIC-LOCAL`);
    expect(advice().textContent).not.toContain(r.said);
    expect(advice().textContent).toContain(M.advice.redecide);
    change(adviceBox(), opened);
    expect(advice().textContent).toContain(r.said);
    change(adviceBox(), `${opened} SYNTHETIC-LOCAL`);
    click(advice(), M.buttons.close_editor);
    expect(advice().textContent).toContain(r.said);
  });

  it('PART A shows the list, the advice and the summary: a change in any one of them ends the sentence of another', async () => {
    const said = REFRESH['refused as stale'].said;
    await refused(STALE, advice, 'part_a');
    click(list(), M.buttons.edit_medicines);
    change(field(1, FIELDS.dose), '7.5mg');
    expect(document.body.textContent).not.toContain(said);
    click(list(), M.buttons.discard_changes);
    expect(advice().textContent).toContain(said);
    click(controls('part_a'), M.buttons.edit_document);
    change(docBox('part_a'), `${docBox('part_a').value}\nSYNTHETIC-LOCAL`);
    expect(document.body.textContent).not.toContain(said);
    click(controls('part_a'), M.buttons.close_editor);
    expect(advice().textContent).toContain(said);
  });

  it('partner: a change open in another document is not on this screen, and ends nothing here', async () => {
    const said = REFRESH['refused as stale'].said;
    await refused(STALE, () => controls('part_b'), 'part_b');
    await openTab(TITLES.part_c);
    click(controls('part_c'), M.buttons.edit_document);
    change(docBox('part_c'), `${docBox('part_c').value}\nSYNTHETIC-LOCAL`);
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).textContent).toContain(said);
  });
});

// ---- A1, finding 3 --------------------------------------------------------------------------------------------------

describe('re-check 3, finding 3: "This editor closed" is said when the editor has closed, the read after it still out', () => {
  /** `send` is refused as stale and the read that follows is held; then what `then` checks, before it and after it. */
  async function heldRead(open: () => string, send: () => void, then: (typed: string) => void) {
    const base = viewOf('two_documents_decided');
    const api = await openReview(base);
    const typed = open();
    const answer = deferred();
    api.onPostReview = () => STALE;
    api.onGetReview = () => answer.promise;
    send();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(api.gets()).toHaveLength(2);                                    // the read is out, and not answered
    then(typed);
    await act(async () => answer.resolve({ status: 200, body: next(base) }));
    await settle();
    then(typed);
  }

  it('the discharge summary, open while the advice\u2019s rejection is refused', async () => {
    await heldRead(() => {
      click(controls('part_a'), M.buttons.edit_document);
      change(docBox('part_a'), `${docBox('part_a').value}\nSYNTHETIC-LOCAL`);
      return docBox('part_a').value;
    }, () => click(advice(), M.buttons.reject), (typed) => {
      expect(region(TITLES.part_a).textContent).toContain(DISPLACED);
      expect(screen.queryByRole('textbox', { name: TITLES.part_a })).toBeNull();
      expect(region(TITLES.part_a).querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    });
  });

  it('the safety-net advice, open while the medicines list\u2019s rejection is refused', async () => {
    await heldRead(() => {
      click(advice(), M.buttons.edit_advice);
      change(adviceBox(), 'Return if the SYNTHETIC cough gets worse.');
      return adviceBox().value;
    }, () => click(list(), M.buttons.reject), (typed) => {
      expect(advice().textContent).toContain(DISPLACED);
      expect(within(advice()).queryByLabelText(M.advice.box_label)).toBeNull();
      expect(asideIn(advice())).toBe(typed);
    });
  });

  it('the medicines list, open while the advice\u2019s rejection is refused: its changes are dropped, and are not left on screen', async () => {
    await heldRead(() => {
      click(list(), M.buttons.edit_medicines);
      change(field(1, FIELDS.dose), '7.5mg');
      return '';
    }, () => click(advice(), M.buttons.reject), () => {
      expect(within(list()).queryAllByRole('textbox')).toHaveLength(0);
      expect(button(list(), M.buttons.edit_medicines)).toBeTruthy();
    });
  });

  it('the GP letter, sent from its own editor: its text is in one place, set aside', async () => {
    await heldRead(() => {
      fireEvent.click(screen.getByRole('tab', { name: TITLES.part_b }));
      click(controls('part_b'), M.buttons.edit_document);
      change(docBox('part_b'), `${docBox('part_b').value}\nSYNTHETIC-LOCAL`);
      fireEvent.click(tickBox(controls('part_b'), M.screen.attest_document));
      return docBox('part_b').value;
    }, () => click(controls('part_b'), M.buttons.confirm_document), (typed) => {
      expect(screen.queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
      expect(asideIn(region(TITLES.part_b))).toBe(typed);
    });
  });
});

// ---- A1, decision 61's rulings 3 and 4: the medicines rows ------------------------------------------------------------

const CHECKS = M.medicines.checks;
/** The invented list with checks on two entries, open for editing: ramipril (entry 1) is "decreased" with no earlier
 *  dose, and zyxoprine (entry 2) is "continued" with one. */
async function withChecks(clinician: null | 'confirmed') {
  const view = viewOf('two_documents_decided');
  const [, ramipril, zyxoprine] = view.units.reconcile_medications.entries;
  Object.assign(ramipril, { clinician, previous_dose: null, checks: ['previous_missing'] });
  Object.assign(zyxoprine, { clinician, previous_dose: '5mg', checks: ['previous_on_unchanged_tag'] });
  await openReview(view);
  expect(entryAt(1).textContent).toContain(CHECKS.previous_missing);
  expect(entryAt(2).textContent).toContain(CHECKS.previous_on_unchanged_tag);
  click(list(), M.buttons.edit_medicines);
}

describe('re-check 3, decision 61, ruling 3: a warning about an entry\u2019s boxes is there exactly while it is true of them', () => {
  it.each([null, 'confirmed'] as const)('"the earlier dose is missing" (entry recorded as %s)', async (clinician) => {
    await withChecks(clinician);
    const said = () => entryAt(1).textContent?.includes(CHECKS.previous_missing);
    expect(said()).toBe(true);
    change(field(1, FIELDS.dose), '7.5mg');                                // another value: still true
    expect(said()).toBe(true);
    change(changeWord(1), 'increased');                                    // still true: Increased, and no earlier dose
    expect(said()).toBe(true);
    change(field(1, FIELDS.previous_dose), '5mg');                         // put right
    expect(said()).toBe(false);
    change(field(1, FIELDS.previous_dose), ' \u3000');                     // blank, as the server reads it
    expect(said()).toBe(true);
    change(changeWord(1), 'changed');                                      // the server asks this of two change words only
    expect(said()).toBe(false);
    change(changeWord(1), 'decreased');
    expect(said()).toBe(true);
    change(changeWord(1), 'continued');
    click(list(), M.buttons.discard_changes);
    expect(said()).toBe(true);
  });

  it.each([null, 'confirmed'] as const)('"An earlier dose or frequency is given" (entry recorded as %s)', async (clinician) => {
    await withChecks(clinician);
    const said = () => entryAt(2).textContent?.includes(CHECKS.previous_on_unchanged_tag);
    expect(said()).toBe(true);
    change(field(2, FIELDS.dose), '20mg');
    change(changeWord(2), 'stopped');                                      // still not a change word
    expect(said()).toBe(true);
    for (const word of ['increased', 'decreased', 'changed']) {
      change(changeWord(2), word);
      expect(said()).toBe(false);
    }
    change(changeWord(2), 'continued');
    expect(said()).toBe(true);
    change(field(2, FIELDS.previous_dose), '');
    expect(said()).toBe(false);
    change(field(2, FIELDS.previous_frequency), 'BD');                     // the other box is enough
    expect(said()).toBe(true);
  });

  it('for every change word, and boxes blank and not blank as Python reads them, both agree with step 5a\u2019s own answer', async () => {
    const view = viewOf('two_documents_decided');
    Object.assign(view.units.reconcile_medications.entries[1], { checks: ['previous_missing', 'previous_on_unchanged_tag'] });
    await openReview(view);
    click(list(), M.buttons.edit_medicines);
    expect(fixtures.row_checks).toHaveLength(105);                         // 7 change words, 5 doses, 3 frequencies
    for (const c of fixtures.row_checks) {
      change(changeWord(1), c.tag);
      change(field(1, FIELDS.previous_dose), shown(c.previous_dose));      // as the box draws it
      change(field(1, FIELDS.previous_frequency), shown(c.previous_frequency));
      const said = (['previous_missing', 'previous_on_unchanged_tag'] as const).filter((k) => entryAt(1).textContent?.includes(CHECKS[k]));
      expect({ ...c, checks: said }).toEqual(c);
    }
  });

  it('partner: no warning appears that the view did not give', async () => {
    const view = viewOf('two_documents_decided');
    await openReview(view);
    click(list(), M.buttons.edit_medicines);
    change(field(1, FIELDS.previous_dose), '');                            // decreased, no earlier dose
    change(field(2, FIELDS.previous_dose), '5mg');                         // continued, an earlier dose
    expect(list().textContent).not.toContain(CHECKS.previous_missing);
    expect(list().textContent).not.toContain(CHECKS.previous_on_unchanged_tag);
  });

  it('"Found in" names only the boxes that still hold what the draft wrote, and the entry stays marked', async () => {
    await openReview(viewOf('held_entries'));
    click(list(), M.buttons.edit_medicines);
    const opening = M.medicines.marks.not_typable.split('{')[0];
    const found = (...names: string[]) => expect(entryAt(1).textContent).toContain(`Found in: ${names.join(', ')}.`);
    found(FIELDS.frequency, FIELDS.previous_dose);
    const drafted = field(1, FIELDS.frequency).value;
    change(field(1, FIELDS.dose), '7.5mg');                                // a box it does not name
    found(FIELDS.frequency, FIELDS.previous_dose);
    change(field(1, FIELDS.frequency), 'OD');
    found(FIELDS.previous_dose);
    change(field(1, FIELDS.previous_dose), '5mg');
    expect(entryAt(1).textContent).not.toContain(opening);
    expect(entryAt(1).textContent).toContain(M.medicines.marked_entry_not_typable);
    expect(within(entryAt(1)).queryAllByRole('checkbox')).toHaveLength(0);                 // still no confirm tick
    expect(entryAt(0).textContent).toContain(`Found in: ${FIELDS.dose}.`);                 // another entry's is its own
    change(field(1, FIELDS.frequency), drafted);                           // the drafted value again, to the letter
    found(FIELDS.frequency);
    click(list(), M.buttons.discard_changes);
    found(FIELDS.frequency, FIELDS.previous_dose);
  });
});

describe('re-check 3, decision 61, ruling 4: "Confirmed by you" in an entry\u2019s heading only beside the confirmed values', () => {
  const heading = (i: number) => entryAt(i).querySelector('.entry-head')?.textContent;

  it.each([['drug', 'Ramiprilat'], ['dose', '7.5mg'], ['previous_frequency', 'BD']] as const)('the %s changed, undone, and closed', async (name, value) => {
    await openReview(viewOf('two_documents_decided'));
    expect(heading(1)).toContain(M.medicines.state_confirmed);
    click(list(), M.buttons.edit_medicines);
    expect(heading(1)).toContain(M.medicines.state_confirmed);             // open, and nothing changed
    const before = field(1, FIELDS[name]).value;
    change(field(1, FIELDS[name]), value);
    expect(heading(1)).not.toContain(M.medicines.state_confirmed);
    expect(heading(2)).toContain(M.medicines.state_confirmed);             // another entry's is its own
    change(field(1, FIELDS[name]), before);
    expect(heading(1)).toContain(M.medicines.state_confirmed);
    change(field(1, FIELDS[name]), value);
    click(list(), M.buttons.discard_changes);
    expect(heading(1)).toContain(M.medicines.state_confirmed);
  });

  it('the change word, the same', async () => {
    await openReview(viewOf('two_documents_decided'));
    click(list(), M.buttons.edit_medicines);
    change(changeWord(1), 'increased');
    expect(heading(1)).not.toContain(M.medicines.state_confirmed);
    change(changeWord(1), 'decreased');
    expect(heading(1)).toContain(M.medicines.state_confirmed);
  });

  it('partner: "Changed by you" and "Added by you" stay while their entries are changed again', async () => {
    await openReview(viewOf('medicines_edited'));
    click(list(), M.buttons.edit_medicines);
    change(field(0, FIELDS.dose), '125mg');
    change(field(4, FIELDS.dose), '20mg');
    expect(heading(0)).toContain(M.medicines.state_edited);
    expect(heading(4)).toContain(M.medicines.state_added);
  });
});
