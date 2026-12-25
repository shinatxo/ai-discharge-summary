import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { FakeBroadcastChannel } from '../test/channel';
import { FakeApi, NOTES, TITLES, deferred, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { Reply, ViewName } from '../test/harness';
import * as drafts from './drafts';
import { M } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex re-check 1 on PR #22 (at 1877bf9): nine findings, each fixed as its class (the
 * CSO's rulings 1 to 8 of 5 Dec 2026). The test ids (T1.1 ...) are the rows of the tables
 * in the PR body. Each finding was first reproduced here as a failing test.
 */

function later(of: ReviewView, name: ViewName): ReviewView {
  const next = viewOf(name);
  next.job_id = of.job_id;
  return next;
}
function bumped(view: ReviewView, change: (v: ReviewView) => void = () => undefined, by = 1): ReviewView {
  const next = structuredClone(view);
  next.review_rev += by;
  change(next);
  return next;
}

const panel = (doc: DocKey) => screen.getByRole('region', { name: TITLES[doc] });
const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const editor = (doc: DocKey) => within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
const adviceBox = () => within(advice()).getByLabelText('Advice for this patient') as HTMLTextAreaElement;
/** Every alert in `area`, by its sentence, in the order shown (decision 48; Codex re-check 1, re-check 10). */
const alertsIn = (area: HTMLElement) => within(area).queryAllByRole('alert').map((a) => (a.querySelector('p') ?? a).textContent ?? '');
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const body = (api: FakeApi, i = 0) => api.posts()[i].body as Record<string, unknown> & { edit?: Record<string, unknown> };
const alerts = () => screen.queryAllByRole('alert').map((a) => a.textContent ?? '');
const entry = (i: number) => medicines().querySelectorAll('.entry')[i] as HTMLElement;
const entryTick = (i: number) => within(entry(i)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement;
const ULID_A = '01HZZZAAAAAAAAAAAAAAAAAAA1';

const TYPED = 'This is what you typed. Check the screen above to see whether it was saved.';
const LOST = {
  unknown: 'The connection failed. The screen shows what is recorded. Check it before you make the change again.',
};
const FAILED = {
  unknown: 'The server did not answer clearly. The screen shows what is recorded. Check it before you make the change again.',
};
const VERSION = 'These drafts cannot be shown, because this screen and the server are at different versions. Reload the page and start a new generation, or write the documents by hand.';
const NO_ANSWER = 'No answer came back. Press Generate drafts again. Keep the same notes and label. If a generation started, retrying within 24 hours opens it. After 24 hours a retry may start another generation.';
const UNCERTAIN = 'The server did not answer clearly, so the generation may have started. It will not appear in this list. Press Generate drafts again to start a new one.';
const COULD_NOT_START = 'The generation could not be started. Press Generate drafts again.';

async function typeInDocument(doc: DocKey, change: (text: string) => string): Promise<string> {
  await openTab(TITLES[doc]);
  fireEvent.click(button(own(doc), 'Edit document'));
  const typed = change(editor(doc).value);
  fireEvent.change(editor(doc), { target: { value: typed } });
  return typed;
}
const nothingSaysNotRecorded = () => {
  expect(document.body.textContent).not.toMatch(/was not recorded/);
  expect(document.body.textContent).not.toContain('It was not saved');
};

// =============================================================================================
// Ruling 1 (finding 1): a tick is bound to what it was given against
// =============================================================================================

describe('T1 (finding 1): an entry tick lasts only while the entry is as it was when ticked', () => {
  const RAMIPRIL = 1;                                   // a marked entry of the fresh view
  const open = () => fireEvent.click(button(medicines(), 'Edit medicines'));
  const discard = () => fireEvent.click(button(medicines(), 'Discard changes'));
  const field = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;

  it('T1.1 Codex\'s sequence: change the dose, tick, discard: the tick does not move to the original dose', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved });
    open();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '10mg' } });
    fireEvent.click(entryTick(RAMIPRIL));
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    discard();
    expect(entryTick(RAMIPRIL).checked).toBe(false);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    // Nothing on screen differs from the view, so it is an accept; no entry is sent as confirmed.
    expect(body(api)).toEqual({ unit: UNIT_5A, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[UNIT_5A].sha256, contract: M.rules.contract });
  });

  it.each(['Medicine', 'Dose', 'Route', 'Frequency', 'Previous dose', 'Previous frequency'])(
    'T1.2 tick, then change the %s: the tick is cleared', async (label) => {
      await openReview(viewOf('fresh'));
      open();
      fireEvent.click(entryTick(RAMIPRIL));
      fireEvent.change(field(RAMIPRIL, label), { target: { value: 'something else' } });
      expect(entryTick(RAMIPRIL).checked).toBe(false);
    });

  it('T1.2 tick, then change the tag: the tick is cleared', async () => {
    await openReview(viewOf('fresh'));
    open();
    fireEvent.click(entryTick(RAMIPRIL));
    fireEvent.change(within(entry(RAMIPRIL)).getByLabelText('Change'), { target: { value: 'stopped' } });
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('T1.3 tick, remove the entry, put it back: the tick is cleared', async () => {
    await openReview(viewOf('fresh'));
    open();
    fireEvent.click(entryTick(RAMIPRIL));
    fireEvent.click(button(entry(RAMIPRIL), 'Remove entry'));
    fireEvent.click(button(medicines(), 'Put back'));
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });

  it('T1.4 tick with the editor closed, open it, discard with nothing changed: the tick is kept', async () => {
    await openReview(viewOf('fresh'));
    fireEvent.click(entryTick(RAMIPRIL));
    open();
    discard();
    expect(entryTick(RAMIPRIL).checked).toBe(true);
  });

  it('T1.5 tick, change ANOTHER entry and the status, discard: the tick is kept', async () => {
    await openReview(viewOf('fresh'));
    fireEvent.click(entryTick(RAMIPRIL));
    open();
    fireEvent.change(field(0, 'Dose'), { target: { value: '250mg' } });
    fireEvent.change(within(medicines()).getByLabelText('Discharge medicines:'), { target: { value: 'referenced_not_listed' } });
    expect(entryTick(RAMIPRIL).checked).toBe(true);
    discard();
    expect(entryTick(RAMIPRIL).checked).toBe(true);
  });

  it('T1.6 tick, then add a space to the end of the dose (no change the server would see): the tick is kept', async () => {
    await openReview(viewOf('fresh'));
    open();
    fireEvent.click(entryTick(RAMIPRIL));
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg ' } });
    expect(entryTick(RAMIPRIL).checked).toBe(true);
  });

  it('T1.7 change the dose, tick, change it back by hand: the tick was for the other dose, and is cleared', async () => {
    await openReview(viewOf('fresh'));
    open();
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '10mg' } });
    fireEvent.click(entryTick(RAMIPRIL));
    fireEvent.change(field(RAMIPRIL, 'Dose'), { target: { value: '2.5mg' } });
    expect(entryTick(RAMIPRIL).checked).toBe(false);
  });
});

// =============================================================================================
// Ruling 2 (finding 2): a view is taken only as the answer it claims to be, and it resets every tick
// =============================================================================================

describe('T2 (finding 2): a 201 is taken only if it is the answer to the decision sent', () => {
  async function editB(reply: (view: ReviewView) => Reply) {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    await typeInDocument('part_b', (t) => t.replace('Dear Colleague,', 'Dear Colleague, WHAT-I-TYPED'));
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => reply(view);
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle(60);
    return { api, view };
  }
  const replaced = (view: ReviewView, change: (v: Record<string, any>) => void): Reply => {
    const next = structuredClone(view) as unknown as Record<string, any>;
    next.units.part_b.state = { action: 'edited', seq: 1 };
    next.units.part_b.final_text = 'A-REPLACEMENT-NOBODY-ATTESTED\n';
    change(next);
    return { status: 201, body: next };
  };

  it('T2.1 Codex\'s case: the same revision and hashes with another final text is not taken, and the tick is gone', async () => {
    const { api } = await editB((v) => replaced(v, () => undefined));
    expect(document.body.innerHTML).not.toContain('A-REPLACEMENT-NOBODY-ATTESTED');
    expect(alerts()).toContain(FAILED.unknown);
    expect(api.gets('/review')).toHaveLength(2);
    const attest = within(own('part_b')).queryByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement | null;
    expect(attest?.checked ?? false).toBe(false);
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));          // a second press
    await settle();
    expect(api.posts()).toHaveLength(1);
  });

  it.each([
    ['a lower revision', (v: Record<string, any>) => { v.review_rev -= 1; }],
    ['no revision', (v: Record<string, any>) => { delete v.review_rev; }],
    ['a revision that is a string', (v: Record<string, any>) => { v.review_rev = String(v.review_rev + 1); }],
  ])('T2.2 a 201 with %s is not taken: one read follows, and the failed-decision sentence', async (_name, change) => {
    const { api } = await editB((v) => replaced(v, change));
    expect(document.body.innerHTML).not.toContain('A-REPLACEMENT-NOBODY-ATTESTED');
    expect(alerts()).toContain(FAILED.unknown);
    expect(api.gets('/review')).toHaveLength(2);
    expect(api.posts()).toHaveLength(1);
  });

  it.each([1, 3])('T2.3 a 201 with the revision %i higher is taken', async (by) => {
    const { api } = await editB((v) => replaced(v, (n) => { n.review_rev += by; }));
    expect(panel('part_b').textContent).toContain('A-REPLACEMENT-NOBODY-ATTESTED');
    expect(panel('part_b').textContent).toContain(M.screen.held);
    expect(api.gets('/review')).toHaveLength(1);
  });
});

describe('T2 (finding 2): every view that is taken clears every tick', () => {
  it('T2.4 a 201 for the advice clears the attestation tick of the medicines list', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(tick(medicines(), M.screen.attest_medicines).checked).toBe(false);
    expect(tick(advice(), M.screen.attest_advice).checked).toBe(false);
  });

  it('T2.5 a 201 for the advice clears the entry ticks the view does not record', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { v.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 1 }; }) });
    for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    expect([1, 2, 3].map((i) => entryTick(i).checked)).toEqual([true, true, true]);
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(advice().textContent).toContain(M.screen.step_confirmed));
    expect([1, 2, 3].map((i) => entryTick(i).checked)).toEqual([false, false, false]);
  });

  it('T2.5 an entry the view records as confirmed keeps its tick through a view', async () => {
    const view = viewOf('medicines_edited');
    expect(view.units[UNIT_5A].entries[1].clinician).toBe('confirmed');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(medicines().querySelectorAll('.entry')[1].textContent).toContain('Confirmed by you');
  });

  it('T2.6 a refresh that brings back the identical view clears every tick, entry ticks included', async () => {
    const view = viewOf('steps_decided');
    view.units[UNIT_5A].entries[1].marks = ['notes_disagree'];
    view.units[UNIT_5A].entries[1].clinician = null;
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(entryTick(1));
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(tick(medicines(), M.screen.attest_medicines).checked).toBe(false);
    expect(tick(advice(), M.screen.attest_advice).checked).toBe(false);
    expect(entryTick(1).checked).toBe(false);
  });
});

// =============================================================================================
// Ruling 3 (findings 3 and 4): after a lost or failed answer, never say "not recorded"
// =============================================================================================

// T3.1, T3.3, T3.5 and T3.10 said "recorded" until Codex re-check 2. The CSO's ruling 2 of
// 6 Dec 2026 withdrew that sentence: the same sequences now end in "cannot tell".
describe('T3 (finding 3): "recorded" is never said, whatever the view shows', () => {
  async function lostRejectOfC(change: (v: ReviewView) => void) {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_c);
    api.onPostReview = () => 'network';
    const after = later(view, 'finalised_mixed');
    change(after);
    api.views[view.job_id] = after;
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    return alerts();
  }

  it('T3.1 a rejection, and the view shows it rejected on the same base: still cannot tell', async () => {
    expect(await lostRejectOfC(() => undefined)).toContain(LOST.unknown);
  });

  it('T3.2 a rejection, and the view shows a rejection of OTHER content: cannot tell', async () => {
    const said = await lostRejectOfC((v) => { v.units.part_c.sha256 = 'c'.repeat(64); });
    expect(said).toContain(LOST.unknown);
    expect(said.join(' ')).not.toContain('was recorded');
  });

  async function lostAcceptOfA(change: (v: ReviewView) => void) {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    const after = later(view, 'one_document_decided');
    change(after);
    api.views[view.job_id] = after;
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    return alertsIn(panel('part_a'));
  }

  // Decision 48 (R-B): the newer view leaves the accept's outcome unclear, so A is also to be decided again (H4).
  it('T3.3 an accept, and the view shows the generated text accepted: still cannot tell', async () => {
    expect(await lostAcceptOfA(() => undefined)).toEqual([LOST.unknown, M.screen.redecide_document]);
  });

  it('T3.4 an accept, and the view shows OTHER text as the final text: cannot tell', async () => {
    expect(await lostAcceptOfA((v) => { v.units.part_a.final_text = `${v.units.part_a.final_text}Something added.\n`; }))
      .toEqual([LOST.unknown, M.screen.redecide_document]);
  });

  async function lostList(ticked: number[], change: (v: ReviewView) => void) {
    const view = viewOf('fresh');
    const api = await openReview(view);
    for (const i of ticked) fireEvent.click(entryTick(i));
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => 'network';
    const recorded = later(view, 'steps_decided');                 // the list with all three confirmed
    recorded.review_rev = 1;
    recorded.units[UNIT_5B].state = null;
    recorded.documents_open = false;
    change(recorded);
    api.views[view.job_id] = recorded;
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    // Codex round 1 on PR #34, finding 1: the newer view leaves the list's outcome unclear, so the list is
    // also to be confirmed again or the correction dismissed (H3). "Recorded" is still never said.
    // Exactly these two alerts (Codex re-check 1, re-check 10): a recorded-success alert beside them fails the test.
    const alerts = alertsIn(medicines());
    expect(alerts).toHaveLength(2);
    expect(alerts[0]).toBe(M.medicines.redecide);
    return alerts[1];
  }

  it('T3.5 a list with three entries confirmed, and the view shows those three confirmed: still cannot tell', async () => {
    expect(await lostList([1, 2, 3], () => undefined)).toBe(LOST.unknown);
  });

  it('T3.6 a list with two of three confirmed, and the view shows all three confirmed: cannot tell', async () => {
    expect(await lostList([1, 2], () => undefined)).toBe(LOST.unknown);
  });

  it('T3.7 the same list under another status: cannot tell', async () => {
    expect(await lostList([1, 2, 3], (v) => { v.units[UNIT_5A].discharge_status = 'referenced_not_listed'; })).toBe(LOST.unknown);
  });
});

describe('T3 (finding 4): "not recorded" and "It was not saved." are never said where that is not known', () => {
  const REPLIES: [string, Reply, typeof LOST][] = [
    ['no answer', 'network', LOST],
    ['a 500', { status: 500, body: { ok: false, error: 'review_write_failed' } }, FAILED],
    ['a 502 nobody can read', { status: 502, raw: '<html>Bad Gateway</html>' }, FAILED],
  ];

  async function editOfB(reply: Reply, refreshed: (view: ReviewView) => ReviewView | null) {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    const typed = after.units.part_b.final_text as string;
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => reply;
    const next = refreshed(view);
    if (next) api.views[view.job_id] = next;
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    return { api, view, typed, after };
  }

  it.each(REPLIES)('T3.8 %s, and the revision did not move: cannot tell, and the typed text is captioned as typed', async (_name, reply, said) => {
    const { typed } = await editOfB(reply, () => null);
    expect(within(panel('part_b')).getByRole('alert').textContent).toBe(said.unknown);
    nothingSaysNotRecorded();
    const aside = panel('part_b').querySelector(':scope > .unsent') as HTMLElement;
    expect(aside.querySelector('pre')?.textContent).toBe(typed);
    expect(aside.querySelector('p')?.textContent).toBe(TYPED);
  });

  it.each(REPLIES)('T3.8 %s on a decision with nothing typed, and the revision did not move: cannot tell', async (_name, reply, said) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => reply;
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(within(panel('part_a')).getByRole('alert').textContent).toBe(said.unknown));
    nothingSaysNotRecorded();
  });

  // Codex re-check 2 on PR #34, finding 2: "The screen shows what is recorded" is true only of a view read after the
  // answer. An ignored read brought none, so it is not said; the outcome stays unclear and H2 says so above.
  it.each(REPLIES)('T3.9 %s, and the read brings an OLDER view, which is ignored: nothing claims what the screen shows; H2 does', async (_name, reply, said) => {
    const { typed } = await editOfB(reply, (view) => later(view, 'steps_decided'));
    expect(alertsIn(panel('part_b'))).toEqual([]);
    expect(document.body.textContent).not.toContain(said.unknown);
    expect(screen.getAllByRole('alert').some((a) => a.textContent?.includes(M.screen.unanswered_unknown))).toBe(true);
    nothingSaysNotRecorded();
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED);
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    // An ignored view still ends the attempt: the editor starts again, with what was typed set
    // aside and not left in an open box beside it.
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    expect(tick(own('part_b'), M.screen.attest_document).checked).toBe(false);
    await openTab(TITLES.part_a);
    expect(panel('part_a').textContent).toContain(M.screen.held);            // the newer view is still the one on screen
  });

  it('T3.10 a later view that holds the decision: still "cannot tell", and the typed text stays', async () => {
    const one = viewOf('one_document_decided');
    const two = viewOf('fresh');
    const api = startApp();
    api.queue(one);
    api.queue(two);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    const after = later(one, 'two_documents_decided');
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: after.units.part_b.final_text as string } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(within(panel('part_b')).getByRole('alert').textContent).toBe(LOST.unknown));
    expect(panel('part_b').querySelector(':scope > .unsent')).not.toBeNull();
    // The write lands after the first read. The clinician goes away and comes back.
    api.views[one.job_id] = after;
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    // The return's read shows a newer revision: B is also to be decided again (decision 48, R-B).
    expect(alertsIn(panel('part_b'))).toEqual([LOST.unknown, M.screen.redecide_document]);
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED);
    nothingSaysNotRecorded();
    expect(document.body.textContent).not.toContain('was recorded');
    expect(panel('part_b').textContent).toContain('improving on treatment');
  });

  it('T3.11 the clinician leaves before the read is answered and comes back: the sentence and the typed text are there', async () => {
    const one = viewOf('one_document_decided');
    const two = viewOf('fresh');
    const api = startApp();
    api.queue(one);
    api.queue(two);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    const typed = await typeInDocument('part_b', (t) => `${t}\nTYPED-BEFORE-THE-CONNECTION-WENT`);
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    const slow = deferred();
    const answer = api.onGetReview;
    let held = true;
    api.onGetReview = (jobId) => (jobId === one.job_id && held ? slow.promise : answer(jobId));
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review').filter((c) => c.path.includes(one.job_id))).toHaveLength(2));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));      // away, while the read is in flight
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    held = false;
    slow.resolve({ status: 200, body: one });
    await settle();
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    expect(within(panel('part_b')).getByRole('alert').textContent).toBe(LOST.unknown);
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED);
  });

  it.each([['stale', fixtures.refusals.stale], ['review_record_exists', { ok: false, error: 'review_record_exists' }]])(
    'T3.12 an answered refusal that wrote nothing (%s) keeps its own sentence, and the text is captioned as typed (since re-check 5, decision C)', async (code, refusal) => {
      await editOfB({ status: 409, body: refusal }, () => null);
      const table = M.review.by_status['409'] as Record<string, { text: string }>;
      expect(within(panel('part_b')).getByRole('alert').textContent).toBe(table[code].text);
      expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED);   // it was "It was not saved."
    });

  it('T3.13 the four "not recorded" sentences are gone from the messages file (and, since re-check 2, the two "recorded" ones)', () => {
    expect(Object.keys(M.review.lost).sort()).toEqual(['unknown']);
    expect(Object.keys(M.review.failed).sort()).toEqual(['unknown']);
    expect(JSON.stringify(M)).not.toMatch(/was not recorded/);
  });
});

// =============================================================================================
// Ruling 4 (finding 5): only the two step blocks exist
// =============================================================================================

describe('T4 (finding 5): a view\'s PART A blocks are the two step units, with ranges inside the document', () => {
  const lines = viewOf('steps_decided').units.part_a.text.split('\n').length;
  const BAD: [string, (b: Record<string, any>) => void][] = [
    ['T4.1 a third key pointing at the medicine lines (Codex\'s case)', (b) => { b.extra_block = { ...b[UNIT_5A] }; }],
    ['T4.1 a third key that is a document\'s name', (b) => { b.part_b = { start_line: 0, end_line: 2 }; }],
    ['T4.2 the medicines key missing', (b) => { delete b[UNIT_5A]; }],
    ['T4.2 the advice key missing', (b) => { delete b[UNIT_5B]; }],
    ['T4.3 a start below 0', (b) => { b[UNIT_5A].start_line = -1; }],
    ['T4.3 an end beyond the document', (b) => { b[UNIT_5B].end_line = lines + 1; }],
    ['T4.3 an empty range', (b) => { b[UNIT_5A].end_line = b[UNIT_5A].start_line; }],
    ['T4.3 a reversed range', (b) => { b[UNIT_5A] = { start_line: b[UNIT_5A].end_line, end_line: b[UNIT_5A].start_line }; }],
    ['T4.3 a start that is not a whole number', (b) => { b[UNIT_5A].start_line += 0.5; }],
    ['T4.3 an end that is a string', (b) => { b[UNIT_5B].end_line = String(b[UNIT_5B].end_line); }],
    ['T4.4 the two ranges overlap', (b) => { b[UNIT_5B].start_line = b[UNIT_5A].end_line - 1; }],
    ['T4.4 one range inside the other', (b) => { b[UNIT_5B] = { start_line: b[UNIT_5A].start_line + 1, end_line: b[UNIT_5A].end_line - 1 }; }],
    ['T4.4 the two ranges the same', (b) => { b[UNIT_5B] = { ...b[UNIT_5A] }; }],
  ];

  it.each(BAD)('%s: the view cannot be read, and no unit is drawn', async (_name, change) => {
    const view = viewOf('steps_decided');
    change(view.units.part_a.blocks as unknown as Record<string, any>);
    const api = startApp();
    api.jobs.push(view.job_id);
    api.onGetReview = () => ({ status: 200, body: view });
    await generate('LABEL-A');
    await waitFor(() => expect(alerts().join(' ')).toContain(VERSION));
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.queryByRole('region', { name: M.advice.heading })).toBeNull();
    expect(screen.queryByRole('button', { name: M.buttons.confirm_advice })).toBeNull();
  });

  it('T4.5 every real view draws each step unit exactly once', async () => {
    for (const name of ['fresh', 'steps_decided', 'one_document_decided', 'two_documents_decided'] as const) {
      await openReview(viewOf(name));
      expect(screen.getAllByRole('region', { name: M.medicines.heading })).toHaveLength(1);
      expect(screen.getAllByRole('region', { name: M.advice.heading })).toHaveLength(1);
      cleanup();
    }
  });
});

// =============================================================================================
// Ruling 5 (finding 6): nothing changes while POST /generate is in flight
// =============================================================================================

describe('T5 (finding 6): the inputs cannot change while POST /generate is in flight', () => {
  const labelBox = () => screen.getByLabelText(M.screen.label_field) as HTMLInputElement;
  const notesBox = () => screen.getByLabelText(/Ward-round notes/) as HTMLTextAreaElement;
  const keys = (api: FakeApi) => api.posts('/generate').map((c) => c.headers['idempotency-key']);

  it('T5.1 while the request is in flight the label and the notes are disabled', async () => {
    const api = startApp();
    const slow = deferred();
    api.onGenerate = () => slow.promise;
    expect(labelBox().disabled).toBe(false);
    await generate('LABEL-ONE-AA');
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(1));
    expect(labelBox().disabled).toBe(true);
    expect(notesBox().disabled).toBe(true);
    slow.resolve('network');
    await waitFor(() => expect(alerts()).toContain(NO_ANSWER));
    expect(labelBox().disabled).toBe(false);
    expect(notesBox().disabled).toBe(false);
  });

  it('T5.2 Codex\'s sequence: the label changed and changed back while in flight, then no answer: the promise is true', async () => {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onStatus = () => ({ status: 200, body: { ok: true, job_id: ULID_A, status: 'pending' } });
    const slow = deferred();
    const accept = api.onGenerate;
    let n = 0;
    api.onGenerate = (call) => { n += 1; return n === 1 ? slow.promise : accept(call); };
    await generate('LABEL-ONE-AA');
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(1));
    fireEvent.change(labelBox(), { target: { value: 'LABEL-TWO-BB' } });          // scripted into a disabled input
    fireEvent.change(labelBox(), { target: { value: 'LABEL-ONE-AA' } });
    fireEvent.change(notesBox(), { target: { value: `${NOTES} more` } });
    fireEvent.change(notesBox(), { target: { value: NOTES } });
    slow.resolve('network');
    await waitFor(() => expect(alerts()).toContain(NO_ANSWER));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    expect(keys(api)[1]).toBe(keys(api)[0]);                                    // what the sentence promised
    expect(api.posts('/generate')[1].body).toEqual({ notes: NOTES });
  });

  const UNCODED: [string, Reply][] = [
    ['a 502 that is not JSON', { status: 502, raw: '<html>Bad Gateway</html>' }],
    ['a 504 with the gateway\'s own body', { status: 504, body: { message: 'Endpoint request timed out' } }],
    ['a 500 with no body', { status: 500, raw: '' }],
    ['a 500 with a code this app does not know', { status: 500, body: { ok: false, error: 'something_new' } }],
    ['a 503 with no code', { status: 503, body: { message: 'Service Unavailable' } }],
  ];
  async function refusedThenRetry(reply: Reply) {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onStatus = () => ({ status: 200, body: { ok: true, job_id: ULID_A, status: 'pending' } });
    const accept = api.onGenerate;
    let n = 0;
    api.onGenerate = (call) => { n += 1; return n === 1 ? reply : accept(call); };
    await generate('LABEL-ONE-AA');
    await waitFor(() => expect(screen.getAllByRole('alert').length).toBeGreaterThan(0));
    const said = alerts();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    return { said, keys: keys(api) };
  }

  it.each(UNCODED)('T5.3 %s: the generation may have started and will not appear; a new key', async (_name, reply) => {
    const { said, keys: k } = await refusedThenRetry(reply);
    expect(said).toEqual([UNCERTAIN]);
    expect(k[1]).not.toBe(k[0]);
  });

  it.each([
    ['500 dispatch_failed', { status: 500, body: { ok: false, error: 'dispatch_failed' } }],
    ['503 worker_invoke_failed', { status: 503, body: { ok: false, error: 'worker_invoke_failed', job_id: ULID_A } }],
  ] as [string, Reply][])('T5.4 %s keeps "could not be started", and a new key', async (_name, reply) => {
    const { said, keys: k } = await refusedThenRetry(reply);
    expect(said).toEqual([COULD_NOT_START]);
    expect(k[1]).not.toBe(k[0]);
  });
});

// =============================================================================================
// Ruling 6 (finding 7): a replay keeps its first start time
// =============================================================================================

describe('T6 (finding 7): a replay\'s place in time is when Generate was FIRST pressed for it', () => {
  const T0 = Date.parse('2026-12-04T10:05:00+00:00');

  async function replay(retries: number, changeBeforeLast: () => void = () => undefined, status = 200) {
    let clock = T0;
    const spy = vi.spyOn(Date, 'now').mockImplementation(() => clock);
    const view = viewOf('steps_decided');
    const api = startApp();
    api.views[view.job_id] = view;
    let n = 0;
    api.onGenerate = () => {
      n += 1;
      return n <= retries ? 'network' : { status, body: { ok: true, job_id: view.job_id, status: 'pending', idempotent_replay: status === 200 } };
    };
    await generate('LABEL-ONE-AA');                                             // first pressed at 10:05
    await waitFor(() => expect(alerts()).toContain(NO_ANSWER));
    clock += 60_000;
    new FakeBroadcastChannel('discharge-generations').postMessage({ job_id: ULID_A, started_at: clock });   // another tab, 10:06
    for (let i = 1; i <= retries; i += 1) {
      clock += 60_000;
      if (i === retries) changeBeforeLast();
      fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
      await waitFor(() => expect(api.posts('/generate')).toHaveLength(i + 1));
      await settle();
    }
    await screen.findByRole('tablist');
    const mine = FakeBroadcastChannel.sent.find((m) => (m.data as { job_id: string }).job_id === view.job_id);
    const result = {
      flagged: alerts().some((t) => t.startsWith('A newer generation was started in this browser at')),
      told: (mine?.data as { started_at: number }).started_at,
      row: within(screen.getByRole('navigation')).getAllByRole('button')[0].textContent ?? '',
    };
    spy.mockRestore();
    return result;
  }
  const at = (ms: number) => new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });

  it('T6.1 no answer, another tab starts one, then the retry is answered: this one is still the OLDER', async () => {
    const r = await replay(1);
    expect(r.told).toBe(T0);
    expect(r.flagged).toBe(true);
    expect(r.row).toContain(`started ${at(T0)}`);
  });

  it('T6.2 two retries: still the first press', async () => {
    const r = await replay(2);
    expect(r.told).toBe(T0);
    expect(r.flagged).toBe(true);
  });

  it('a 202 creation on retry starts at this press, after the other tab', async () => {
    const r = await replay(1, undefined, 202);
    expect(r.told).toBe(T0 + 2 * 60_000);
    expect(r.flagged).toBe(false);
    expect(r.row).toContain(`started ${at(T0 + 2 * 60_000)}`);
  });

  it('T6.3 the label changed before the retry: a new request, and its own time', async () => {
    const r = await replay(1, () => fireEvent.change(screen.getByLabelText(M.screen.label_field), { target: { value: 'LABEL-NEW-CC' } }));
    expect(r.told).toBe(T0 + 2 * 60_000);
    expect(r.flagged).toBe(false);
  });
});

// =============================================================================================
// Ruling 7 (finding 8): a draft is also bound to the document's decision
// =============================================================================================

describe('T7 (finding 8): a draft typed before a newer recorded decision is set aside', () => {
  async function awayAndBack(change: ((v: ReviewView) => void) | null) {
    const one = viewOf('steps_decided');
    const two = viewOf('fresh');
    const api = startApp();
    api.queue(one);
    api.queue(two);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    const typed = await typeInDocument('part_b', (t) => `${t}\nTYPED-BEFORE-LEAVING`);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    if (change) api.views[one.job_id] = bumped(one, change);                 // the hashes are left as they were
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    return typed;
  }
  const setAside = (typed: string) => {
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
  };

  it('T7.1 the letter was edited and saved elsewhere, with every hash unchanged: the draft is set aside and the newer text shown', async () => {
    const typed = await awayAndBack((v) => {
      v.units.part_b.state = { action: 'edited', seq: 1 };
      v.units.part_b.final_text = `${v.units.part_b.text}\nTHE-NEWER-SAVED-CORRECTION\n`;
    });
    setAside(typed);
    expect(panel('part_b').textContent).toContain('THE-NEWER-SAVED-CORRECTION');
  });

  it.each([
    ['accepted', (v: ReviewView) => { v.units.part_b.state = { action: 'accepted_unchanged', seq: 1 }; v.units.part_b.final_text = v.units.part_b.text; }],
    ['rejected', (v: ReviewView) => { v.units.part_b.state = { action: 'rejected', seq: 1 }; }],
  ] as const)('T7.2 the letter was %s elsewhere: the draft is set aside', async (_name, change) => {
    setAside(await awayAndBack(change));
  });

  it('T7.3 nothing was recorded meanwhile: the draft is still in its editor', async () => {
    const typed = await awayAndBack(null);
    expect(editor('part_b').value).toBe(typed);
  });

  it.each([
    ['T7.4 refused (stale)', { status: 409, body: fixtures.refusals.stale } as Reply],
    ['T7.5 lost', 'network' as Reply],
  ])('%s on one unit: every other open editor starts again from the refreshed view', async (_name, reply) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typedB = await typeInDocument('part_b', (t) => `${t}\nOPEN-IN-B`);
    await openTab(TITLES.part_a);
    fireEvent.click(button(medicines(), 'Edit medicines'));
    fireEvent.change(within(entry(0)).getByLabelText('Dose'), { target: { value: 'OPEN-DOSE-9g' } });
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'OPEN-ADVICE' } });
    api.onPostReview = () => reply;
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(within(medicines()).queryByLabelText('Dose')).toBeNull();
    expect(document.body.innerHTML).not.toContain('OPEN-DOSE-9g');
    expect(within(advice()).queryByLabelText('Advice for this patient')).toBeNull();
    expect(advice().querySelector('.unsent pre')?.textContent).toBe('OPEN-ADVICE');
    await openTab(TITLES.part_b);
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toBe(typedB);
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED);    // since re-check 5, decision C: it was "It was not saved."
  });
});

// =============================================================================================
// Ruling 8 (finding 9): normalise before comparing
// =============================================================================================

describe('T8 (finding 9): a change the server would not see is not a change', () => {
  const field = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;
  async function confirmAfter(name: ViewName, change: () => void) {
    const view = viewOf(name);
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(button(medicines(), 'Edit medicines'));
    change();
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await settle();
    return { api, view };
  }

  it('T8.1 Codex\'s case: a space after a dose, with a hand-edited letter: no lost-edits warning, and an accept', async () => {
    const { api, view } = await confirmAfter('before_step_edit', () =>
      fireEvent.change(field(0, 'Dose'), { target: { value: `${field(0, 'Dose').value} ` } }));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({ unit: UNIT_5A, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[UNIT_5A].sha256, contract: M.rules.contract });
  });

  const WRAPS: [string, (v: string) => string][] = [
    ['a space after', (v) => `${v} `], ['spaces before', (v) => `  ${v}`], ['a tab and a newline-like U+0085 around', (v) => `\u0085${v}\u0085`],
    ['a no-break space after', (v) => `${v} `], ['an ideographic space before', (v) => `　${v}`],
  ];
  const FIELDS = ['Medicine', 'Dose', 'Frequency'];
  it.each(FIELDS.flatMap((f) => WRAPS.map(([name, wrap]) => [f, name, wrap] as const)))(
    'T8.2 the %s with %s: an accept', async (label, _name, wrap) => {
      const { api } = await confirmAfter('steps_decided', () =>
        fireEvent.change(field(0, label), { target: { value: wrap(field(0, label).value) } }));
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      expect(body(api).action).toBe('accept');
    });

  it.each(['Route', 'Previous dose', 'Previous frequency'])('T8.3 the empty %s filled with spaces: an accept', async (label) => {
    const { api } = await confirmAfter('steps_decided', () => {
      expect(field(0, label).value).toBe('');
      fireEvent.change(field(0, label), { target: { value: '    ' } });
    });
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api).action).toBe('accept');
  });

  it('T8.4 a real change with spaces around it is an edit, and the warning is shown', async () => {
    const { api } = await confirmAfter('before_step_edit', () =>
      fireEvent.change(field(0, 'Dose'), { target: { value: '  250mg  ' } }));
    expect(screen.getByRole('alertdialog')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api).action).toBe('edit');
  });

  it('T8.5 a field is normalised as the review function does (cases computed by the server)', () => {
    const cases = (fixtures as unknown as { normal_cases: { fields?: { sent: string | null; clean: string | null }[] } }).normal_cases.fields;
    expect(cases?.length ?? 0).toBeGreaterThanOrEqual(12);
    const normalField = (drafts as unknown as { normalField?: (v: string | null) => string | null }).normalField;
    expect(typeof normalField).toBe('function');
    for (const c of cases ?? []) expect(normalField?.(c.sent)).toBe(c.clean);
  });

  it('T8.1 the advice: space at the ends and at the end of a line is an accept (it already was)', async () => {
    const view = viewOf('before_step_edit');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: `  ${view.units[UNIT_5B].advice_text}  \n` } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(body(api).action).toBe('accept');
  });
});

// The documents' names, so that a table row can be found from a failure.
void DOCS;
