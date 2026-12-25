import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { FakeBroadcastChannel } from '../test/channel';
import { FakeApi, NOTES, NOTES_SHA, TITLES, deferred, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { Reply, ViewName } from '../test/harness';
import { M } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex round 1 on PR #22 (at caf1bec): 14 findings, each fixed as its class (the CSO's
 * rulings of 5 Dec 2026, classes A to E). The test ids (A2.1 ...) are the rows of the
 * tables in the PR body. Each finding was first reproduced here as a failing test.
 */

function later(of: ReviewView, name: ViewName): ReviewView {
  const next = viewOf(name);
  next.job_id = of.job_id;
  return next;
}
/** The same view one revision on, as after a decision that changed nothing else. */
function bumped(view: ReviewView, change: (v: ReviewView) => void = () => undefined): ReviewView {
  const next = structuredClone(view);
  next.review_rev += 1;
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
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const body = (api: FakeApi, i = 0) => api.posts()[i].body as Record<string, unknown> & { edit?: Record<string, unknown> };
const alerts = () => screen.queryAllByRole('alert').map((a) => a.textContent ?? '');
/** Every alert in `area`, by its sentence, in the order shown. Decision 48 (R-B, 19 Dec 2026): a decision refused,
 *  or answered with nothing and then passed by a newer view, marks its unit, so the unit's decide-again sentence
 *  stands with what the screen says of the answer. Codex re-check 1, re-check 10: each test names every alert. */
const alertsIn = (area: HTMLElement) => within(area).queryAllByRole('alert').map((a) => (a.querySelector('p') ?? a).textContent ?? '');
const H4 = M.screen.redecide_document;
const ULID_A = '01HZZZAAAAAAAAAAAAAAAAAAA1';

const LOST_UNKNOWN = 'The connection failed. The screen shows what is recorded. Check it before you make the change again.';
const TYPED_UNKNOWN = 'This is what you typed. Check the screen above to see whether it was saved.';
const VERSION = 'These drafts cannot be shown, because this screen and the server are at different versions. Reload the page and start a new generation, or write the documents by hand.';
const DISPATCH_FALLBACK = 'The generation could not be started. Press Generate drafts again.';
const FAILED = {
  unknown: 'The server did not answer clearly. The screen shows what is recorded. Check it before you make the change again.',
};
const UNREADABLE = 'The answer could not be read. Press Generate drafts again. Keep the same notes and label. If a generation started, retrying within 24 hours opens it. After 24 hours a retry may start another generation.';
const NO_ANSWER = 'No answer came back. Press Generate drafts again. Keep the same notes and label. If a generation started, retrying within 24 hours opens it. After 24 hours a retry may start another generation.';
const SIGNED_OUT = 'You are signed out. Sign in again.';
const SERVER_FAILED_LOAD = 'The drafts could not be loaded because the server failed. Press Try again. If it keeps happening, start a new generation.';

async function typeInDocument(doc: DocKey, change: (text: string) => string): Promise<string> {
  await openTab(TITLES[doc]);
  fireEvent.click(button(own(doc), 'Edit document'));
  const typed = change(editor(doc).value);
  fireEvent.change(editor(doc), { target: { value: typed } });
  return typed;
}

// =============================================================================================
// CLASS A: what the clinician attests is exactly what is sent
// =============================================================================================

describe('A2 (finding 2): a closed editor holds nothing', () => {
  const firstEntry = () => medicines().querySelectorAll('.entry')[0] as HTMLElement;
  const CHANGES: [string, () => void][] = [
    ['the medicine', () => fireEvent.change(within(firstEntry()).getByLabelText('Medicine'), { target: { value: 'HIDDEN-DRUG' } })],
    ['the dose', () => fireEvent.change(within(firstEntry()).getByLabelText('Dose'), { target: { value: 'HIDDEN-9g' } })],
    ['the route', () => fireEvent.change(within(firstEntry()).getByLabelText('Route'), { target: { value: 'HIDDEN-IV' } })],
    ['the frequency', () => fireEvent.change(within(firstEntry()).getByLabelText('Frequency'), { target: { value: 'HIDDEN-QDS' } })],
    ['the previous dose', () => fireEvent.change(within(firstEntry()).getByLabelText('Previous dose'), { target: { value: 'HIDDEN-1g' } })],
    ['the previous frequency', () => fireEvent.change(within(firstEntry()).getByLabelText('Previous frequency'), { target: { value: 'HIDDEN-OD' } })],
    ['the tag', () => fireEvent.change(within(firstEntry()).getByLabelText('Change'), { target: { value: 'stopped' } })],
    ['the discharge status', () => fireEvent.change(within(medicines()).getByLabelText('Discharge medicines:'), { target: { value: 'referenced_not_listed' } })],
    ['an added entry', () => {
      fireEvent.click(button(medicines(), 'Add entry'));
      const added = Array.from(medicines().querySelectorAll('.entry')).pop() as HTMLElement;
      fireEvent.change(within(added).getByLabelText('Medicine'), { target: { value: 'HIDDEN-ADDED' } });
    }],
    ['a removed entry', () => fireEvent.click(button(firstEntry(), 'Remove entry'))],
  ];

  it.each(CHANGES)('A2.1 medicines: %s changed, the editor closed, then Confirm: nothing hidden is sent', async (_name, change) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(button(medicines(), 'Edit medicines'));
    change();
    fireEvent.click(button(medicines(), 'Discard changes'));                  // close
    expect(within(medicines()).queryByLabelText('Dose')).toBeNull();
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({ unit: UNIT_5A, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[UNIT_5A].sha256, contract: M.rules.contract });
    expect(api.posts()[0].rawBody).not.toContain('HIDDEN');
  });

  it('A2.1b medicines: opening the editor again after closing shows the view, not the discarded values', async () => {
    await openReview(viewOf('steps_decided'));
    fireEvent.click(button(medicines(), 'Edit medicines'));
    fireEvent.change(within(firstEntry()).getByLabelText('Dose'), { target: { value: 'HIDDEN-9g' } });
    fireEvent.click(button(medicines(), 'Discard changes'));
    fireEvent.click(button(medicines(), 'Edit medicines'));
    expect((within(firstEntry()).getByLabelText('Dose') as HTMLInputElement).value).toBe('500mg');
  });

  it('A2.2 medicines: a confirm tick is on screen with the editor closed, so it IS sent, and survives a close', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'steps_decided') });
    const ticks = () => within(medicines()).getAllByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement[];
    for (const box of ticks()) fireEvent.click(box);
    fireEvent.click(button(medicines(), 'Edit medicines'));
    fireEvent.click(button(medicines(), 'Discard changes'));
    expect(ticks().map((b) => b.checked)).toEqual([true, true, true]);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const entries = (body(api).edit as { entries: { confirmed: boolean }[] }).entries;
    expect(body(api).action).toBe('edit');
    expect(entries.map((e) => e.confirmed)).toEqual([false, true, true, true]);
  });

  it('A2.3 advice: text typed, the editor closed, then Confirm: accept; the typed text is set aside in view', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'HIDDEN-ADVICE go home' } });
    fireEvent.click(button(advice(), 'Close editor'));
    expect(within(advice()).queryByLabelText('Advice for this patient')).toBeNull();
    const aside = advice().querySelector('.unsent') as HTMLElement;
    expect(aside.textContent).toContain(TYPED_UNKNOWN);          // since re-check 5, decision C: it said "It was not saved."
    expect(aside.querySelector('pre')?.textContent).toBe('HIDDEN-ADVICE go home');
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({ unit: UNIT_5B, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[UNIT_5B].sha256, contract: M.rules.contract });
  });

  it.each(DOCS)('A2.4 %s: text typed, the editor closed, then Confirm: accept; the typed text is set aside in view', async (doc) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    const typed = await typeInDocument(doc, (t) => `${t}\nHIDDEN-LINE in ${doc}`);
    fireEvent.click(button(own(doc), 'Close editor'));
    expect(within(panel(doc)).queryByRole('textbox', { name: TITLES[doc] })).toBeNull();
    const aside = panel(doc).querySelector(':scope > .unsent') as HTMLElement;
    expect(aside.textContent).toContain(TYPED_UNKNOWN);          // since re-check 5, decision C: it said "It was not saved."
    expect(aside.querySelector('pre')?.textContent).toBe(typed);
    fireEvent.click(tick(own(doc), M.screen.attest_document));
    fireEvent.click(button(own(doc), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({ unit: doc, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[doc].sha256, contract: M.rules.contract });
    expect(api.posts()[0].rawBody).not.toContain('HIDDEN');
  });

  // A closed editor stays closed: the store holds nothing that could bring the text back
  // into an editor when the screen is drawn again (another tab and back).
  it('A2.6 advice: closed, then away and back: still closed, the text only set aside', async () => {
    await openReview(viewOf('steps_decided'));
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'HIDDEN-ADVICE go home' } });
    fireEvent.click(button(advice(), 'Close editor'));
    await openTab(TITLES.part_b);
    await openTab(TITLES.part_a);
    expect(within(advice()).queryByLabelText('Advice for this patient')).toBeNull();
    expect(advice().querySelector('.unsent pre')?.textContent).toBe('HIDDEN-ADVICE go home');
    expect(button(advice(), 'Edit advice')).toBeTruthy();
    expect(within(advice()).queryByRole('button', { name: 'Close editor' })).toBeNull();
  });

  it.each(DOCS)('A2.6 %s: closed, then away and back: still closed, the text only set aside', async (doc) => {
    await openReview(viewOf('steps_decided'));
    const typed = await typeInDocument(doc, (t) => `${t}\nHIDDEN-LINE in ${doc}`);
    fireEvent.click(button(own(doc), 'Close editor'));
    await openTab(TITLES[doc === 'part_a' ? 'part_b' : 'part_a']);
    await openTab(TITLES[doc]);
    expect(within(panel(doc)).queryByRole('textbox', { name: TITLES[doc] })).toBeNull();
    expect(panel(doc).querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    expect(button(own(doc), 'Edit document')).toBeTruthy();
    expect(within(own(doc)).queryByRole('button', { name: 'Close editor' })).toBeNull();
  });

  it('A2.6 medicines: closed, then away and back: still closed, the discarded values nowhere', async () => {
    await openReview(viewOf('steps_decided'));
    fireEvent.click(button(medicines(), 'Edit medicines'));
    fireEvent.change(within(firstEntry()).getByLabelText('Dose'), { target: { value: 'HIDDEN-9g' } });
    fireEvent.click(button(medicines(), 'Discard changes'));
    await openTab(TITLES.part_b);
    await openTab(TITLES.part_a);
    expect(within(medicines()).queryByLabelText('Dose')).toBeNull();
    expect(document.body.innerHTML).not.toContain('HIDDEN-9g');
  });

  it('A2.5 medicines: any change to what is shown clears the attestation tick', async () => {
    await openReview(viewOf('fresh'));
    const attest = () => tick(medicines(), M.screen.attest_medicines);
    const steps: (() => void)[] = [
      () => fireEvent.click(within(medicines()).getAllByRole('checkbox', { name: M.medicines.confirm_tick })[0]),
      () => fireEvent.click(button(medicines(), 'Edit medicines')),
      () => fireEvent.change(within(firstEntry()).getByLabelText('Dose'), { target: { value: '1g' } }),
      () => fireEvent.change(within(firstEntry()).getByLabelText('Change'), { target: { value: 'stopped' } }),
      () => fireEvent.change(within(medicines()).getByLabelText('Discharge medicines:'), { target: { value: 'none_required' } }),
      () => fireEvent.click(button(medicines(), 'Add entry')),
      () => fireEvent.click(button(firstEntry(), 'Remove entry')),
      () => fireEvent.click(button(medicines(), 'Put back')),
      () => fireEvent.click(button(medicines(), 'Discard changes')),
    ];
    for (const step of steps) {
      fireEvent.click(attest());
      expect(attest().checked).toBe(true);
      step();
      expect(attest().checked).toBe(false);
    }
  });

  it('A2.5 advice and a document: typing, opening and closing the editor each clear the tick', async () => {
    await openReview(viewOf('steps_decided'));
    const a = () => tick(advice(), M.screen.attest_advice);
    for (const step of [
      () => fireEvent.click(button(advice(), 'Edit advice')),
      () => fireEvent.change(adviceBox(), { target: { value: 'New advice.' } }),
      () => fireEvent.click(button(advice(), 'Close editor')),
    ]) {
      fireEvent.click(a());
      step();
      expect(a().checked).toBe(false);
    }
    await openTab(TITLES.part_b);
    const d = () => tick(own('part_b'), M.screen.attest_document);
    for (const step of [
      () => fireEvent.click(button(own('part_b'), 'Edit document')),
      () => fireEvent.change(editor('part_b'), { target: { value: 'Something else.' } }),
      () => fireEvent.click(button(panel('part_b'), 'Start this edit again')),
      () => fireEvent.click(button(own('part_b'), 'Close editor')),
    ]) {
      fireEvent.click(d());
      step();
      expect(d().checked).toBe(false);
    }
  });
});

describe('A3 (finding 3): Confirm sends what the clinician sees', () => {
  function handEdited(doc: DocKey): ReviewView {
    const view = viewOf('steps_decided');
    const d = view.units[doc];
    const generated = d.banner && d.text.startsWith(d.banner) ? d.text.slice(d.banner.length).replace(/^\n+/, '') : d.text;
    d.state = { action: 'edited', seq: 1 };
    d.final_text = generated.replace(/cough/i, 'Cough (THE-CLINICIANS-CORRECTION)');
    expect(d.final_text).not.toBe(generated);
    return view;
  }

  it.each(DOCS)('A3.1 %s showing the edited final text: confirming again sends an edit with exactly that text', async (doc) => {
    const view = handEdited(doc);
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    await openTab(TITLES[doc]);
    expect(panel(doc).textContent).toContain('THE-CLINICIANS-CORRECTION');
    expect(within(panel(doc)).queryByRole('textbox', { name: TITLES[doc] })).toBeNull();
    fireEvent.click(tick(own(doc), M.screen.attest_document));
    fireEvent.click(button(own(doc), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({
      unit: doc, action: 'edit', review_rev: view.review_rev, base_sha256: view.units[doc].sha256, contract: M.rules.contract,
      edit: { text: view.units[doc].final_text },
    });
  });

  it('A3.1 with the real fixture: the hand-edited GP letter is confirmed again as itself', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    await openTab(TITLES.part_b);
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api).action).toBe('edit');
    expect(body(api).edit).toEqual({ text: view.units.part_b.final_text });
    expect(view.units.part_b.final_text).toContain('improving on treatment');
  });

  it.each([
    ['A3.2 undecided', 'steps_decided', 'part_a'], ['A3.3 accepted unchanged', 'two_documents_decided', 'part_a'],
    ['A3.4 rejected', 'two_rejected', 'part_b'],
  ] as const)('%s: the document shows the generated text, and Confirm sends accept', async (_name, name, doc) => {
    const view = viewOf(name);
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    await openTab(TITLES[doc]);
    fireEvent.click(tick(own(doc), M.screen.attest_document));
    fireEvent.click(button(own(doc), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({ unit: doc, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[doc].sha256, contract: M.rules.contract });
  });
});

describe('A4 (finding 4): nothing changes between a decision being built and being sent', () => {
  async function dialogOpen() {
    const view = viewOf('before_step_edit');
    const api = await openReview(view);
    api.onPostReview = (_job, sent) => ({
      status: 201, body: sent.unit === UNIT_5B ? later(view, 'after_step_edit') : bumped(view),
    });
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'OLD-ADVICE come back.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    expect(screen.getByRole('alertdialog')).toBeTruthy();
    return { api, view };
  }

  it('A4.1 while the dialog is open every other control of the review is disabled', async () => {
    await dialogOpen();
    const review = document.querySelector('.review') as HTMLElement;
    const dialog = screen.getByRole('alertdialog');
    const others = Array.from(review.querySelectorAll<HTMLButtonElement | HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>(
      'button, input, textarea, select')).filter((el) => !dialog.contains(el));
    expect(others.length).toBeGreaterThan(8);
    expect(others.filter((el) => !el.disabled).map((el) => el.outerHTML.slice(0, 80))).toEqual([]);
  });

  it('A4.2 Codex\'s sequence: change the advice, untick, decide another unit, then proceed: the old advice is never sent', async () => {
    const { api, view } = await dialogOpen();
    const box = within(advice()).queryByLabelText('Advice for this patient') as HTMLTextAreaElement | null;
    if (box) fireEvent.change(box, { target: { value: 'NEWER-ADVICE stay in.' } });
    const attest = within(advice()).queryByRole('checkbox', { name: M.screen.attest_advice }) as HTMLInputElement | null;
    if (attest?.checked) fireEvent.click(attest);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await settle();
    const go = screen.queryByRole('button', { name: M.buttons.lost_go }) as HTMLButtonElement | null;
    if (go) fireEvent.click(go);
    await settle();
    const adviceEdits = api.posts().filter((p) => (p.body as { unit: string }).unit === UNIT_5B);
    for (const p of adviceEdits) {
      // If anything was sent for the advice, it is what was on screen with the revision it was built on.
      expect(p.rawBody).toContain('OLD-ADVICE');
      expect((p.body as { review_rev: number }).review_rev).toBe(view.review_rev);
      expect(api.posts().indexOf(p)).toBe(0);
    }
    expect(api.posts().some((p) => p.rawBody?.includes('OLD-ADVICE') && (p.body as { review_rev: number }).review_rev !== view.review_rev)).toBe(false);
  });

  it('A4.2b a change that does get through cancels the pending decision', async () => {
    const { api } = await dialogOpen();
    fireEvent.change(adviceBox(), { target: { value: 'NEWER-ADVICE stay in.' } });       // a disabled box still takes a scripted change
    await settle();
    const go = screen.queryByRole('button', { name: M.buttons.lost_go });
    if (go) fireEvent.click(go);
    await settle();
    expect(api.posts().filter((p) => p.rawBody?.includes('OLD-ADVICE'))).toHaveLength(0);
  });

  // The same property with nothing typed in between: another unit is decided while the
  // dialog waits. On the screen that cannot be done (A4.1). If it could, two more rules
  // stand behind the disabled controls: a new view cancels the waiting decision, and it
  // is sent only at the revision it was built on.
  it('A4.2c decide another unit while the dialog waits, then proceed: the advice never goes out at a newer revision', async () => {
    const { api, view } = await dialogOpen();
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await settle();
    const go = screen.queryByRole('button', { name: M.buttons.lost_go }) as HTMLButtonElement | null;
    if (go) fireEvent.click(go);
    await settle();
    for (const p of api.posts().filter((x) => (x.body as { unit: string }).unit === UNIT_5B)) {
      expect((p.body as { review_rev: number }).review_rev).toBe(view.review_rev);
    }
  });

  it('A4.2d while the dialog waits no other unit can be decided', async () => {
    const { api } = await dialogOpen();
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    fireEvent.click(button(medicines(), M.buttons.reject));
    await settle();
    expect(api.posts()).toHaveLength(0);
    expect(screen.getByRole('alertdialog')).toBeTruthy();
  });

  it('A4.3 "Make the change" sends once, what was on screen, at the revision it was built on', async () => {
    const { api, view } = await dialogOpen();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(body(api)).toEqual({
      unit: UNIT_5B, action: 'edit', review_rev: view.review_rev, base_sha256: view.units[UNIT_5B].sha256, contract: M.rules.contract,
      edit: { advice: 'OLD-ADVICE come back.' },
    });
  });
});

describe('A12 (finding 12): a draft is bound to the hashes it was typed against', () => {
  const OTHER = 'a'.repeat(64);

  async function draftInB(change: (v: ReviewView) => void) {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = await typeInDocument('part_b', (t) => t.replace('Dear Colleague,', 'Dear Colleague, TYPED-AGAINST-OLD'));
    // A decision elsewhere (the medicines list, on the discharge summary's tab) brings a new view.
    api.onPostReview = () => ({ status: 201, body: bumped(view, change) });
    await openTab(TITLES.part_a);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    await openTab(TITLES.part_b);
    return { api, typed, view };
  }
  const setAside = (typed: string) => {
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    const aside = panel('part_b').querySelector(':scope > .unsent') as HTMLElement;
    expect(aside.querySelector('pre')?.textContent).toBe(typed);
    expect(aside.textContent).toContain(TYPED_UNKNOWN);          // since re-check 5, decision C: it said "It was not saved."
  };

  it('A12.1 the medicines changed and the letter\'s own hash did not: the draft is set aside', async () => {
    const { typed, view } = await draftInB((v) => { v.units[UNIT_5A].sha256 = OTHER; });
    expect(viewOf('steps_decided').units.part_b.sha256).toBe(view.units.part_b.sha256);
    setAside(typed);
  });

  it('A12.2 the advice changed and the letter\'s own hash did not: the draft is set aside', async () => {
    const { typed } = await draftInB((v) => { v.units[UNIT_5B].sha256 = OTHER; });
    setAside(typed);
  });

  it('A12.3 the letter\'s own hash changed: the draft is set aside', async () => {
    const { typed } = await draftInB((v) => { v.units.part_b.sha256 = OTHER; });
    setAside(typed);
  });

  it('A12.4 nothing it was typed against changed: the draft is kept, in an open editor', async () => {
    const { typed } = await draftInB(() => undefined);
    expect(editor('part_b').value).toBe(typed);
    expect(panel('part_b').querySelector(':scope > .unsent')).toBeNull();
  });

  async function awayAndBack(type: () => Promise<void> | void, change: (v: ReviewView) => void) {
    const one = viewOf('steps_decided');
    const two = viewOf('one_document_decided');
    const api = startApp();
    api.queue(one);
    api.queue(two);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    await type();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    api.views[one.job_id] = bumped(one, change);                         // it changed while it was not on screen
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    return api;
  }

  it('A12.5 on return to a generation whose medicines changed while away, the letter\'s draft is set aside', async () => {
    let typed = '';
    await awayAndBack(async () => { typed = await typeInDocument('part_b', (t) => `${t}\nTYPED-BEFORE-LEAVING`); },
      (v) => { v.units[UNIT_5A].sha256 = OTHER; });
    await openTab(TITLES.part_b);
    setAside(typed);
  });

  it('A12.5b on return to a generation that did not change, the draft is still there', async () => {
    let typed = '';
    await awayAndBack(async () => { typed = await typeInDocument('part_b', (t) => `${t}\nTYPED-BEFORE-LEAVING`); }, () => undefined);
    await openTab(TITLES.part_b);
    expect(editor('part_b').value).toBe(typed);
  });

  it('A12.6 on return, an advice draft typed against other advice is set aside, and a medicines edit is dropped', async () => {
    await awayAndBack(() => {
      fireEvent.click(button(advice(), 'Edit advice'));
      fireEvent.change(adviceBox(), { target: { value: 'ADVICE-TYPED-BEFORE' } });
      fireEvent.click(button(medicines(), 'Edit medicines'));
      fireEvent.change(within(medicines().querySelectorAll('.entry')[0] as HTMLElement).getByLabelText('Dose'), { target: { value: 'DOSE-TYPED-BEFORE' } });
    }, (v) => { v.units[UNIT_5A].sha256 = OTHER; v.units[UNIT_5B].sha256 = OTHER; });
    expect(within(advice()).queryByLabelText('Advice for this patient')).toBeNull();
    expect(advice().querySelector('.unsent pre')?.textContent).toBe('ADVICE-TYPED-BEFORE');
    expect(within(medicines()).queryByLabelText('Dose')).toBeNull();
    expect(document.body.innerHTML).not.toContain('DOSE-TYPED-BEFORE');
  });
});

describe('A13 (finding 13): a document editor exists only where the document can be decided, and never covers the step units', () => {
  it('A13.4 with the discharge summary\'s editor open, both step units and their controls are on screen', async () => {
    await openReview(viewOf('steps_decided'));
    await typeInDocument('part_a', (t) => `${t}\nMORE.`);
    expect(editor('part_a')).toBeTruthy();
    expect(button(medicines(), M.buttons.confirm_medicines)).toBeTruthy();
    expect(button(medicines(), M.buttons.reject)).toBeTruthy();
    expect(button(advice(), M.buttons.confirm_advice)).toBeTruthy();
    expect(button(advice(), 'Edit advice')).toBeTruthy();
    expect(button(own('part_a'), 'Close editor')).toBeTruthy();
  });

  it('A13.1 a draft in the discharge summary, then a step is rejected: no editor, the draft set aside, the units still there', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = await typeInDocument('part_a', (t) => `${t}\nTYPED-IN-A.`);
    api.onPostReview = () => ({
      status: 201, body: bumped(view, (v) => {
        v.documents_open = false;
        v.units[UNIT_5A].state = { action: 'rejected', seq: 2 };
      }),
    });
    fireEvent.click(button(medicines(), M.buttons.reject));
    await waitFor(() => expect(document.body.textContent).toContain('The medicines list was rejected'));
    expect(within(panel('part_a')).queryByRole('textbox', { name: TITLES.part_a })).toBeNull();
    expect(within(panel('part_a')).queryByRole('button', { name: 'Edit document' })).toBeNull();
    expect(panel('part_a').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    expect(button(medicines(), 'Edit medicines').disabled).toBe(false);
    expect(button(advice(), M.buttons.confirm_advice)).toBeTruthy();
  });

  it('A13.2 a draft, then the view comes back finalised: no editor, and the typed text is still on screen', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const typed = await typeInDocument('part_c', (t) => `${t}\nTYPED-IN-C.`);
    fireEvent.click(tick(own('part_c'), M.screen.attest_document));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.finalised });
    api.views[view.job_id] = later(view, 'finalised_mixed');
    fireEvent.click(button(own('part_c'), M.buttons.confirm_document));
    await waitFor(() => expect(document.body.textContent).toContain(M.screen.complete));
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(document.body.textContent).toContain(M.review.by_status['409'].finalised.text);
    expect(Array.from(document.querySelectorAll('.unsent pre'), (p) => p.textContent)).toContain(typed);
  });

  it('A13.3 a draft in the patient version, then the status becomes one that blocks it: no editor, set aside', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = await typeInDocument('part_c', (t) => `${t}\nTYPED-IN-C.`);
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { v.units[UNIT_5A].discharge_status = 'not_documented'; }) });
    await openTab(TITLES.part_a);
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    await openTab(TITLES.part_c);
    expect(within(panel('part_c')).queryByRole('textbox', { name: TITLES.part_c })).toBeNull();
    expect(panel('part_c').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
  });

  it.each(['fresh', 'step_rejected'] as const)('A13.5 %s: with the documents closed there is no "Edit document" on any document', async (name) => {
    await openReview(viewOf(name));
    for (const doc of DOCS) {
      await openTab(TITLES[doc]);
      expect(within(panel(doc)).queryByRole('button', { name: 'Edit document' })).toBeNull();
      expect(within(panel(doc)).queryByRole('textbox', { name: TITLES[doc] })).toBeNull();
    }
  });
});

// =============================================================================================
// CLASS B: every answer belongs to its request
// =============================================================================================

describe('B1 (finding 1): an answer about another generation is never used', () => {
  const noRelease = () => {
    expect(screen.queryByRole('button', { name: M.buttons.copy })).toBeNull();
    expect(screen.queryByRole('button', { name: M.buttons.download })).toBeNull();
    expect(document.querySelector('[data-print]')).toBeNull();
  };

  it.each([['another id', 'OTHER'], ['no id', undefined], ['a number', 7]])(
    'B1.1 a status answer with %s: no hash check passes on it, and the view is not read', async (_name, id) => {
      const api = startApp();
      const view = viewOf('finalised_all');
      api.queue(view);
      const other = viewOf('finalised_mixed').job_id;
      api.onStatus = () => ({ status: 200, body: { ok: true, job_id: id === 'OTHER' ? other : id, status: 'complete', input_sha256: NOTES_SHA } });
      await generate('LABEL-A');
      await settle(200);
      expect(api.gets('/review')).toHaveLength(0);
      expect(screen.queryByRole('tablist')).toBeNull();
      noRelease();
    });

  it.each([['another id', false, SERVER_FAILED_LOAD, true], ['no id', true, VERSION, false]] as const)(
    'B1.2 a review view with %s: no review screen, none of its text, no release control under this label', async (_name, strip, sentence, retry) => {
      const api = startApp();
      const mine = viewOf('steps_decided');
      const theirs = viewOf('finalised_all');
      if (strip) delete (theirs as { job_id?: string }).job_id;
      api.jobs.push(mine.job_id);
      api.onGetReview = () => ({ status: 200, body: theirs });
      await generate('LABEL-A');
      await waitFor(() => expect(alerts().join(' ')).toContain(sentence));
      // Another generation's view is an answer to another request: reading again may mend it.
      // A view with no job id is one this app cannot use: it may not.
      expect(screen.queryByRole('button', { name: 'Try again' }) !== null).toBe(retry);
      expect(screen.queryByRole('tablist')).toBeNull();
      expect(document.body.textContent).not.toContain('Cough and fever');
      noRelease();
    });

  it.each([['another id', false], ['no id', true]])(
    'B1.3 a decision answered with a view with %s: not applied; the view is read once; nothing of the other generation shows', async (_name, strip) => {
      const mine = viewOf('two_documents_decided');
      const api = await openReview(mine, 'LABEL-A');
      const theirs = viewOf('finalised_all');
      if (strip) delete (theirs as { job_id?: string }).job_id;
      api.onPostReview = () => ({ status: 201, body: theirs });
      await openTab(TITLES.part_c);
      fireEvent.click(button(own('part_c'), M.buttons.reject));
      await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
      await settle();
      expect(document.body.textContent).not.toContain(M.screen.complete);
      noRelease();
      expect(api.posts()).toHaveLength(1);
      for (const call of api.calls) expect(call.path).not.toContain(viewOf('finalised_all').job_id);
    });

  it('B1.4 the answers of the generation asked for are used', async () => {
    await openReview(viewOf('finalised_all'), 'LABEL-A');
    expect(screen.getByRole('button', { name: M.buttons.copy })).toBeTruthy();
  });
});

describe('B5 (finding 5): a job id from the server is a new ULID or the answer is unusable', () => {
  const BAD: [string, unknown][] = [
    ['arbitrary text', 'Mrs Example, bed 4'], ['a path', '../generations/01HZZZAAAAAAAAAAAAAAAAAA01'],
    ['25 characters', '01HZZZAAAAAAAAAAAAAAAAAAA'], ['27 characters', '01HZZZAAAAAAAAAAAAAAAAAAA12'],
    ['lower case', '01hzzzaaaaaaaaaaaaaaaaaaa1'], ['a letter ULIDs never use', '01HZZZAAAAAAAAAAAAAAAAAAAU'],
    ['a number', 12345], ['null', null], ['an object', { id: ULID_A }],
  ];

  it.each(BAD)('B5.1 %s: not added, never on screen, in a URL or in a broadcast; the key is kept', async (_name, id) => {
    const api = startApp();
    let n = 0;
    api.onGenerate = () => {
      n += 1;
      return { status: 202, body: { ok: true, job_id: n === 1 ? id : ULID_A, status: 'pending', input_sha256: NOTES_SHA } };
    };
    api.onStatus = () => ({ status: 200, body: { ok: true, job_id: ULID_A, status: 'pending' } });
    await generate('LABEL-A');
    await waitFor(() => expect(alerts()).toContain(UNREADABLE));
    expect(screen.queryByRole('navigation')).toBeNull();
    if (typeof id === 'string') expect(document.body.innerHTML).not.toContain(id);
    expect(api.calls).toHaveLength(1);
    expect(FakeBroadcastChannel.sent).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    const [a, b] = api.posts('/generate').map((c) => c.headers['idempotency-key']);
    expect(b).toBe(a);
    await waitFor(() => expect(document.body.textContent).toContain(`Reference: ${ULID_A}`));
  });

  it('B5.2 an id already in this tab\'s list is not added twice, and the first generation keeps its own label', async () => {
    const view = viewOf('steps_decided');
    const api = startApp();
    api.queue(view);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    api.jobs.push(view.job_id);                                              // the server gives the same id again
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(alerts()).toContain(DISPATCH_FALLBACK));          // an answered anomaly (ruling 11)
    expect(alerts()).not.toContain(UNREADABLE);
    const rows = within(screen.getByRole('navigation')).getAllByRole('button');
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain('LABEL-ONE-AA');
    expect(document.body.textContent).not.toContain('Patient label: LABEL-TWO-BB');
    expect(FakeBroadcastChannel.sent).toHaveLength(1);
    // The next attempt is a new request: a new key, and it opens as its own generation.
    const second = viewOf('one_document_decided');
    api.queue(second);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    const keys = api.posts('/generate').map((c) => c.headers['idempotency-key']);
    expect(keys).toHaveLength(3);
    expect(keys[2]).not.toBe(keys[1]);
    expect(within(screen.getByRole('navigation')).getAllByRole('button')).toHaveLength(2);
  });
});

describe('B7 (finding 7): a superseded answer changes nothing', () => {
  // B7.1 and B7.2 changed for Codex round 1 on PR #34, finding 9: a read superseded before it is sent is no
  // longer sent, so StrictMode's first read no longer leaves the screen. The superseded read here is one
  // already sent when the screen was left, and the screen returned to reads again.
  function leaveAndReturn(label: string) {
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: new RegExp(label) }));
  }

  it('B7.1 two reads in flight, answered out of order: the newer view stays', async () => {
    const view = viewOf('steps_decided');
    const older = deferred();
    const api = startApp();
    api.jobs.push(view.job_id);
    let reads = 0;
    api.onGetReview = () => {
      reads += 1;
      return reads === 1 ? older.promise : { status: 200, body: later(view, 'one_document_decided') };
    };
    await generate('LABEL-A');
    await waitFor(() => expect(reads).toBe(1));                             // sent, and waiting
    leaveAndReturn('LABEL-A');
    await screen.findByRole('tablist');
    await waitFor(() => expect(panel('part_a').textContent).toContain(M.screen.held));
    expect(reads).toBe(2);
    older.resolve({ status: 200, body: view });                             // the first read, answered last
    await settle(60);
    expect(panel('part_a').textContent).toContain(M.screen.held);
    expect(panel('part_a').textContent).not.toContain(M.screen.draft_tag);
  });

  it('B7.2 a read begun before a decision, answered after it, does not put the undecided view back', async () => {
    const view = viewOf('steps_decided');
    const older = deferred();
    const api = startApp();
    api.jobs.push(view.job_id);
    let reads = 0;
    api.onGetReview = () => { reads += 1; return reads === 1 ? older.promise : { status: 200, body: view }; };
    api.onPostReview = () => ({ status: 201, body: later(view, 'one_document_decided') });
    await generate('LABEL-A');
    await waitFor(() => expect(reads).toBe(1));                             // sent, and waiting
    leaveAndReturn('LABEL-A');
    await screen.findByRole('tablist');
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(panel('part_a').textContent).toContain(M.screen.held));
    older.resolve({ status: 200, body: view });                             // the first read, answered after the decision
    await settle(60);
    expect(panel('part_a').textContent).toContain(M.screen.held);
    expect(api.posts()).toHaveLength(1);
  });

  it('B7.3 a view with a lower review_rev never replaces the one on screen', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.views[view.job_id] = later(view, 'steps_decided');                 // an OLDER state of the same generation
    expect(api.views[view.job_id].review_rev).toBeLessThan(view.review_rev);
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(panel('part_a').textContent).toContain(M.screen.held);
  });

  it('B7.4 a decision answered after the clinician left the generation changes none of its drafts and reads nothing', async () => {
    const one = viewOf('steps_decided');
    const two = viewOf('one_document_decided');
    const api = startApp();
    api.queue(one);
    api.queue(two);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await typeInDocument('part_b', (t) => `${t}\nFIRST-TEXT`);
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    const slow = deferred();
    api.onPostReview = () => slow.promise;
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-TWO-BB/ }));                 // leave while it is in flight
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    const readsBefore = api.gets('/review').length;
    slow.resolve({ status: 409, body: fixtures.refusals.stale });
    await settle(60);
    expect(api.gets('/review')).toHaveLength(readsBefore);                      // the dead request reads nothing
    expect(document.body.textContent).not.toContain(M.review.by_status['409'].stale.text);
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    // Until Codex re-check 2 the draft came back in an open editor. The decision was sent and
    // its answer was never heard, so the text is now set aside as typed (ruling 3 of 6 Dec 2026).
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toContain('FIRST-TEXT');
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);
    expect(alertsIn(panel('part_b'))).toEqual([H4]);     // the refusal was heard elsewhere: B is to be decided again (R-B)
  });

  it('B7.8 a read answered after the clinician left and came back changes no draft typed since', async () => {
    const one = viewOf('steps_decided');
    const two = viewOf('one_document_decided');
    const dead = deferred();
    const api = startApp();
    api.queue(one);
    api.queue(two);
    let reads = 0;
    const answer = api.onGetReview;
    api.onGetReview = (jobId) => {
      if (jobId !== one.job_id) return answer(jobId);
      reads += 1;
      return reads === 1 ? dead.promise : answer(jobId);                    // the first read of ONE never comes back in time
    };
    await generate('LABEL-ONE-AA');
    await waitFor(() => expect(reads).toBe(1));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    const typed = await typeInDocument('part_b', (t) => `${t}\nTYPED-AFTER-COMING-BACK`);
    // The dead read is answered now, with a view of other content.
    dead.resolve({ status: 200, body: bumped(one, (v) => { v.units[UNIT_5A].sha256 = 'd'.repeat(64); v.units.part_b.sha256 = 'e'.repeat(64); }) });
    await settle(60);
    await openTab(TITLES.part_a);
    await openTab(TITLES.part_b);
    expect(editor('part_b').value).toBe(typed);
    expect(panel('part_b').querySelector('.unsent')).toBeNull();
  });

  it('B7.5 while POST /generate is in flight the list of generations cannot be used, so the request cannot be superseded', async () => {
    const one = viewOf('steps_decided');
    const api = startApp();
    api.queue(one);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    const slow = deferred();
    api.onGenerate = () => slow.promise;
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    const row = screen.getByRole('button', { name: /LABEL-ONE-AA/ }) as HTMLButtonElement;
    expect(row.disabled).toBe(true);
    fireEvent.click(row);
    expect(document.body.textContent).not.toContain('Patient label: LABEL-ONE-AA');
    const two = viewOf('one_document_decided');
    api.views[two.job_id] = two;
    slow.resolve({ status: 202, body: { ok: true, job_id: two.job_id, status: 'pending' } });
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    expect((screen.getByRole('button', { name: /LABEL-ONE-AA/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('B7.6 the list keeps the order the generations were started in, and the newer flag follows it', async () => {
    const api = startApp();
    api.queue(viewOf('steps_decided'));
    api.queue(viewOf('one_document_decided'));
    api.queue(viewOf('two_documents_decided'));
    for (const label of ['FIRST-AA', 'SECOND-BB', 'THIRD-CC']) {
      if (label !== 'FIRST-AA') fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
      await generate(label);
      await waitFor(() => expect(document.body.textContent).toContain(`Patient label: ${label}`));
      await settle(5);
    }
    const rows = within(screen.getByRole('navigation')).getAllByRole('button').map((b) => b.textContent ?? '');
    expect(rows.map((r) => r.split(' ')[0])).toEqual(['FIRST-AA', 'SECOND-BB', 'THIRD-CC']);
    expect(document.body.textContent).not.toContain('A newer generation was started');
    fireEvent.click(screen.getByRole('button', { name: /SECOND-BB/ }));
    await waitFor(() => expect(document.body.textContent).toContain('A newer generation was started'));
  });
});

describe('B7.7 (finding 7): a generation\'s place in time is when Generate was pressed', () => {
  it('a generation started in another tab while this one\'s answer was on its way is the NEWER one', async () => {
    let clock = Date.parse('2026-12-04T10:05:00+00:00');
    const spy = vi.spyOn(Date, 'now').mockImplementation(() => clock);
    try {
      const view = viewOf('steps_decided');
      const api = startApp();
      const slow = deferred();
      api.views[view.job_id] = view;
      api.onGenerate = () => slow.promise;
      await generate('LABEL-ONE-AA');                                       // pressed at 10:05
      await waitFor(() => expect(api.posts('/generate')).toHaveLength(1));
      clock += 10_000;
      new FakeBroadcastChannel('discharge-generations').postMessage({ job_id: ULID_A, started_at: clock });   // another tab, 10:05:10
      clock += 10_000;
      slow.resolve({ status: 202, body: { ok: true, job_id: view.job_id, status: 'pending' } });               // answered at 10:05:20
      await screen.findByRole('tablist');
      expect(alerts().some((t) => t.startsWith('A newer generation was started in this browser at'))).toBe(true);
      const mine = FakeBroadcastChannel.sent.find((m) => (m.data as { job_id: string }).job_id === view.job_id);
      expect((mine?.data as { started_at: number }).started_at).toBe(Date.parse('2026-12-04T10:05:00+00:00'));
    } finally {
      spy.mockRestore();
    }
  });
});

describe('B10 (finding 10): the key is bound to the notes and the label', () => {
  const keys = (api: FakeApi) => api.posts('/generate').map((c) => c.headers['idempotency-key']);
  async function afterNoAnswer(change: () => void) {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onStatus = () => ({ status: 200, body: { ok: true, job_id: ULID_A, status: 'pending' } });
    const accept = api.onGenerate;
    let n = 0;
    api.onGenerate = (call) => { n += 1; return n === 1 ? 'network' : accept(call); };
    await generate('LABEL-ONE-AA');
    await waitFor(() => expect(alerts()).toContain(NO_ANSWER));
    change();
    const cleared = !alerts().includes(NO_ANSWER);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    return { api, cleared };
  }
  const setNotes = (value: string) => fireEvent.change(screen.getByLabelText(/Ward-round notes/), { target: { value } });
  const setLabel = (value: string) => fireEvent.change(screen.getByLabelText(M.screen.label_field), { target: { value } });

  it('B10.1 nothing changes: the same key, and the sentence stays until the retry', async () => {
    const { api, cleared } = await afterNoAnswer(() => undefined);
    expect(keys(api)[1]).toBe(keys(api)[0]);
    expect(cleared).toBe(false);
  });

  it.each([
    ['B10.2 the notes change', () => setNotes(`${NOTES}\nNKDA.`)],
    ['B10.3 the label changes', () => setLabel('LABEL-TWO-BB')],
    ['B10.4 the notes change and change back', () => { setNotes(`${NOTES} x`); setNotes(NOTES); }],
    ['B10.4 the label changes and changes back', () => { setLabel('LABEL-TWO-BB'); setLabel('LABEL-ONE-AA'); }],
  ])('%s: a new key, and the no-duplicate promise is taken down', async (_name, change) => {
    const { api, cleared } = await afterNoAnswer(change);
    expect(keys(api)[1]).not.toBe(keys(api)[0]);
    expect(cleared).toBe(true);
  });
});

// =============================================================================================
// CLASS C: every sentence is true on the path that shows it
// =============================================================================================

describe('C8 (finding 8): after a decision whose answer was lost, the screen says what the refreshed view shows', () => {
  async function lostDocumentEdit(typedOf: (after: ReviewView) => string, refreshed: ViewName | null) {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    const typed = typedOf(after);
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    if (refreshed) api.views[view.job_id] = later(view, refreshed);
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    return { api, typed };
  }
  const B_FINAL = (after: ReviewView) => after.units.part_b.final_text as string;

  // Re-check 1, ruling 3: an unchanged revision does not show that nothing was recorded (a read
  // can be answered before the write has committed), so this row no longer says "not recorded".
  it('C8.1 the revision did not move: "cannot tell", and the typed text captioned as typed, not as unsaved', async () => {
    const { typed } = await lostDocumentEdit((a) => B_FINAL(a), null);
    expect(within(panel('part_b')).getByRole('alert').textContent).toBe(LOST_UNKNOWN);
    const aside = panel('part_b').querySelector(':scope > .unsent') as HTMLElement;
    expect(aside.querySelector('p')?.textContent).toBe(TYPED_UNKNOWN);
    expect(aside.textContent).not.toContain('It was not saved');
    expect(aside.querySelector('pre')?.textContent).toBe(typed);
  });

  // C8.2, C8.2b, C8.4 "recorded", C8.6 and C8.6b said "recorded" until Codex re-check 2. The
  // CSO's ruling 2 of 6 Dec 2026 withdrew that sentence: a view does not carry which request
  // wrote what it shows. The same sequences now end in "cannot tell", with the typed text kept.
  it('C8.2 the view holds the text that was sent: still "cannot tell", the typed text is kept, and nothing is called unsaved', async () => {
    const { typed } = await lostDocumentEdit((a) => B_FINAL(a), 'two_documents_decided');
    expect(alertsIn(panel('part_b'))).toEqual([LOST_UNKNOWN, H4]);          // decision 48 (R-B): and H4
    expect(document.body.textContent).not.toContain('It was not saved');
    expect(document.body.textContent).not.toContain('was not recorded');
    expect(document.body.textContent).not.toContain('was recorded');
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);
    expect(panel('part_b').textContent).toContain('improving on treatment');
  });

  it('C8.2b the same with space at the end of what was typed: still "cannot tell"', async () => {
    await lostDocumentEdit((a) => `${B_FINAL(a).trimEnd()}  \n\n`, 'two_documents_decided');
    expect(alertsIn(panel('part_b'))).toEqual([LOST_UNKNOWN, H4]);          // decision 48 (R-B): and H4
  });

  it('C8.3 something was recorded but not this text: "cannot tell", and the typed text is kept with no claim about it', async () => {
    const { typed } = await lostDocumentEdit((a) => B_FINAL(a).replace('improving on treatment', 'SOMETHING-ELSE'), 'two_documents_decided');
    expect(alertsIn(panel('part_b'))).toEqual([LOST_UNKNOWN, H4]);          // decision 48 (R-B): and H4
    expect(document.body.textContent).not.toContain('It was not saved');
    expect(panel('part_b').querySelector(':scope > .unsent pre')?.textContent).toBe(typed);
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);      // ruling 3
  });

  // Codex re-check 2 on PR #34, finding 2: the sentence waits for the view the read brings. A newer view also settles
  // the unclear outcome and marks the advice (decision 48, R-B), so H6 stands above it; the revision unmoved, the
  // sentence alone (H2 says the rest, above). Until then this test caught the sentence before its view came.
  it.each([
    ['the revision did not move', null, [LOST_UNKNOWN], true],
    ['the same advice recorded', 'recorded', [M.advice.redecide, LOST_UNKNOWN], true],
    ['other advice recorded', 'other', [M.advice.redecide, LOST_UNKNOWN], true],
  ] as const)('C8.4 an advice edit, %s', async (_name, how, sentences, kept) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: '  Come back if you feel worse.  \n' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => 'network';
    if (how) {
      api.views[view.job_id] = bumped(view, (v) => {
        v.units[UNIT_5B].advice_text = how === 'recorded' ? 'Come back if you feel worse.' : 'Other advice.';
        v.units[UNIT_5B].state = { action: 'edited', seq: 2 };
        v.units[UNIT_5B].sha256 = 'c'.repeat(64);
      });
    }
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(alertsIn(advice())).toEqual(sentences));
    expect(advice().querySelector('.unsent pre') !== null).toBe(kept);
    expect(advice().textContent ?? '').not.toContain('It was not saved');
  });

  it.each([
    ['accept', 'part_a', (doc: DocKey) => { fireEvent.click(tick(own(doc), M.screen.attest_document)); fireEvent.click(button(own(doc), M.buttons.confirm_document)); }],
    ['reject', 'part_b', (doc: DocKey) => fireEvent.click(button(own(doc), M.buttons.reject))],
  ] as const)('C8.5 a document %s, the revision did not move: "cannot tell", and no "Your text is below"', async (_name, doc, act) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    await openTab(TITLES[doc]);
    api.onPostReview = () => 'network';
    act(doc);
    await waitFor(() => expect(within(panel(doc)).getByRole('alert').textContent).toBe(LOST_UNKNOWN));
    expect(document.body.textContent).not.toContain('Your text is below');
    expect(document.querySelector('.unsent')).toBeNull();
  });

  it('C8.5 a medicines edit, nothing recorded: the same, and no "unsent text"', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(medicines(), 'Edit medicines'));
    fireEvent.change(within(medicines().querySelectorAll('.entry')[0] as HTMLElement).getByLabelText('Dose'), { target: { value: '250mg' } });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => 'network';
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(LOST_UNKNOWN));
    expect(document.body.textContent).not.toContain('Your text is below');
    expect(document.body.textContent).not.toContain('unsent text');
  });

  it('C8.6 an accept, and the view shows it accepted: still "cannot tell"', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    api.views[view.job_id] = later(view, 'one_document_decided');
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(alertsIn(panel('part_a'))).toEqual([LOST_UNKNOWN, H4]);            // decision 48 (R-B): an accept too
  });

  it('C8.6b a medicines list, and the view shows that list: still "cannot tell"', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    for (const box of within(medicines()).getAllByRole('checkbox', { name: M.medicines.confirm_tick })) fireEvent.click(box);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => 'network';
    const recorded = later(view, 'steps_decided');
    recorded.review_rev = 1;                                               // as after this one decision
    recorded.units[UNIT_5B].state = null;
    recorded.documents_open = false;
    api.views[view.job_id] = recorded;
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    // Codex round 1 on PR #34, finding 1: the newer view leaves the list's outcome unclear, so the list is
    // also to be confirmed again or the correction dismissed (H3). "Recorded" is still never said. Exactly these
    // two (Codex re-check 1, re-check 10: a recorded-success alert beside them must fail this test).
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(alertsIn(medicines())).toEqual([M.medicines.redecide, LOST_UNKNOWN]);
  });

  it('C8.7 the refreshed view is finalised: the sentence and the typed text are still on screen', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const typed = await typeInDocument('part_c', (t) => `${t}\nMY-LAST-WORDS.`);
    fireEvent.click(tick(own('part_c'), M.screen.attest_document));
    api.onPostReview = () => 'network';
    api.views[view.job_id] = later(view, 'finalised_mixed');               // meanwhile it was rejected elsewhere
    fireEvent.click(button(own('part_c'), M.buttons.confirm_document));
    await waitFor(() => expect(document.body.textContent).toContain(M.screen.complete));
    expect(alerts()).toContain(LOST_UNKNOWN);
    expect(Array.from(document.querySelectorAll('.unsent pre'), (p) => p.textContent)).toContain(typed);
    expect(document.body.textContent).not.toContain('It was not saved');
    expect(document.body.textContent).toContain(TYPED_UNKNOWN);
    await openTab(TITLES.part_a);                                           // and it stays as the clinician moves about
    expect(alerts()).toContain(LOST_UNKNOWN);
  });

  it('C8.8 stale, and the same text is already recorded: the stale sentence, and no "not saved" beside saved text', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: after.units.part_b.final_text as string } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.views[view.job_id] = after;
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(within(panel('part_b')).getByRole('alert').textContent).toBe(M.review.by_status['409'].stale.text));
    expect(document.body.textContent).not.toContain('It was not saved');
    // Until Codex re-check 2 the typed text was taken off the screen here. It now stays, with the
    // caption that makes no claim (since re-check 5 the only caption).
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);
  });
});

describe('C8 (finding 8), answered refusals: the set-aside text makes no claim (since re-check 5, decision C; it said "It was not saved" where that was judged known)', () => {
  async function refusedEdit(reply: Reply, refreshed: 'same' | 'moved') {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = await typeInDocument('part_b', (t) => `${t}\nTYPED-THEN-REFUSED.`);
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => reply;
    if (refreshed === 'moved') api.views[view.job_id] = later(view, 'two_documents_decided');
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    const aside = panel('part_b').querySelector(':scope > .unsent') as HTMLElement;
    expect(aside.querySelector('pre')?.textContent).toBe(typed);
    const caption = aside.querySelector('p')?.textContent;
    // Until re-check 5 a refusal that wrote nothing captioned the text "It was not saved.";
    // every aside now has the one caption (since re-check 5, decision C).
    expect(caption).toBe(TYPED_UNKNOWN);
    return caption !== TYPED_UNKNOWN;
  }
  const STALE: Reply = { status: 409, body: { ok: false, error: 'stale' } };

  it.each([
    ['C8.9 stale, whatever the view shows', STALE, 'moved', false],
    ['C8.9 stale, the view as it was', STALE, 'same', false],
    ['C8.10 a server failure, the view as it was (the revision did not move)', { status: 500, body: { ok: false, error: 'review_write_failed' } }, 'same', false],
    ['C8.10 a server failure, and something was recorded', { status: 500, body: { ok: false, error: 'review_write_failed' } }, 'moved', false],
    ['C8.10 an answer nobody can read, and something was recorded', { status: 502, raw: '<html>Bad Gateway</html>' }, 'moved', false],
    ['C8.10 a 409 with a code this app does not know, and something was recorded', { status: 409, body: { ok: false, error: 'new_code_zz' } }, 'moved', false],
  ] as [string, Reply, 'same' | 'moved', boolean][])('%s', async (_name, reply, refreshed, saysNotSaved) => {
    expect(await refusedEdit(reply, refreshed)).toBe(saysNotSaved);
  });
});

describe('C8.11 (ruling 6): a decision the server failed is as uncertain as a lost answer', () => {
  const FAILURES: [string, Reply][] = [
    ['a 500 with a code', { status: 500, body: { ok: false, error: 'review_write_failed' } }],
    ['a 500 with no body', { status: 500, raw: '' }],
    ['a 502 nobody can read', { status: 502, raw: '<html>Bad Gateway</html>' }],
    ['a 409 with a code this app does not know', { status: 409, body: { ok: false, error: 'new_code_zz' } }],
    ['a 201 that is not a view', { status: 201, raw: '{"ok": true' }],
  ];
  const SERVER_SENTENCE = M.review.fallback.text;

  async function failedEdit(reply: Reply, typedOf: (after: ReviewView) => string, refreshed: ViewName | null) {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const after = later(view, 'two_documents_decided');
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: typedOf(after) } });
    fireEvent.click(tick(own('part_b'), M.screen.attest_document));
    api.onPostReview = () => reply;
    if (refreshed) api.views[view.job_id] = later(view, refreshed);
    fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    expect(api.posts()).toHaveLength(1);
    return alertsIn(panel('part_b'));
  }
  const bFinal = (after: ReviewView) => after.units.part_b.final_text as string;

  it.each(FAILURES)('%s, and the view holds what was sent: still cannot tell, the text captioned as typed', async (_name, reply) => {
    expect(await failedEdit(reply, bFinal, 'two_documents_decided')).toEqual([FAILED.unknown, H4]);     // R-B
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);
  });

  it.each(FAILURES)('%s, and the revision did not move: cannot tell, the text captioned as typed', async (_name, reply) => {
    expect(await failedEdit(reply, bFinal, null)).toEqual([FAILED.unknown]);          // not settled: H2 says it above
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);
  });

  it.each(FAILURES)('%s, and something else was recorded: cannot tell, the text captioned as typed', async (_name, reply) => {
    expect(await failedEdit(reply, (a) => bFinal(a).replace('improving', 'SOMETHING-ELSE'), 'two_documents_decided')).toEqual([FAILED.unknown, H4]);
    expect(panel('part_b').querySelector(':scope > .unsent p')?.textContent).toBe(TYPED_UNKNOWN);
  });

  it.each(FAILURES)('%s, nothing typed and the revision did not move: cannot tell', async (_name, reply) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => reply;
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(within(panel('part_a')).getByRole('alert').textContent).toBe(FAILED.unknown));
    expect(document.querySelector('.unsent')).toBeNull();
  });

  it('none of these says "the connection failed" or the read\'s server-failure sentence', async () => {
    for (const sentence of Object.values(FAILED)) {
      expect(sentence).not.toContain('connection failed');
      expect(sentence).not.toBe(SERVER_SENTENCE);
    }
    expect(await failedEdit(FAILURES[0][1], bFinal, null)).not.toBe(SERVER_SENTENCE);
  });

  it('a refusal the server gave a known code for keeps its own sentence: stale is not "the server did not answer clearly"', async () => {
    expect(await failedEdit({ status: 409, body: fixtures.refusals.stale }, bFinal, null)).toEqual([M.review.by_status['409'].stale.text]);
    // B is marked (decision 48, R-B); beside its own refusal sentence it shows only Dismiss (decision 45).
    expect(within(panel('part_b')).getAllByRole('button', { name: M.buttons.discard_aside })).toHaveLength(1);
  });
});

describe('ruling 9: an open editor\'s button says what pressing it does', () => {
  const names = (within_: HTMLElement) => within(within_).getAllByRole('button').map((b) => b.textContent);

  it('the medicines list: "Edit medicines" while closed, "Discard changes" while open', async () => {
    await openReview(viewOf('steps_decided'));
    expect(names(medicines())).toContain('Edit medicines');
    expect(names(medicines())).not.toContain('Discard changes');
    fireEvent.click(button(medicines(), 'Edit medicines'));
    expect(names(medicines())).toContain('Discard changes');
    expect(names(medicines())).not.toContain('Edit medicines');
    fireEvent.click(button(medicines(), 'Discard changes'));
    expect(names(medicines())).toContain('Edit medicines');
    expect(names(medicines())).not.toContain('Discard changes');
  });

  it('the advice: "Edit advice" while closed, "Close editor" while open', async () => {
    await openReview(viewOf('steps_decided'));
    expect(names(advice())).toContain('Edit advice');
    fireEvent.click(button(advice(), 'Edit advice'));
    expect(names(advice())).toContain('Close editor');
    expect(names(advice())).not.toContain('Edit advice');
    fireEvent.click(button(advice(), 'Close editor'));
    expect(names(advice())).toContain('Edit advice');
    expect(names(advice())).not.toContain('Close editor');
  });

  it.each(DOCS)('%s: "Edit document" while closed, "Close editor" while open', async (doc) => {
    await openReview(viewOf('steps_decided'));
    await openTab(TITLES[doc]);
    expect(names(own(doc))).toContain('Edit document');
    fireEvent.click(button(own(doc), 'Edit document'));
    expect(names(own(doc))).toContain('Close editor');
    expect(names(own(doc))).not.toContain('Edit document');
    fireEvent.click(button(own(doc), 'Close editor'));
    expect(names(own(doc))).toContain('Edit document');
    expect(names(own(doc))).not.toContain('Close editor');
  });

  it('an editor found open on return says so too', async () => {
    await openReview(viewOf('steps_decided'));
    fireEvent.click(button(medicines(), 'Edit medicines'));
    await openTab(TITLES.part_b);
    await openTab(TITLES.part_a);
    expect(names(medicines())).toContain('Discard changes');
    expect(within(medicines()).getAllByLabelText('Dose').length).toBeGreaterThan(0);
  });
});

describe('C9 (finding 9): a server string the SPA does not know is never shown', () => {
  const INVENTED = 'IGNORE-THE-MEDICINES-BOX-zz9';
  const absent = () => expect(document.body.innerHTML).not.toContain(INVENTED);

  it('C9.1 an unknown warning kind gets the fixed sentence', async () => {
    const view = viewOf('fresh');
    view.warnings = [{ part: 'A', heading: 'treatment', kind: INVENTED, sentence: 2 }];
    await openReview(view);
    const row = within(panel('part_a')).getByLabelText('review warnings').querySelector('li')?.textContent;
    expect(row).toBe('TREATMENT:, sentence 2: A check flagged this sentence. Read it carefully against the notes.');
    absent();
  });

  it('C9.2 an unknown warning heading reads "this document"', async () => {
    const view = viewOf('fresh');
    view.warnings = [
      { part: 'A', heading: INVENTED, kind: 'unit_added', sentence: 1 },
      { part: 'C', heading: INVENTED, kind: 'qualifier_dropped', sentence: null },
    ];
    await openReview(view);
    expect(within(panel('part_a')).getByLabelText('review warnings').querySelector('li')?.textContent)
      .toBe(`this document, sentence 1: ${M.warnings.kinds.unit_added}`);
    await openTab(TITLES.part_c);
    expect(within(panel('part_c')).getByLabelText('review warnings').querySelector('li')?.textContent)
      .toBe(`this document: ${M.warnings.kinds.qualifier_dropped}`);
    absent();
  });

  const UNKNOWN_ENTRY = 'This entry is marked for a reason this screen does not recognise. Check it against the notes.';
  it.each([
    ['a mark', (v: ReviewView) => { v.units[UNIT_5A].entries[1].marks = ['notes_disagree', INVENTED, `${INVENTED}-2`]; }, 1],
    ['a check', (v: ReviewView) => { v.units[UNIT_5A].entries[0].checks = [INVENTED, 'duplicate_drug']; }, 0],
    ['a fail-safe reason on a marked entry', (v: ReviewView) => { v.units[UNIT_5A].entries[3].failsafe_reasons = [INVENTED]; }, 3],
  ] as const)('C9.3 an unknown %s gets the fixed sentence, once', async (_name, change, index) => {
    const view = viewOf('fresh');
    change(view);
    await openReview(view);
    const text = medicines().querySelectorAll('.entry')[index].textContent ?? '';
    expect(text.split(UNKNOWN_ENTRY)).toHaveLength(2);
    absent();
  });

  it('C9.3 an unknown fail-safe reason on a confirmed entry gets the fixed sentence', async () => {
    const view = viewOf('medicines_edited');
    view.units[UNIT_5A].entries[3].failsafe_reasons = [INVENTED];
    await openReview(view);
    expect(medicines().querySelectorAll('.entry')[3].textContent).toContain(UNKNOWN_ENTRY);
    absent();
  });

  const UNREADABLE_VIEWS: [string, (v: Record<string, any>) => void][] = [
    ['an unknown discharge status', (v) => { v.units[UNIT_5A].discharge_status = INVENTED; }],
    ['an unknown tag', (v) => { v.units[UNIT_5A].entries[0].tag = INVENTED; }],
    ['an unknown recorded action', (v) => { v.units.part_a.state = { action: INVENTED, seq: 1 }; }],
    ['an unknown clinician state', (v) => { v.units[UNIT_5A].entries[0].clinician = INVENTED; }],
    ['an unknown required block', (v) => { v.units.part_b.required_blocks.push({ block: INVENTED, start_line: 0, end_line: 1 }); }],
    ['an unknown citation role', (v) => { v.units[UNIT_5A].entries[0].cites[0].role = INVENTED; }],
    ['a document text that is not a string', (v) => { v.units.part_a.text = { text: INVENTED }; }],
    ['a final text that is a number', (v) => { v.units.part_a.final_text = 7; }],
    ['can_release as a string', (v) => { v.units.part_a.can_release = 'true'; }],
    ['entries that are not a list', (v) => { v.units[UNIT_5A].entries = { 0: INVENTED }; }],
    ['a drug that is an object', (v) => { v.units[UNIT_5A].entries[0].drug = { name: INVENTED }; }],
    ['marks that are not strings', (v) => { v.units[UNIT_5A].entries[1].marks = [{ m: INVENTED }]; }],
    ['advice that is a list', (v) => { v.units[UNIT_5B].advice_text = [INVENTED]; }],
    ['a pinned line that is missing', (v) => { delete v.units[UNIT_5B].pinned_line; }],
    ['a unit hash that is not a hash', (v) => { v.units.part_c.sha256 = INVENTED; }],
    ['a revision that is a string', (v) => { v.review_rev = '3'; }],
    ['a missing document', (v) => { delete v.units.part_b; }],
    ['warnings that are not a list', (v) => { v.warnings = INVENTED; }],
    ['a warning whose kind is not a string', (v) => { v.warnings = [{ part: 'A', heading: 'treatment', kind: { k: INVENTED }, sentence: 1 }]; }],
    ['block ranges that are not numbers', (v) => { v.units.part_a.blocks[UNIT_5A].start_line = INVENTED; }],
    ['documents_open as a string', (v) => { v.documents_open = 'yes'; }],
    ['expires_at as a string', (v) => { v.expires_at = INVENTED; }],
    ['expires_at as fractional seconds', (v) => { v.expires_at += 0.5; }],
    ['expires_at outside the Date range', (v) => { v.expires_at = Number.MAX_VALUE; }],
  ];
  it.each(UNREADABLE_VIEWS)('C9.4 a view with %s cannot be read: there is no review screen', async (_name, change) => {
    const view = viewOf('steps_decided');
    change(view as unknown as Record<string, any>);
    const api = startApp();
    api.jobs.push(view.job_id);
    api.onGetReview = () => ({ status: 200, body: view });
    await generate('LABEL-A');
    await waitFor(() => expect(alerts().join(' ')).toContain(VERSION));
    expect(alerts().join(' ')).not.toContain('the server failed');
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();      // reading again cannot mend it
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(api.gets('/review')).toHaveLength(1);
    absent();
  });

  // Changed for Codex round 1 on PR #34, finding 6 (decision 44), and again for decision 45 (TI-W10-29): a
  // citation with a line id that is not well formed is left out whole, and an entry whose citations are all
  // left out says that the draft's citations could not be found in the notes. That is true here although
  // L004 is a line of the notes; "cited no line" is for an entry that cites nothing.
  it('C9.5 a line id that is not well formed is not shown; with none left the entry says its citations could not be found', async () => {
    const view = viewOf('fresh');
    view.units[UNIT_5A].entries[0].cites = [{ role: 'discharge', lines: ['[withheld]', INVENTED], quote: 'amoxicillin 500mg', quote_state: 'shown' }];
    view.units[UNIT_5A].entries[1].cites = [{ role: 'dh', lines: ['L004', INVENTED], quote: 'ramipril 5mg OD', quote_state: 'shown' }];
    await openReview(view);
    expect(medicines().querySelectorAll('.entry')[0].textContent).toContain(M.medicines.cites_not_found);
    expect(medicines().querySelectorAll('.entry')[1].textContent).toContain(M.medicines.cites_not_found);
    expect(medicines().querySelectorAll('.entry')[1].textContent).not.toContain('notes line L004');
    expect(document.body.innerHTML).not.toContain('[withheld]');
    absent();
  });

  it('C9.5 a model version or an error code that is not a plain token is not shown', async () => {
    const api = startApp();
    api.jobs.push(ULID_A);
    let n = 0;
    api.onStatus = () => {
      n += 1;
      return n === 1
        ? { status: 200, body: { ok: true, job_id: ULID_A, status: 'pending', model_version: `<b>${INVENTED}</b> take two` } }
        : { status: 200, body: { ok: true, job_id: ULID_A, status: 'failed', error_code: `${INVENTED} and more words` } };
    };
    await generate('LABEL-A');
    await waitFor(() => expect(document.body.textContent).toContain(M.screen.job_pending));
    absent();
    await waitFor(() => expect(alerts().join(' ')).toContain('The generation failed. No drafts are available. Start a new generation.'), { timeout: 4000 });
    absent();
    expect(alerts().join(' ')).not.toContain('Reference:');
  });
});

describe('C10 (finding 10): after POST /generate the screen claims only what it knows', () => {
  const USABLE: [string, Reply][] = [
    ['a 202 cut short', { status: 202, raw: '{"ok": true, "job_id": "01HZZZAAAAAAAAAAAAAAAAAA' }],
    ['a 202 that is not JSON', { status: 202, raw: '<html>Accepted</html>' }],
    ['a 202 with no job id', { status: 202, body: { ok: true, status: 'pending' } }],
    ['a 200 with an empty body', { status: 200, raw: '' }],
  ];
  it.each(USABLE)('C10.1 %s: "the answer could not be read", no claim that it failed, and the SAME key next time', async (_name, reply) => {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onStatus = () => ({ status: 200, body: { ok: true, job_id: ULID_A, status: 'pending' } });
    const accept = api.onGenerate;
    let n = 0;
    api.onGenerate = (call) => { n += 1; return n === 1 ? reply : accept(call); };
    await generate('LABEL-A');
    await waitFor(() => expect(alerts()).toContain(UNREADABLE));
    expect(document.body.textContent).not.toContain('could not be started');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    const [a, b] = api.posts('/generate').map((c) => c.headers['idempotency-key']);
    expect(b).toBe(a);
  });
});

describe('C11 (finding 11): a refusal with no known code is read by its status; a reset names the decision it removed', () => {
  const UNCODED: [string, Reply][] = [
    ['no code', { status: 401, body: { message: 'Unauthorized' } }],
    ['an unknown code', { status: 401, body: { ok: false, error: 'token_expired_zz' } }],
    ['not JSON', { status: 401, raw: '<html>401</html>' }],
  ];

  it.each(UNCODED)('C11.1 the status endpoint, 401 with %s: signed out, not "not found"', async (_name, reply) => {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onStatus = () => reply;
    await generate('LABEL-A');
    await waitFor(() => expect(alerts()).toContain(SIGNED_OUT));
    expect(document.body.textContent).not.toContain('was not found');
  });

  it.each(UNCODED)('C11.2 the review view, 401 with %s: signed out, and no review screen', async (_name, reply) => {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onGetReview = () => reply;
    await generate('LABEL-A');
    await waitFor(() => expect(alerts().join(' ')).toContain(SIGNED_OUT));
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  });

  it.each(UNCODED)('C11.2 a decision, 401 with %s: signed out', async (_name, reply) => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => reply;
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(alerts().join(' ')).toContain(SIGNED_OUT));
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(api.gets('/review')).toHaveLength(1);
  });

  it.each(UNCODED)('C11.3 POST /generate, 401 with %s: signed out', async (_name, reply) => {
    const api = startApp();
    api.onGenerate = () => reply;
    await generate('LABEL-A');
    await waitFor(() => expect(alerts()).toContain(SIGNED_OUT));
  });

  it.each([
    [404, 'This generation was not found.'],
    [410, 'These drafts have expired and can no longer be opened. Start a new generation.'],
  ])('C11.4 the review view, %i with no code', async (status, text) => {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onGetReview = () => ({ status, raw: '<html>error page</html>' });
    await generate('LABEL-A');
    await waitFor(() => expect(alerts().join(' ')).toContain(text));
  });

  const M_RESET = 'The medicines or advice changed after you confirmed this document. Read it again and confirm it again.';
  const REJECT_RESET = 'The medicines or advice changed after you rejected this document. Decide it again.';
  it('C11.5 and C11.6: a reset after a confirmation or an edit keeps decision m\'s sentence; after a rejection it says "rejected"', async () => {
    const view = viewOf('before_step_edit');
    view.units.part_c.state = { action: 'rejected', seq: 1 };               // A confirmed, B edited, C rejected
    view.finalised = false;
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'after_step_edit') });
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(panel('part_a').textContent).toContain(M_RESET));
    expect(panel('part_a').textContent).not.toContain(REJECT_RESET);
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain(M_RESET);
    await openTab(TITLES.part_c);
    expect(panel('part_c').textContent).toContain(REJECT_RESET);
    expect(panel('part_c').textContent).not.toContain('after you confirmed');
  });
});

// =============================================================================================
// CLASS D: no request is sent again by the browser
// =============================================================================================

describe('D6 (finding 6): a redirect is never followed', () => {
  it('D6.1 all four calls ask the browser to fail on a redirect', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view) });
    fireEvent.click(button(own('part_a'), M.buttons.reject));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const kinds = new Set(api.calls.map((c) => `${c.method} ${c.path.replace(/[0-9A-Z]{26}/, '{id}')}`));
    expect(kinds).toEqual(new Set(['POST /generate', 'GET /generations/{id}', 'GET /generations/{id}/review', 'POST /generations/{id}/review']));
    expect(api.calls.map((c) => c.redirect)).toEqual(api.calls.map(() => 'error'));
  });

  it.each([307, 308, 301, 302, 303] as const)('D6.2 a %i on a decision, pointing at another generation, reaches nobody', async (code) => {
    const view = viewOf('steps_decided');
    const other = viewOf('finalised_all');
    const api = await openReview(view);
    api.views[other.job_id] = other;
    let redirected = 0;
    api.onPostReview = (jobId) => {
      if (jobId === view.job_id) { redirected += 1; return { redirect: code, location: `/generations/${other.job_id}/review` }; }
      return { status: 201, body: other };
    };
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(within(panel('part_a')).getByRole('alert').textContent).toBe(LOST_UNKNOWN));
    expect(redirected).toBe(1);
    expect(api.calls.filter((c) => c.path.includes(other.job_id))).toHaveLength(0);
    expect(screen.queryByRole('button', { name: M.buttons.copy })).toBeNull();
  });

  it('D6.3 a 308 on POST /generate is treated as no answer, and the key is kept', async () => {
    const api = startApp();
    api.jobs.push(ULID_A);
    api.onStatus = () => ({ status: 200, body: { ok: true, job_id: ULID_A, status: 'pending' } });
    const accept = api.onGenerate;
    let n = 0;
    api.onGenerate = (call) => { n += 1; return n === 1 ? { redirect: 308, location: '/generate' } : accept(call); };
    await generate('LABEL-A');
    await waitFor(() => expect(alerts()).toContain(NO_ANSWER));
    expect(api.posts('/generate')).toHaveLength(1);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.generate }));
    await waitFor(() => expect(api.posts('/generate')).toHaveLength(2));
    const [a, b] = api.posts('/generate').map((c) => c.headers['idempotency-key']);
    expect(b).toBe(a);
  });
});

// =============================================================================================
// CLASS E: the lost-edits warning lists what would be lost
// =============================================================================================

describe('E14 (finding 14): the lost-edits dialog lists removed and moved lines, as well as added ones', () => {
  async function dialogFor(edit: (generated: string) => string) {
    const view = viewOf('before_step_edit');
    view.units.part_b.final_text = edit(view.units.part_b.text);
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    const dialog = screen.getByRole('alertdialog');
    const lines = (tag: string) => Array.from(dialog.querySelectorAll(tag), (el) => el.textContent ?? '');
    const rows = Array.from(dialog.querySelectorAll('.lost-lines li'), (el) => el.textContent ?? '');
    return { api, removed: lines('del'), added: lines('ins'), rows };
  }
  const LINE = 'GP to recheck U&E in 1 week.';

  it('E14.1 a deletion-only correction is listed, as removed', async () => {
    const { removed, added } = await dialogFor((t) => {
      expect(t.split('\n').filter((l) => l === LINE)).toHaveLength(1);
      return t.split('\n').filter((l) => l !== LINE).join('\n');
    });
    expect(removed).toEqual([LINE]);
    expect(added).toEqual([]);
  });

  it('E14.2 an added line is listed as added', async () => {
    const { removed, added } = await dialogFor((t) => t.replace(LINE, `${LINE}\nALSO check the potassium.`));
    expect(added).toEqual(['ALSO check the potassium.']);
    expect(removed).toEqual([]);
  });

  it('E14.3 a changed line is listed as the old line removed and the new line added', async () => {
    const { removed, added, rows } = await dialogFor((t) => t.replace(LINE, 'GP to recheck U&E in 2 weeks.'));
    expect(removed).toEqual([LINE]);
    expect(added).toEqual(['GP to recheck U&E in 2 weeks.']);
    // In words as well as marks (ruling 4): the line is still struck through or underlined.
    expect(rows).toEqual([`Removed: ${LINE}`, 'Added: GP to recheck U&E in 2 weeks.']);
  });

  it('E14.4 a moved line is listed at both places', async () => {
    const { removed, added } = await dialogFor((t) => {
      const lines = t.split('\n').filter((l) => l !== LINE);
      lines.splice(3, 0, LINE);
      return lines.join('\n');
    });
    expect(removed).toEqual([LINE]);
    expect(added).toEqual([LINE]);
  });

  it('E14.5 a line that already exists, added a second time, is listed', async () => {
    const { removed, added } = await dialogFor((t) => t.replace(LINE, `${LINE}\n${LINE}`));
    expect(added).toEqual([LINE]);
    expect(removed).toEqual([]);
  });

  it('E14.6 blank lines are not listed, and nothing else is', async () => {
    const { removed, added } = await dialogFor((t) => t.replace(LINE, `${LINE}\n\n`));
    expect(removed).toEqual([]);
    expect(added).toEqual([]);
  });
});
