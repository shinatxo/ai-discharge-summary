import { act, fireEvent, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { NOTES_SHA, TITLES, deferred, generate, startApp, viewOf } from '../test/harness';
import type { FakeApi } from '../test/harness';
import { M, fmt } from './text';
import { UNIT_5B } from './types';
import type { DocKey, ReviewView } from './types';

/**
 * The W10 integration candidate: the blocker line (c0e023a..e59fd94) and the P2 line
 * (a71f528..3c84a86) together. Each test exercises one place where a P2 deadline or expiry
 * meets a blocker-line hold. The clock is fake so that P2's 35-second HTTP budget and a
 * review's expiry can elapse inside a test.
 */

const start = Date.parse('2026-12-04T10:15:00Z');
const label = 'EXAMPLE-LABEL-31';
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const button = (name: string | RegExp) => screen.getByRole('button', { name }) as HTMLButtonElement;
const region = (name: string) => screen.getByRole('region', { name });
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const inControls = (doc: DocKey, name: string) => within(controls(doc)).getByRole('button', { name }) as HTMLButtonElement;
const tick = (doc: DocKey) => within(controls(doc)).getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement;
const tab = (title: string) => act(async () => { fireEvent.click(screen.getByRole('tab', { name: title })); });
const press = (fn: () => void) => act(async () => { fn(); });

beforeEach(() => {
  vi.useFakeTimers({ now: start, toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  const digest = Uint8Array.from(NOTES_SHA.match(/../g)!, (hex) => parseInt(hex, 16)).buffer;
  vi.spyOn(crypto.subtle, 'digest').mockResolvedValue(digest);
});
afterEach(() => { vi.useRealTimers(); });

async function open(view: ReviewView, seconds = 600): Promise<FakeApi> {
  const api = startApp();
  view.expires_at = start / 1000 + seconds;
  api.queue(view);
  await act(async () => generate(label));
  return api;
}

async function leaveAndReturn() {
  await press(() => fireEvent.click(button(M.buttons.another)));
  await press(() => fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: new RegExp(label) })));
  await advance(0);
}

function editLetter(): string {
  fireEvent.click(inControls('part_b', M.buttons.edit_document));
  const box = screen.getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
  const correction = box.value.replace('1 week', '2 days');
  expect(correction).not.toBe(box.value);
  fireEvent.change(box, { target: { value: correction } });
  return correction;
}

function expectHeld(doc: DocKey) {
  expect(tick(doc).disabled).toBe(true);
  expect(inControls(doc, M.buttons.confirm_document).disabled).toBe(true);
  expect(inControls(doc, M.buttons.reject).disabled).toBe(true);
}

describe('P2 deadlines and expiry meet the blocker line holds', () => {
  it('a final decision that times out leaves the review read-only, tabs included, until one GET shows a newer revision', async () => {
    const view = viewOf('two_documents_decided');
    const api = await open(view);
    await tab(TITLES.part_c);
    const late = deferred();
    api.onPostReview = () => late.promise;
    const fetch = vi.spyOn(globalThis, 'fetch');
    await press(() => {
      fireEvent.click(tick('part_c'));
      fireEvent.click(inControls('part_c', M.buttons.confirm_document));
    });
    expect(api.posts()).toHaveLength(1);
    await advance(34_999);
    expect(screen.queryByText(M.screen.finish_unknown)).toBeNull();
    expect(api.gets()).toHaveLength(1);

    // P2's budget ends the wait. The outcome is unknown, so the blocker line's hold applies.
    await advance(1);
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST');
    expect(post?.[1]?.signal?.aborted).toBe(true);
    expect(api.gets()).toHaveLength(2);
    expect(screen.getByText(M.screen.finish_unknown)).toBeTruthy();
    // Decision 36 (CSO, 18 Dec 2026): the tabs stay disabled while the outcome is unknown.
    for (const t of screen.getAllByRole('tab')) expect((t as HTMLButtonElement).disabled).toBe(true);
    expectHeld('part_c');

    // A late answer to the aborted request is not heard.
    const final = { ...viewOf('finalised_all'), job_id: view.job_id };
    await act(async () => late.resolve({ status: 201, body: final }));
    expect(screen.getByText(M.screen.finish_unknown)).toBeTruthy();
    expect(screen.queryByText(M.screen.complete)).toBeNull();

    api.views[view.job_id] = final;
    await press(() => fireEvent.click(button(M.buttons.try_again)));
    expect(api.gets()).toHaveLength(3);
    expect(api.posts()).toHaveLength(1);
    expect(screen.getByText(M.screen.complete)).toBeTruthy();
  });

  it('expiry while a returning screen waits for a final decision ends the job without another review read', async () => {
    const view = viewOf('two_documents_decided');
    const api = await open(view, 30);
    await tab(TITLES.part_c);
    api.onPostReview = () => deferred().promise;
    await press(() => {
      fireEvent.click(tick('part_c'));
      fireEvent.click(inControls('part_c', M.buttons.reject));
    });
    expect(api.posts()).toHaveLength(1);
    await leaveAndReturn();
    expect(screen.getByText(M.screen.finishing)).toBeTruthy();
    expect(api.gets()).toHaveLength(1);

    await advance(30_000);
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_expired);
    expect(document.body.textContent).not.toContain(label);
    expect(screen.queryByRole('tablist')).toBeNull();
    // The request's own budget then ends. Nothing reads or sends for the expired job.
    await advance(35_000);
    expect(api.gets()).toHaveLength(1);
    expect(api.posts()).toHaveLength(1);
    expect(screen.queryByRole('tablist')).toBeNull();
  });

  it('a final decision answered 410 ends the job; a returning screen neither waits nor reads', async () => {
    const view = viewOf('two_documents_decided');
    const api = await open(view);
    await tab(TITLES.part_c);
    const late = deferred();
    api.onPostReview = () => late.promise;
    await press(() => {
      fireEvent.click(tick('part_c'));
      fireEvent.click(inControls('part_c', M.buttons.confirm_document));
    });
    await leaveAndReturn();
    expect(screen.getByText(M.screen.finishing)).toBeTruthy();
    await act(async () => late.resolve({ status: 410 }));
    await advance(0);
    // The only sentence is the expiry one, which says nothing about the decision.
    expect(screen.getByRole('alert').textContent).toBe(M.review.by_status['410'].outputs_unavailable.text);
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_expired);
    expect(document.body.textContent).not.toContain(label);
    expect(screen.queryByText(M.screen.finishing)).toBeNull();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(api.gets()).toHaveLength(1);
    expect(api.posts()).toHaveLength(1);
  });

  it('an ordinary correction that times out holds both final actions on the last document', async () => {
    const view = viewOf('two_documents_decided');
    const api = await open(view);
    await tab(TITLES.part_b);
    editLetter();
    api.onPostReview = () => deferred().promise;
    await press(() => {
      fireEvent.click(tick('part_b'));
      fireEvent.click(inControls('part_b', M.buttons.confirm_document));
    });
    await advance(35_000);
    expect(api.gets()).toHaveLength(2);
    expect(region(TITLES.part_b).querySelector('.unsent')?.textContent).toContain('2 days');
    await tab(TITLES.part_c);
    // The correction's answer said nothing and the revision has not moved: its record holds both final actions
    // (decision 47 (b)); H2 says why above, and nothing on C's controls (decision 48, R-C (1) and (4)).
    expect(within(controls('part_c')).queryByRole('alert')).toBeNull();
    expect(screen.getByText(M.screen.unanswered_unknown)).toBeTruthy();
    expectHeld('part_c');
    expect(api.posts()).toHaveLength(1);
  });

  it('a replacement that times out keeps the stricter hold of an automatically displaced correction', async () => {
    const view = viewOf('two_documents_decided');
    const api = await open(view);
    await tab(TITLES.part_b);
    const correction = editLetter();
    // Rejecting 5b closes the documents. Reconfirming it unchanged reopens them with the
    // earlier GP approval in force, and the letter's correction set aside as displaced.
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
    await tab(TITLES.part_a);
    const advice = () => region(M.advice.heading);
    await press(() => fireEvent.click(within(advice()).getByRole('button', { name: M.buttons.reject })));
    await press(() => {
      fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
      fireEvent.click(within(advice()).getByRole('button', { name: M.buttons.confirm_advice }));
    });
    expect(api.posts()).toHaveLength(2);

    await tab(TITLES.part_b);
    expect(region(TITLES.part_b).querySelector('.unsent')?.textContent).toContain('2 days');
    fireEvent.click(inControls('part_b', M.buttons.edit_document));
    fireEvent.change(screen.getByRole('textbox', { name: TITLES.part_b }), { target: { value: correction } });
    api.onPostReview = () => deferred().promise;
    await press(() => {
      fireEvent.click(tick('part_b'));
      fireEvent.click(inControls('part_b', M.buttons.confirm_document));
    });
    await advance(35_000);
    expect(screen.getByText(M.review.lost.unknown)).toBeTruthy();
    // Still the displaced hold: Reject on the letter stays off and Dismiss is still offered.
    expectHeld('part_b');
    const dismiss = within(region(TITLES.part_b)).getByRole('button', { name: M.buttons.discard_aside }) as HTMLButtonElement;
    expect(dismiss.disabled).toBe(false);
    await tab(TITLES.part_c);
    expectHeld('part_c');
    expect(api.posts()).toHaveLength(3);
  });

  it('the partial-release warning and a pending-correction hold show together on the last document', async () => {
    const view = viewOf('two_documents_decided');
    view.units.part_a.state = { action: 'rejected', seq: 1 };
    view.units.part_a.final_text = null;
    await open(view);
    await tab(TITLES.part_b);
    editLetter();
    await tab(TITLES.part_c);
    const text = controls('part_c').textContent;
    expect(text).toContain(M.screen.gp_only);
    expect(text).toContain(fmt(M.screen.pending_documents, { documents: 'the GP letter' }));
    expectHeld('part_c');
  });
});
