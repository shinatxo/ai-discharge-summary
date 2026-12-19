import { act, fireEvent, render, screen } from '@testing-library/react';
import { fetchAuthSession } from 'aws-amplify/auth';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { App } from './App';
import { M } from './review/text';
import { FakeApi, NOTES_SHA, deferred, generate, startApp, viewOf } from './test/harness';
import { authSession, clinician, otherClinician, pendingSession } from './test/session';

const start = Date.parse('2026-12-04T10:15:00Z');
const label = 'EXAMPLE-LABEL-22';
const expired = M.review.by_status['410'].outputs_unavailable.text;
const button = (name: string | RegExp) => screen.getByRole('button', { name });
const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
const begin = () => act(async () => generate(label));
const confirm = () => act(async () => {
  fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_document }));
  fireEvent.click(button(M.buttons.confirm_document));
});

beforeEach(() => {
  vi.useFakeTimers({ now: start, toFake: ['Date', 'setTimeout', 'clearTimeout', 'setInterval', 'clearInterval'] });
  // Keep the cryptographic work out of the fake clock's event loop. Other tests
  // exercise the browser's own hash against this fixture's real digest.
  const digest = Uint8Array.from(NOTES_SHA.match(/../g)!, (hex) => parseInt(hex, 16)).buffer;
  vi.spyOn(crypto.subtle, 'digest').mockResolvedValue(digest);
});
afterEach(() => { vi.useRealTimers(); });

function expiring(seconds = 10) {
  const api = startApp();
  const view = viewOf('steps_decided');
  view.expires_at = start / 1000 + seconds;
  api.queue(view);
  return { api, view };
}

function assertExpired() {
  expect(screen.getByRole('alert').textContent).toBe(expired);
  expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_expired);
  expect(document.body.textContent).not.toContain(label);
  expect(screen.queryByRole('tablist')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
}

describe('review expiry is terminal for each generation', () => {
  it('never opens an already expired view, even if the server returned 200', async () => {
    expiring(0);
    await begin();
    assertExpired();
  });

  it('discards active and inactive editors at expiry and blocks reopening with a newer reply or an earlier clock', async () => {
    const { api, view } = expiring();
    await begin();
    fireEvent.click(button(M.buttons.edit_advice));
    fireEvent.change(screen.getByLabelText(M.advice.box_label), { target: { value: 'DRAFT-TO-FORGET' } });
    fireEvent.click(button(M.buttons.another));
    api.queue(viewOf('finalised_all'));
    await act(async () => generate('SECOND-LABEL'));
    await advance(10_000);
    expect(screen.getByRole('navigation').textContent).not.toContain(label);
    expect(button(M.buttons.download)).toBeTruthy();
    view.expires_at += 600;
    vi.setSystemTime(start - 1000);
    const before = api.calls.length;
    fireEvent.click(button(/Expired/));
    assertExpired();
    expect(document.body.textContent).not.toContain('DRAFT-TO-FORGET');
    expect(api.calls).toHaveLength(before);
  });

  it('uses the earliest expiry and removes a live review exactly then', async () => {
    const { api, view } = expiring();
    await begin();
    api.onPostReview = () => ({ status: 201, body: { ...viewOf('one_document_decided'), job_id: view.job_id } });
    await confirm();
    await advance(9_999);
    expect(screen.getByText(M.screen.held)).toBeTruthy();
    await advance(1);
    assertExpired();
  });

  it.each(['focus', 'pageshow', 'visibilitychange'])('checks the clock on %s when timers were suspended', async (event) => {
    expiring();
    await begin();
    vi.setSystemTime(start + 10_000);
    await act(async () => { fireEvent(event === 'visibilitychange' ? document : window, new Event(event)); });
    assertExpired();
  });

  it('blocks a pending decision if expiry elapsed during authorization', async () => {
    const { api } = expiring();
    await begin();
    const check = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(check.promise);
    await confirm();
    vi.setSystemTime(start + 10_000);
    await act(async () => check.resolve(authSession()));
    assertExpired();
    expect(api.posts()).toHaveLength(0);
  });

  it('cannot revive an expired review with a late decision', async () => {
    const { api, view } = expiring();
    const late = deferred();
    api.onPostReview = () => late.promise;
    await begin();
    await confirm();
    expect(api.posts()).toHaveLength(1);
    await advance(10_000);
    assertExpired();
    await act(async () => late.resolve({ status: 201, body: { ...viewOf('finalised_all'), job_id: view.job_id } }));
    assertExpired();
    expect(api.gets()).toHaveLength(1);
  });

  it.each(['status', 'open', 'decision'])('a 410 during %s expires the list entry', async (step) => {
    const { api } = expiring();
    const gone = () => ({ status: 410, raw: '' });
    if (step === 'status') api.onStatus = gone;
    if (step === 'open') api.onGetReview = gone;
    if (step === 'decision') api.onPostReview = gone;
    await begin();
    if (step === 'decision') await confirm();
    assertExpired();
  });

  it.each(['expired status', 'status 410', 'review 410', 'decision 410'])(
    'a late %s clears only the original generation after switching jobs', async (step) => {
      const { api, view } = expiring(600);
      const late = deferred();
      const status = api.onStatus;
      const review = api.onGetReview;
      if (step.includes('status')) api.onStatus = () => late.promise;
      if (step === 'review 410') api.onGetReview = () => late.promise;
      if (step === 'decision 410') api.onPostReview = () => late.promise;
      await begin();
      if (step === 'decision 410') {
        fireEvent.click(button(M.buttons.edit_advice));
        fireEvent.change(screen.getByLabelText(M.advice.box_label), { target: { value: 'FORGET-ME' } });
        fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_advice }));
        await act(async () => { fireEvent.click(button(M.buttons.confirm_advice)); });
        expect(api.posts()).toHaveLength(1);
      }
      api.onStatus = status;
      api.onGetReview = review;
      fireEvent.click(button(M.buttons.another));
      api.queue(viewOf('finalised_all'));
      await act(async () => generate('OTHER-JOB'));
      const before = api.calls.length;
      await act(async () => late.resolve(step === 'expired status'
        ? { status: 200, body: { job_id: view.job_id, status: 'expired' } }
        : { status: 410 }));
      expect(document.body.textContent).not.toContain(label);
      expect(button(/OTHER-JOB/).getAttribute('aria-current')).toBe('true');
      expect(button(M.buttons.download)).toBeTruthy();
      fireEvent.click(button(/Expired/));
      assertExpired();
      expect(document.body.textContent).not.toContain('FORGET-ME');
      expect(api.calls).toHaveLength(before);
    });

  it('a late expired status belonging to another job is ignored', async () => {
    const { api } = expiring(600);
    const late = deferred();
    api.onStatus = () => late.promise;
    await begin();
    fireEvent.click(button(M.buttons.another));
    await act(async () => late.resolve({ status: 200, body: { job_id: viewOf('finalised_all').job_id, status: 'expired' } }));
    expect(screen.getByRole('navigation').textContent).toContain(label);
    expect(screen.getByRole('navigation').textContent).not.toContain(M.screen.state_expired);
  });

  // Changed for Codex round 1 on PR #34, finding 9: StrictMode's superseded first read is no longer sent,
  // so no answer to it (a 410 included) can reach the screen: one read is sent, and the review opens.
  it('a superseded StrictMode read cannot expire the current read', async () => {
    const api = startApp({ strict: true });
    api.queue(viewOf('steps_decided'));
    await begin();
    expect(api.gets()).toHaveLength(1);
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_ready);
    expect(screen.getByRole('tablist')).toBeTruthy();
  });

  it('a delayed 410 cannot affect the same job id in a replacement account', async () => {
    const api = new FakeApi().install();
    const view = viewOf('steps_decided');
    api.queue(view);
    const late = deferred();
    const get = api.onGetReview;
    api.onGetReview = () => late.promise;
    const { rerender } = render(<App user={clinician} />);
    await begin();
    expect(api.gets()).toHaveLength(1);
    vi.mocked(fetchAuthSession).mockResolvedValue(authSession(otherClinician));
    rerender(<App user={otherClinician} />);
    api.onGetReview = get;
    api.queue(view);
    await act(async () => generate('OTHER-ACCOUNT'));
    await act(async () => late.resolve({ status: 410 }));
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_ready);
    expect(button(/OTHER-ACCOUNT/)).toBeTruthy();
    expect(screen.getByRole('tablist')).toBeTruthy();
  });

  it.each(['open', 'decision'])('a closed 409 during %s never leaves a ready entry', async (step) => {
    const { api } = expiring();
    const denied = () => ({ status: 409, body: { error: 'rerender_mismatch' } });
    if (step === 'open') api.onGetReview = denied;
    else api.onPostReview = denied;
    await begin();
    if (step === 'decision') await confirm();
    expect(screen.getByRole('alert').textContent).toBe(M.review.by_status['409'].rerender_mismatch.text);
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_not_shown);
    expect(screen.queryByRole('tablist')).toBeNull();
  });
});

describe('elapsed deadlines bound every asynchronous stage', () => {
  it('a hung hash unlocks the form without sending notes', async () => {
    const api = startApp();
    vi.mocked(crypto.subtle.digest).mockImplementationOnce(() => new Promise(() => {}));
    await begin();
    await advance(15_000);
    expect(screen.getByRole('alert').textContent).toBe(M.screen.no_hash);
    expect((button(M.buttons.generate) as HTMLButtonElement).disabled).toBe(false);
    expect(api.calls).toHaveLength(0);
  });

  it('a hung identity check closes the workspace and cannot send later', async () => {
    const api = startApp();
    const check = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(check.promise);
    await begin();
    await advance(15_000);
    expect(screen.getByRole('alert').textContent).toBe(M.screen.session_changed);
    await act(async () => check.resolve(authSession()));
    expect(api.calls).toHaveLength(0);
  });

  it('a hung dispatch aborts, unlocks the form and retains the key for an explicit retry', async () => {
    const api = startApp();
    const late = deferred();
    const fetch = vi.spyOn(globalThis, 'fetch');
    api.onGenerate = () => late.promise;
    await begin();
    await advance(35_000);
    expect(fetch.mock.calls[0][1]?.signal?.aborted).toBe(true);
    expect(screen.getByRole('alert').textContent).toBe(M.dispatch.no_answer);
    await act(async () => { fireEvent.click(button(M.buttons.generate)); });
    const keys = api.posts('/generate').map((c) => c.headers['idempotency-key']);
    expect(keys).toEqual([keys[0], keys[0]]);
  });

  it('a suspended tab discards an answer beyond its elapsed deadline before the timer fires', async () => {
    const { api, view } = expiring();
    const late = deferred();
    api.onGenerate = () => late.promise;
    await begin();
    vi.setSystemTime(start + 35_000);
    await act(async () => late.resolve({ status: 202, body: { job_id: view.job_id } }));
    expect(screen.getByRole('alert').textContent).toBe(M.dispatch.no_answer);
    expect(api.calls).toHaveLength(1);
  });

  it('a review read timeout offers one manual read without claiming the job is ready', async () => {
    const { api, view } = expiring(600);
    const late = deferred();
    api.onGetReview = () => late.promise;
    await begin();
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_checking);
    await advance(35_000);
    expect(screen.getByText(M.screen.load_no_answer)).toBeTruthy();
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_not_shown);
    api.onGetReview = () => ({ status: 200, body: view });
    await act(async () => { fireEvent.click(button(M.buttons.try_again)); });
    expect(screen.getByRole('navigation').textContent).toContain(M.screen.state_ready);
    expect(api.gets()).toHaveLength(2);
  });

  it.each(['headers', 'body'])('a decision waiting for %s gets one recovery read and no automatic resubmission', async (stage) => {
    const { api, view } = expiring(600);
    await begin();
    const late = deferred();
    api.onPostReview = () => late.promise;
    await confirm();
    await advance(20_000);
    const accepted = { status: 201, body: { ...viewOf('finalised_all'), job_id: view.job_id } };
    if (stage === 'body') {
      vi.spyOn(Response.prototype, 'text').mockImplementationOnce(() => new Promise(() => {}));
      await act(async () => late.resolve(accepted));
    }
    await advance(14_999);
    expect(api.gets()).toHaveLength(1);
    await advance(1);
    if (stage === 'headers') await act(async () => late.resolve(accepted));
    expect(api.posts()).toHaveLength(1);
    expect(api.gets()).toHaveLength(2);
    expect(screen.getByText(M.review.lost.unknown)).toBeTruthy();
    expect(screen.queryByText(M.screen.complete)).toBeNull();
  });

  it('the five-minute limit is independent of the poll in flight and a manual retry never generates again', async () => {
    const { api, view } = expiring(600);
    const late = deferred();
    const initial = api.onStatus;
    api.onStatus = () => late.promise;
    await begin();
    await advance(299_999);
    expect(screen.queryByText(M.screen.job_ceiling)).toBeNull();
    await advance(1);
    expect(screen.getByText(M.screen.job_ceiling)).toBeTruthy();
    await act(async () => late.resolve(await initial(view.job_id)));
    expect(api.gets()).toHaveLength(0);
    api.onStatus = initial;
    await act(async () => { fireEvent.click(button(M.buttons.try_again)); });
    expect(screen.getByRole('tablist')).toBeTruthy();
    expect(api.posts('/generate')).toHaveLength(1);
  });
});
