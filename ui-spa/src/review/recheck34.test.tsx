import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { TITLES, deferred, fixtures, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi } from '../test/harness';
import { M, fmt } from './text';
import { UNIT_5A, UNIT_5B } from './types';
import type { DocKey, ReviewView, StepKey } from './types';

/**
 * Codex re-check 1 on PR #34 (at 114767c), the screen's findings, each reproduced before its fix (decisions 47
 * and 48). Every test starts from an invented generation in the fixtures; every typed value is invented.
 *
 * Finding 1's class, as decision 47 states it: (a) every decision request has its own record, which only its
 * own answer removes; (b) while any record has no answer, nothing that could finish the review is sent;
 * (c) a refused or unclear decision marks its unit until a later decision on it is answered 201, wherever that
 * is heard, or the correction is dismissed; (d) every held control is worked out again at once.
 */

const H1 = 'An earlier decision on this review has not been answered yet. Nothing that would finish the review can be sent until it is.';
const H2 = 'An earlier decision may still take effect. You can keep working, but nothing that would finish the review can be sent until Try again shows a newer version of the review. If it stays unchanged, start a new generation.';
const H4 = 'Check this document to see whether your last decision was saved. Decide it again, or dismiss the correction, before finishing.';
const H5 = (units: string) => `Check ${units}: your last decision there may not have been saved. Decide again, or dismiss the correction, before finishing.`;
const STALE = { status: 409, body: { ok: false, error: 'stale' } };

const region = (name: string) => screen.getByRole('region', { name });
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const button = (area: HTMLElement, name: string) => within(area).getByRole('button', { name }) as HTMLButtonElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(button(area, name));
const change = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const alertsWith = (text: string) => screen.queryAllByRole('alert').filter((a) => a.textContent?.includes(text));
const leave = () => fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
const comeBack = async () => {
  fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
  await screen.findByRole('tablist');
};
/** The Dismiss control beside a unit's refusal or its decide-again sentence, where there is one. */
const dismissIfOffered = (area: HTMLElement) => {
  const offered = within(area).queryAllByRole('button', { name: M.buttons.discard_aside });
  if (offered.length) fireEvent.click(offered[0]);
};

function rejectedB(view: ReviewView): ReviewView {
  const next = structuredClone(view);
  next.review_rev = view.review_rev + 1;
  next.units.part_b.state = { action: 'rejected', seq: 2 };
  next.units.part_b.final_text = null;
  return next;
}

/** Try to finish the review from C, both ways; how many decisions were sent. */
async function finishFromC(api: FakeApi): Promise<number> {
  await openTab(TITLES.part_c);
  const before = api.posts().length;
  const area = controls('part_c');
  const tick = within(area).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
  if (!tick.disabled) fireEvent.click(tick);
  for (const name of [M.buttons.confirm_document, M.buttons.reject]) {
    const b = button(area, name);
    if (!b.disabled) fireEvent.click(b);
  }
  await settle();
  return api.posts().length - before;
}

describe('re-check 1: a second request on a unit does not replace an unanswered one (finding 1, (a))', () => {
  it.each([['no answer yet', null], ['an answer that said nothing', 'network' as const]])(
    'B rejected (%s), then an invalid B edit refused 422 and its editor closed: C is still held', async (_name, first) => {
      const view = viewOf('two_documents_decided');
      const api = await openReview(view);
      const held = deferred();
      api.onPostReview = () => held.promise;
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.reject);
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      leave();
      if (first) await act(async () => held.resolve(first));
      await comeBack();
      await settle();
      api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_text });
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.edit_document);
      const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
      change(box, `${box.value}\nSYNTHETIC-CORRECTION`);
      fireEvent.click(within(controls('part_b')).getByRole('checkbox', { name: M.screen.attest_document }));
      click(controls('part_b'), M.buttons.confirm_document);
      await waitFor(() => expect(api.posts()).toHaveLength(2));
      await settle();
      click(controls('part_b'), M.buttons.close_editor);
      // The edit's own refusal is dismissed: what is left to hold C is the first request's record.
      dismissIfOffered(region(TITLES.part_b));
      api.onPostReview = () => STALE;
      expect(await finishFromC(api)).toBe(0);
      if (first === null) {
        expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H1);
        await act(async () => held.resolve(STALE));
        await settle();
        expect(await finishFromC(api)).toBe(0);
      } else {
        expect(alertsWith(H2)).toHaveLength(1);
      }
    });
});

describe('re-check 2: a refused medicine removal keeps its hold when a refresh drops the editor (finding 1, (c))', () => {
  it('5a refused 422 with its editor open, then 5b refused 409 stale: C is still held, by the list', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    api.onPostReview = (_id, body) => (body.unit === UNIT_5A
      ? { status: 422, body: fixtures.refusals.edit_invalid_field } : STALE);
    const meds = () => region(M.medicines.heading);
    click(meds(), M.buttons.edit_medicines);
    fireEvent.click(within(meds()).getAllByRole('button', { name: M.buttons.remove_entry })[0]);
    fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
    click(meds(), M.buttons.confirm_medicines);
    fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    expect(button(meds(), M.buttons.discard_changes)).toBeTruthy();          // the 422 left the editor open
    const advice = region(M.advice.heading);
    fireEvent.click(within(advice).getByRole('checkbox', { name: M.screen.attest_advice }));
    click(advice, M.buttons.confirm_advice);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(within(meds()).queryByRole('button', { name: M.buttons.discard_changes })).toBeNull();   // dropped
    dismissIfOffered(region(M.advice.heading));                              // the advice's own refusal
    expect(await finishFromC(api)).toBe(0);
    expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H5('the medicines list'));
  });
});

describe('decision 48, R-C (3): Dismiss beside a refused medicines change leaves the open editor as it is', () => {
  it('a 422 with the editor open: Dismiss clears the list\u2019s mark only; its rows stay, and their pending change holds C', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_field });
    const meds = () => region(M.medicines.heading);
    click(meds(), M.buttons.edit_medicines);
    fireEvent.click(within(meds()).getAllByRole('button', { name: M.buttons.remove_entry })[0]);
    const dose = () => within(meds()).getAllByRole('textbox', { name: M.medicines.fields.dose })[0] as HTMLInputElement;
    change(dose(), 'SYNTHETIC-DOSE 1mg');
    fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
    click(meds(), M.buttons.confirm_medicines);
    fireEvent.click(await screen.findByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await settle();
    // The refusal's own sentence is the one alert on the list, with Dismiss beside it (decision 45).
    expect(within(meds()).getAllByRole('alert')).toHaveLength(1);
    await openTab(TITLES.part_c);
    expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H5('the medicines list'));
    await openTab(TITLES.part_a);
    click(meds(), M.buttons.discard_aside);
    // The editor is still open, with the entry still removed and the dose still as typed.
    expect(button(meds(), M.buttons.discard_changes)).toBeTruthy();
    expect(meds().querySelectorAll('.entry-removed')).toHaveLength(1);
    expect(dose().value).toBe('SYNTHETIC-DOSE 1mg');
    expect(within(meds()).queryByRole('button', { name: M.buttons.discard_aside })).toBeNull();
    // C is held now by the pending change, and says so; H5 has gone.
    api.onPostReview = () => STALE;
    expect(await finishFromC(api)).toBe(0);
    const said = within(controls('part_c')).getByRole('alert').textContent;
    expect(said).toContain(M.screen.pending_medicines);
    expect(said).not.toContain(H5('the medicines list'));
    // Discarding the changes frees C.
    await openTab(TITLES.part_a);
    click(meds(), M.buttons.discard_changes);
    expect(await finishFromC(api)).toBe(1);
  });
});

describe('re-check 7: a decision made again and answered 201 after leaving clears its mark (finding 1, (c))', () => {
  it('B rejected and refused, rejected again, left before the 201: on return nothing asks for B again', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => STALE;
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
    await settle();
    const held = deferred();
    api.onPostReview = () => held.promise;
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    const rejected = rejectedB(view);
    api.views[view.job_id] = rejected;
    leave();
    await act(async () => held.resolve({ status: 201, body: rejected }));
    await comeBack();
    await settle();
    expect(screen.queryByText(H5('the GP letter'))).toBeNull();
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).textContent).not.toContain(H4);
    expect(within(region(TITLES.part_b)).queryByRole('button', { name: M.buttons.discard_aside })).toBeNull();
    api.onPostReview = () => STALE;
    expect(await finishFromC(api)).toBe(1);
  });
});

describe('re-check 8: dismissing a step correction works out the final controls again at once (finding 1, (d))', () => {
  /** B edited and C confirmed, A not yet decided: A is the last document. */
  function aLast(): ReviewView {
    const view = viewOf('two_documents_decided');
    view.units.part_a.state = null;
    view.units.part_a.final_text = null;
    view.units.part_c.state = { action: 'accepted_unchanged', seq: 1 };
    view.units.part_c.final_text = 'Your discharge information\n';
    return view;
  }

  it.each([[UNIT_5A, M.medicines.heading, 'the medicines list'], [UNIT_5B, M.advice.heading, 'the safety-net advice']] as [StepKey, string, string][])(
    '%s rejected and refused, then dismissed: A\u2019s controls are free with no other step', async (_unit, heading, name) => {
      const api = await openReview(aLast());
      api.onPostReview = () => STALE;
      click(region(heading), M.buttons.reject);
      await waitFor(() => expect(api.gets('/review')).toHaveLength(2));
      await settle();
      expect(within(controls('part_a')).getByRole('alert').textContent).toContain(H5(name));
      click(region(heading), M.buttons.discard_aside);
      // At once: no settle, no other event.
      expect(within(controls('part_a')).queryByRole('alert')).toBeNull();
      const tick = within(controls('part_a')).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
      expect(tick.disabled).toBe(false);
      expect(button(controls('part_a'), M.buttons.reject).disabled).toBe(false);
    });
});

describe('re-check 9: an unclear answer to a request a newer view has passed is settled at once (finding 1, (a))', () => {
  it('B rejected at revision 4, revision 5 on screen when the request fails: no H2, and B is to be decided again', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const held = deferred();
    api.onPostReview = () => held.promise;
    await openTab(TITLES.part_b);
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    leave();
    api.views[view.job_id] = rejectedB(view);
    await comeBack();
    await settle();
    await act(async () => held.resolve('network'));
    await settle();
    expect(alertsWith(H2)).toHaveLength(0);
    api.onPostReview = () => STALE;
    expect(await finishFromC(api)).toBe(0);
    expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H5('the GP letter'));
    await openTab(TITLES.part_b);
    expect(region(TITLES.part_b).textContent).toContain(H4);
  });
});

describe('decision 49, (c): the marked last document\u2019s own decision is sent, and another unit\u2019s mark holds it', () => {
  /** Confirm C, the last document, where its controls let it be confirmed; how many decisions were sent. Each is
   *  refused (409, stale), and the screen's read after the refusal is waited for. */
  async function confirmC(api: FakeApi): Promise<number> {
    await openTab(TITLES.part_c);
    const before = api.posts().length;
    const reads = api.gets('/review').length;
    const area = controls('part_c');
    const tick = within(area).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
    if (!tick.disabled && !tick.checked) fireEvent.click(tick);
    const confirm = button(area, M.buttons.confirm_document);
    if (!confirm.disabled) fireEvent.click(confirm);
    await settle();
    const sent = api.posts().length - before;
    if (sent) await waitFor(() => expect(api.gets('/review').length).toBeGreaterThan(reads));
    await settle();
    return sent;
  }
  const markedC = () => region(TITLES.part_c).querySelector(':scope > .redecide');
  const comeBackAfterLeaving = async () => {
    leave();
    await comeBack();
    await settle();
  };

  it('C confirmed and refused: C is sent again; with B refused too, C is held (H5); both after leaving and returning', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => STALE;
    expect(await confirmC(api)).toBe(1);
    expect(markedC()).not.toBeNull();
    // Only C is marked: its own decision is sent (deciding it is how its mark clears), here and after returning.
    expect(await confirmC(api)).toBe(1);
    await comeBackAfterLeaving();
    await openTab(TITLES.part_c);
    expect(markedC()).not.toBeNull();
    expect(await confirmC(api)).toBe(1);
    // B rejected and refused as well: B's mark holds C, both ways, and C says why; here and after returning.
    await openTab(TITLES.part_b);
    const reads = api.gets('/review').length;
    click(controls('part_b'), M.buttons.reject);
    await waitFor(() => expect(api.gets('/review').length).toBeGreaterThan(reads));
    await settle();
    expect(await finishFromC(api)).toBe(0);
    expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H5('the GP letter'));
    await comeBackAfterLeaving();
    expect(await finishFromC(api)).toBe(0);
    expect(within(controls('part_c')).getByRole('alert').textContent).toContain(H5('the GP letter'));
    expect(markedC()).not.toBeNull();
    // B's correction dismissed: C's own decision is sent again.
    await openTab(TITLES.part_b);
    dismissIfOffered(region(TITLES.part_b));
    expect(await confirmC(api)).toBe(1);
  });
});

describe('re-check 4: closing an editor never replaces set-aside text with text that is no change (finding 7\u2019s class)', () => {
  it.each([['a space', ' '], ['a line break', '\n'], ['spaces and line breaks', '  \n\n']])(
    'the displaced two-day GP correction survives the old letter with %s added and its editor closed', async (_name, tail) => {
      const view = viewOf('two_documents_decided');
      const api = await openReview(view);
      await openTab(TITLES.part_b);
      click(controls('part_b'), M.buttons.edit_document);
      const box = () => screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
      expect(box().value).toContain('1 week');
      change(box(), box().value.replace('1 week', '2 days'));
      // A step change displaces it: 5b is rejected, then confirmed again unchanged.
      const rejected = structuredClone(view);
      rejected.review_rev = 5;
      rejected.documents_open = false;
      rejected.units[UNIT_5B].state = { action: 'rejected', seq: 2 };
      const reopened = structuredClone(view);
      reopened.review_rev = 6;
      reopened.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: 3 };
      api.onPostReview = (id, body) => {
        api.views[id] = body.action === 'reject' ? rejected : reopened;
        return { status: 201, body: api.views[id] };
      };
      await openTab(TITLES.part_a);
      click(region(M.advice.heading), M.buttons.reject);
      await screen.findByText(M.screen.step_rejected_advice);
      fireEvent.click(within(region(M.advice.heading)).getByRole('checkbox', { name: M.screen.attest_advice }));
      click(region(M.advice.heading), M.buttons.confirm_advice);
      await screen.findByRole('button', { name: M.buttons.confirm_document });
      await openTab(TITLES.part_b);
      const aside = () => region(TITLES.part_b).querySelector('.unsent pre')?.textContent ?? '';
      expect(aside()).toContain('2 days');
      click(controls('part_b'), M.buttons.edit_document);
      expect(box().value).toContain('1 week');
      change(box(), box().value + tail);
      click(controls('part_b'), M.buttons.close_editor);
      expect(aside()).toContain('2 days');
      expect(aside()).not.toContain('1 week');
    });
});

describe('re-check 5: while the medicines editor is open, the duplicate check describes its rows (finding 10\u2019s class)', () => {
  const DUPLICATE = M.medicines.checks.duplicate_drug;
  const count = (text: string, part: string) => text.split(part).length - 1;

  it('one of two duplicates removed and the other renamed: no entry says it is in the list twice', async () => {
    await openReview(viewOf('two_alike'));
    const meds = () => region(M.medicines.heading);
    expect(count(meds().textContent ?? '', DUPLICATE)).toBe(2);                      // the server's, as saved
    click(meds(), M.buttons.edit_medicines);
    fireEvent.click(within(meds()).getAllByRole('button', { name: M.buttons.remove_entry })[2]);
    const drugs = () => within(meds()).getAllByRole('textbox', { name: M.medicines.fields.drug });
    change(drugs()[1], 'lisinoprilzz');
    expect(count(meds().textContent ?? '', DUPLICATE)).toBe(0);
    // An added row with another entry's name, as 5a compares names (strip, lower case): both say it.
    click(meds(), M.buttons.add_entry);
    change(drugs()[2], '  AMOXICILLIN ');
    expect(count(meds().textContent ?? '', DUPLICATE)).toBe(2);
    // Closing the editor discards the changes: the server's check stands again.
    click(meds(), M.buttons.discard_changes);
    expect(count(meds().textContent ?? '', DUPLICATE)).toBe(2);
  });
});

describe('re-check 6: a copy refused after the review was left and reopened reaches the screen now shown (finding 8\u2019s class)', () => {
  const writeText = vi.fn(async (_text: string) => undefined);
  beforeEach(() => {
    writeText.mockReset().mockImplementation(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText, write: vi.fn(async () => undefined) } });
  });

  it('copy, leave, reopen, then the write is denied: the warning is on the reopened screen', async () => {
    await openReview(viewOf('finalised_all'));
    let refuse!: (error: Error) => void;
    writeText.mockImplementationOnce(() => new Promise<undefined>((_resolve, reject) => { refuse = reject; }));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.copy }));
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(1));
    leave();
    await comeBack();
    expect(screen.queryByText(M.screen.copy_failed)).toBeNull();
    await act(async () => refuse(new Error('clipboard failure')));
    expect(screen.getByText(M.screen.copy_failed)).toBeTruthy();
    expect(document.body.textContent).not.toContain('clipboard failure');
  });
});

// Used by the module's own checks: the sentence a list of units makes (H5), as the screen builds it.
void fmt;
