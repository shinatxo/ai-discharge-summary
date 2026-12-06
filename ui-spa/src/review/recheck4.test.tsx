import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { FakeApi, TITLES, deferred, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { Reply, ViewName } from '../test/harness';
import { settleAsides } from './drafts';
import { M } from './text';
import { UNIT_5B, emptyDrafts } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex re-check 4 on PR #22 (at b003171): the CSO's ruling 1 of 6 Dec 2026, finding 1. A
 * text this screen sent, whose answer it did not hear, is never captioned "It was not
 * saved.": the write can land after the read. The test ids (Z1.1 ...) are the rows of the
 * table in the PR body. The finding was first reproduced here as failing tests.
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
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const editor = (doc: DocKey) => within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
const adviceBox = () => within(advice()).getByLabelText('Advice for this patient') as HTMLTextAreaElement;
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const aside = (within_: HTMLElement) => ({
  caption: within_.querySelector(':scope > .unsent p')?.textContent ?? null,
  text: within_.querySelector(':scope > .unsent pre')?.textContent ?? null,
});

const NOT_SAVED = 'Your unsent text is below. It was not saved.';
const TYPED = 'This is what you typed. Check the screen above to see whether it was saved.';
const STALE = { status: 409, body: fixtures.refusals.stale } as Reply;
const CORRECTION = (view: ReviewView) => `${view.units.part_b.text}\nA-CORRECTION-TYPED-AND-SENT`;

/** Open PART B's editor, put `text` in it, and press Confirm. */
async function sendB(api: FakeApi, text: string, reply: Reply | Promise<Reply>): Promise<void> {
  await openTab(TITLES.part_b);
  fireEvent.click(button(own('part_b'), 'Edit document'));
  fireEvent.change(editor('part_b'), { target: { value: text } });
  fireEvent.click(tick(own('part_b'), M.screen.attest_document));
  api.onPostReview = () => reply;
  const sent = api.posts().length;
  fireEvent.click(button(own('part_b'), M.buttons.confirm_document));
  await waitFor(() => expect(api.posts()).toHaveLength(sent + 1));
  await settle();
}
/** Open PART B's editor again, put `text` in it, and close it: nothing is sent. */
async function typeAndClose(text: string): Promise<void> {
  await openTab(TITLES.part_b);
  fireEvent.click(button(own('part_b'), 'Edit document'));
  fireEvent.change(editor('part_b'), { target: { value: text } });
  fireEvent.click(button(own('part_b'), 'Close editor'));
}

describe('Z1 (finding 1): text this screen sent, whose answer it did not hear, is never called "not saved"', () => {
  it('Z1.1 Codex\'s case: the answer is lost and the view does not show the edit; the same text put in again and the editor closed: captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');                              // the read that follows returns the view as it was
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    await typeAndClose(typed);                                       // meanwhile the edit may have been recorded
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    expect(document.body.textContent).not.toContain('It was not saved');
    expect(api.posts()).toHaveLength(1);
  });

  it('Z1.2 the same, with the text differing only as the server would clean it: captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');
    await typeAndClose(`${typed}   \n\n`);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: `${typed}   \n\n` });
  });

  it.each([
    ['a 500', { status: 500, body: { ok: false, error: 'review_write_failed' } }],
    ['an answer nobody can read', { status: 502, raw: '<html>Bad Gateway</html>' }],
  ] as [string, Reply][])('Z1.3 the answer is %s: captioned as typed', async (_name, reply) => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, reply);
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  async function awayAndBack(): Promise<void> {
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
  }
  async function twoGenerations(one: ReviewView): Promise<FakeApi> {
    const api = startApp();
    api.queue(one);
    api.queue(viewOf('fresh'));
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    return api;
  }

  it('Z1.4 the answer is never heard (the screen is left during the POST): on return, the same text put in again: captioned as typed', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = CORRECTION(one);
    await sendB(api, typed, deferred().promise);
    await awayAndBack();
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('Z1.5 the advice: an advice edit with no answer, then the same advice typed again and the editor closed: captioned as typed', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Rest, and drink plenty.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    api.onPostReview = () => 'network';
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(aside(advice())).toEqual({ caption: TYPED, text: 'Rest, and drink plenty.' }));
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: '  Rest, and drink plenty.  ' } });
    fireEvent.click(button(advice(), 'Close editor'));
    expect(aside(advice())).toEqual({ caption: TYPED, text: '  Rest, and drink plenty.  ' });
  });

  it('Z1.6 the same text sent again and refused (stale): the refusal\'s sentence, and the text captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');
    await sendB(api, typed, STALE);
    expect(within(panel('part_b')).getByRole('alert').textContent).toBe(M.review.by_status['409'].stale.text);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('Z1.7 the same text in an editor whose base a view then moves: captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: typed } });
    const moved = bumped(view, (v) => {
      v.units.part_c.state = { action: 'rejected', seq: 1 };
      v.units.part_b.sha256 = 'b'.repeat(64);
    });
    await openTab(TITLES.part_c);
    api.onPostReview = () => ({ status: 201, body: moved });
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(panel('part_c').textContent).toContain(M.screen.rejected));
    await openTab(TITLES.part_b);
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('Z1.8 the clinician leaves and returns between the lost answer and the second closing: captioned as typed', async () => {
    const one = viewOf('one_document_decided');
    const api = await twoGenerations(one);
    const typed = CORRECTION(one);
    await sendB(api, typed, 'network');
    await awayAndBack();
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('Z1.9 other text put in after a lost answer: "It was not saved."', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    await sendB(api, CORRECTION(view), 'network');
    await typeAndClose('OTHER TEXT, NEVER SENT');
    expect(aside(panel('part_b'))).toEqual({ caption: NOT_SAVED, text: 'OTHER TEXT, NEVER SENT' });
  });

  it('Z1.10 text the server refused with a code that wrote nothing (stale), put in again: "It was not saved."', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, STALE);
    expect(aside(panel('part_b'))).toEqual({ caption: NOT_SAVED, text: typed });
    await typeAndClose(`${typed}\n`);
    expect(aside(panel('part_b'))).toEqual({ caption: NOT_SAVED, text: `${typed}\n` });
  });

  it('Z1.11 after the unit\'s next 201, which does not show that text, its fate is known: put in again, "It was not saved."', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');
    // PART B is decided again from this screen, at the newest revision: the lost edit either
    // was recorded before this (and the 201's view would show it) or can never be.
    const rejected = bumped(view, (v) => { v.units.part_b.state = { action: 'rejected', seq: 1 }; });
    api.onPostReview = () => ({ status: 201, body: rejected });
    fireEvent.click(button(own('part_b'), M.buttons.reject));
    await waitFor(() => expect(panel('part_b').textContent).toContain(M.screen.rejected));
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: NOT_SAVED, text: typed });
  });

  it('Z1.12 a 201 on ANOTHER unit keeps this unit\'s unheard texts: still captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');
    await openTab(TITLES.part_c);
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { v.units.part_c.state = { action: 'rejected', seq: 1 }; }) });
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(panel('part_c').textContent).toContain(M.screen.rejected));
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('Z1.13 settleAsides: text already set aside as "not saved" that is one of the unit\'s unheard texts makes no claim at the next view', () => {
    const view = viewOf('one_document_decided');
    const drafts = emptyDrafts() as ReturnType<typeof emptyDrafts> & { unheard: Record<string, string[]> };
    drafts.unsent.part_b = { text: 'A correction.   \n\n', saved: 'no' };
    drafts.unsent[UNIT_5B] = { text: '  Rest.  ', saved: 'no' };
    drafts.unsent.part_a = { text: 'Other text.', saved: 'no' };
    drafts.unheard = { part_b: ['A correction.\n'], [UNIT_5B]: ['Rest.'], part_a: ['Not this text.\n'] };
    settleAsides(drafts, view);
    expect(drafts.unsent.part_b?.saved).toBe('unknown');
    expect(drafts.unsent[UNIT_5B]?.saved).toBe('unknown');
    expect(drafts.unsent.part_a?.saved).toBe('no');
  });
});
