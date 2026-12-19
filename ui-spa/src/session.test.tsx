import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { fetchAuthSession } from 'aws-amplify/auth';
import { describe, expect, it, vi } from 'vitest';

import { App } from './App';
import { authUserStorageKey } from './amplify-config';
import { M } from './review/text';
import { FakeApi, NOTES_SHA, deferred, generate, openReview, startApp, viewOf } from './test/harness';
import { authSession, clinician, otherClinician, pendingSession } from './test/session';

const LABEL = 'TEST-LABEL-A';
const marker = 'PRIVATE-EDIT-A';
const signIn = vi.mocked(fetchAuthSession);
const switched = () => signIn.mockResolvedValue(authSession(otherClinician, 'token-b'));

async function closed() {
  await screen.findByText(M.screen.session_changed);
  expect(screen.queryByRole('navigation')).toBeNull();
  expect(screen.queryByRole('tablist')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(document.body.textContent).not.toContain(LABEL);
  expect(document.body.textContent).not.toContain(marker);
  expect(document.querySelector('[data-print]')).toBeNull();
}

describe('clinical state is bound to the Authenticator subject', () => {
  it('with no signed-in subject the notes form is unavailable', async () => {
    render(<App />);
    await closed();
  });

  it('a replacement Authenticator user gets a new workspace and no patient state', async () => {
    const api = new FakeApi().install();
    api.queue(viewOf('steps_decided'));
    const { rerender } = render(<App user={clinician} />);
    await generate(LABEL);
    await screen.findByRole('tablist');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.edit_advice }));
    fireEvent.change(screen.getByLabelText(M.advice.box_label), { target: { value: marker } });
    switched();
    rerender(<App user={otherClinician} />);
    expect(screen.queryByRole('navigation')).toBeNull();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(document.body.textContent).not.toContain(LABEL);
    expect((screen.getByLabelText(M.screen.label_field) as HTMLInputElement).value).toBe('');
    expect((screen.getByLabelText(/Ward-round notes/) as HTMLTextAreaElement).value).toBe('');
    signIn.mockResolvedValue(authSession());
    rerender(<App user={clinician} />);
    expect(screen.queryByRole('navigation')).toBeNull();
    expect(document.body.textContent).not.toContain(marker);
  });

  it.each(['changed', 'missing', 'expired', 'failed'])('a %s session sends no notes', async (reason) => {
    const api = startApp();
    if (reason === 'changed') switched();
    if (reason === 'missing') signIn.mockResolvedValue({});
    if (reason === 'expired') signIn.mockResolvedValue(authSession(clinician, 'expired', 1));
    if (reason === 'failed') signIn.mockRejectedValue(new Error(marker));
    await generate(LABEL);
    await closed();
    expect(api.calls).toHaveLength(0);
  });

  it('no clinical edit is sent under a replacement token', async () => {
    const api = await openReview(viewOf('steps_decided'), LABEL);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.edit_advice }));
    fireEvent.change(screen.getByLabelText(M.advice.box_label), { target: { value: marker } });
    fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_advice }));
    switched();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.confirm_advice }));
    await closed();
    expect(api.posts()).toHaveLength(0);
    expect(api.gets()).toHaveLength(1);
  });

  it('a token refresh for the same subject preserves the review and sends the new token', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view, LABEL);
    signIn.mockResolvedValue(authSession(clinician, 'refreshed-id-token'));
    api.onPostReview = () => ({ status: 201, body: { ...viewOf('one_document_decided'), job_id: view.job_id } });
    fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_document }));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.confirm_document }));
    await screen.findByText(M.screen.held);
    expect(api.posts()[0].headers.authorization).toBe('Bearer refreshed-id-token');
    expect(document.body.textContent).toContain(LABEL);
  });

  it.each(['generate', 'status', 'open', 'decision'])('a late %s response is discarded even without a storage event', async (step) => {
    const view = viewOf('steps_decided');
    const api = startApp();
    api.queue(view);
    const slow = deferred();
    if (step === 'generate') api.onGenerate = () => slow.promise;
    if (step === 'status') api.onStatus = () => slow.promise;
    if (step === 'open') api.onGetReview = () => slow.promise;
    if (step === 'decision') api.onPostReview = () => slow.promise;
    await generate(LABEL);
    if (step === 'decision') {
      await screen.findByRole('tablist');
      fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_document }));
      fireEvent.click(screen.getByRole('button', { name: M.buttons.confirm_document }));
    }
    const count = ['generate', 'status', 'open', 'decision'].indexOf(step) + 1;
    await waitFor(() => expect(api.calls).toHaveLength(count));
    switched();
    const body = step === 'decision' || step === 'open'
      ? { ...viewOf('finalised_all'), job_id: view.job_id }
      : { ok: true, job_id: view.job_id, status: 'complete', input_sha256: NOTES_SHA };
    slow.resolve({ status: step === 'decision' ? 201 : step === 'generate' ? 202 : 200, body });
    await closed();
    expect(api.calls).toHaveLength(count);
    expect(screen.queryByText(M.screen.complete)).toBeNull();
  });

  it('a storage change of account is terminal even if a pending check returns the original account', async () => {
    const api = await openReview(viewOf('steps_decided'), LABEL);
    const slow = pendingSession();
    signIn.mockReturnValueOnce(slow.promise);
    fireEvent.click(screen.getAllByRole('button', { name: M.buttons.reject })[0]);
    fireEvent(window, new StorageEvent('storage', { key: authUserStorageKey }));
    await closed();
    await act(async () => slow.resolve(authSession()));
    expect(api.posts()).toHaveLength(0);
    await closed();
  });

  it('a restored tab stays concealed until the identity check finishes', async () => {
    await openReview(viewOf('finalised_all'), LABEL);
    fireEvent(window, new Event('pagehide'));
    expect(screen.queryByRole('tablist')).toBeNull();
    const slow = pendingSession();
    signIn.mockReturnValueOnce(slow.promise);
    fireEvent(window, new Event('pageshow'));
    expect(screen.queryByRole('button', { name: M.buttons.copy })).toBeNull();
    await act(async () => slow.resolve(authSession(otherClinician)));
    await closed();
  });
});
