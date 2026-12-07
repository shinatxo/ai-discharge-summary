import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { FakeApi, TITLES, deferred, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { Reply } from '../test/harness';
import raw from './messages.json';
import { M } from './text';
import { UNIT_5A } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * Codex re-check 5 on PR #22 (at 8173e52): the CSO's decision C of 7 Dec 2026. Whether set-aside
 * text was saved is a fact about the server that the screen cannot always know, so the caption
 * stops claiming it: every aside is captioned "This is what you typed. Check the screen above to
 * see whether it was saved.", and "Your unsent text is below. It was not saved." is withdrawn.
 * The test ids (N1.1 ...) are the rows of the table in the PR body. Each finding was first
 * reproduced here as a failing test.
 */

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

const TYPED = 'This is what you typed. Check the screen above to see whether it was saved.';
const WITHDRAWN = 'Your unsent text is below. It was not saved.';
const STALE = { status: 409, body: fixtures.refusals.stale } as Reply;
const CORRECTION = (view: ReviewView) => `${view.units.part_b.text}\nA-CORRECTION-TYPED-AND-SENT`;
const nowhere = () => expect(document.body.textContent).not.toContain(WITHDRAWN);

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
/** Open PART B's editor, put `text` in it, and close it: nothing is sent. */
async function typeAndClose(text: string): Promise<void> {
  await openTab(TITLES.part_b);
  fireEvent.click(button(own('part_b'), 'Edit document'));
  fireEvent.change(editor('part_b'), { target: { value: text } });
  fireEvent.click(button(own('part_b'), 'Close editor'));
}

describe('N1 (finding 1): another request\'s answer cannot make a saved correction "not saved"', () => {
  it.each([
    ['N1.1', 'PART A\'s decision (B undecided)', (v: ReviewView) => { v.units.part_a.state = { action: 'accepted_unchanged', seq: 1 }; }],
    ['N1.2', 'a replayed read (nothing decided)', () => undefined],
  ] as [string, string, (v: ReviewView) => void][])('%s a PART B edit is lost; a rejection of B is answered by a 201 whose view is %s; the same correction put in again: captioned as typed', async (_id, _name, change) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');                              // it may have been recorded after the read
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    // The rejection's answer is a 201 at a newer revision that does not show B decided: the
    // screen takes it, as it takes every 201 of this generation at a newer revision.
    api.onPostReview = () => ({ status: 201, body: bumped(view, change) });
    fireEvent.click(button(own('part_b'), M.buttons.reject));
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    nowhere();
  });
});

describe('N2 (finding 2): no "not saved" caption beside text that is being sent', () => {
  it('N2.1 Codex\'s case: a correction set aside from a closed editor, then the same text sent; while the answer is delayed: captioned as typed', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await typeAndClose(typed);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    const slow = deferred();
    await sendB(api, typed, slow.promise);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    nowhere();
    slow.resolve('network');
    await settle();
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });
});

describe('N3 (decision C): every aside is captioned as typed, however it is made', () => {
  it('N3.1 a document\'s editor closed with text of the clinician\'s own', async () => {
    await openReview(viewOf('one_document_decided'));
    await typeAndClose('OTHER TEXT, NEVER SENT');
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'OTHER TEXT, NEVER SENT' });
    nowhere();
  });

  it('N3.1 the advice editor closed with advice of the clinician\'s own', async () => {
    await openReview(viewOf('steps_decided'));
    fireEvent.click(button(advice(), 'Edit advice'));
    fireEvent.change(adviceBox(), { target: { value: 'Other advice.' } });
    fireEvent.click(button(advice(), 'Close editor'));
    expect(aside(advice())).toEqual({ caption: TYPED, text: 'Other advice.' });
    nowhere();
  });

  it.each([
    ['refused (stale)', STALE, M.review.by_status['409'].stale.text],
    ['lost', 'network' as Reply, M.review.lost.unknown],
    ['failed (a 500)', { status: 500, body: { ok: false, error: 'review_write_failed' } } as Reply, M.review.failed.unknown],
  ])('N3.1 a PART B edit %s: the unit\'s own sentence, and the text captioned as typed', async (_name, reply, sentence) => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, reply);
    expect(within(panel('part_b')).getByRole('alert').textContent).toBe(sentence);   // the unit sentences are unchanged
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    nowhere();
  });

  it('N3.1 a PART B edit whose answer is never heard (the screen left during the POST): on return, captioned as typed', async () => {
    const one = viewOf('one_document_decided');
    const api = startApp();
    api.queue(one);
    api.queue(viewOf('fresh'));
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    const typed = CORRECTION(one);
    await sendB(api, typed, deferred().promise);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
  });

  it('N3.1 text typed in an editor whose base a view then moves', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    await openTab(TITLES.part_b);
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.change(editor('part_b'), { target: { value: 'TYPED-AGAINST-THE-OLD-BASE' } });
    const moved = bumped(view, (v) => {
      v.units.part_c.state = { action: 'rejected', seq: 1 };
      v.units[UNIT_5A].sha256 = 'a'.repeat(64);
    });
    await openTab(TITLES.part_c);
    api.onPostReview = () => ({ status: 201, body: moved });
    fireEvent.click(button(own('part_c'), M.buttons.reject));
    await waitFor(() => expect(panel('part_c').textContent).toContain(M.screen.rejected));
    await openTab(TITLES.part_b);
    expect(within(panel('part_b')).queryByRole('textbox', { name: TITLES.part_b })).toBeNull();
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'TYPED-AGAINST-THE-OLD-BASE' });
    nowhere();
  });

  it('N3.2 the withdrawn sentence is not in the messages file, and no source file names it', () => {
    expect(Object.keys(raw.screen)).not.toContain('unsent');
    expect(raw.screen.unsent_unknown).toBe(TYPED);
    expect(JSON.stringify(raw)).not.toContain('Your unsent text is below');
    const sources = import.meta.glob('../**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
    const naming = Object.entries(sources)
      .filter(([path]) => !path.includes('.test.') && !path.startsWith('../test/'))
      .filter(([, text]) => /screen\.unsent(?!_)/.test(text))
      .map(([path]) => path);
    expect(Object.keys(sources).length).toBeGreaterThan(15);
    expect(naming).toEqual([]);
  });
});

describe('N4 (decision C): what an aside is, and how long it stays, is as before', () => {
  it('N4.1 a decision nothing was typed for leaves the earlier text; the unit\'s next 201 takes it away', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    const typed = CORRECTION(view);
    await sendB(api, typed, 'network');
    api.onPostReview = () => 'network';
    fireEvent.click(button(own('part_b'), M.buttons.reject));                 // nothing typed, and lost too
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await settle();
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: typed });
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { v.units.part_b.state = { action: 'rejected', seq: 1 }; }) });
    fireEvent.click(button(own('part_b'), M.buttons.reject));
    await waitFor(() => expect(panel('part_b').textContent).toContain(M.screen.rejected));
    expect(aside(panel('part_b'))).toEqual({ caption: null, text: null });
  });

  it('N4.2 an editor as it opened sets nothing aside and replaces nothing; one with a change of its own replaces it', async () => {
    const view = viewOf('one_document_decided');
    await openReview(view);
    await typeAndClose('FIRST TEXT');
    fireEvent.click(button(own('part_b'), 'Edit document'));
    fireEvent.click(button(own('part_b'), 'Close editor'));
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'FIRST TEXT' });
    await typeAndClose('SECOND TEXT');
    expect(aside(panel('part_b'))).toEqual({ caption: TYPED, text: 'SECOND TEXT' });
  });
});
