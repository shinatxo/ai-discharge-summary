import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { fetchAuthSession } from 'aws-amplify/auth';
import { describe, expect, it, vi } from 'vitest';

import { TITLES, deferred, fixtures, generate, openReview, openTab, viewOf } from '../test/harness';
import { authSession, pendingSession } from '../test/session';
import { M } from './text';

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const returnToFirst = () => fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));

function changeDose() {
  click(M.buttons.edit_medicines);
  const input = screen.getAllByLabelText(M.medicines.fields.dose)[2] as HTMLInputElement;
  expect(input.value).toBe('10mg');
  fireEvent.change(input, { target: { value: '15mg' } });
  expect(input.value).toBe('15mg');
}

function decideC(action: 'accept' | 'reject') {
  if (action === 'accept') fireEvent.click(screen.getByRole('checkbox', { name: M.screen.attest_document }));
  click(action === 'accept' ? M.buttons.confirm_document : M.buttons.reject);
}

describe('a final decision belongs to its generation across navigation', () => {
  it('a late change in the same editor cancels the earlier attestation during authorisation', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    await openTab(TITLES.part_c);
    click(M.buttons.edit_document);
    const box = screen.getByRole('textbox', { name: TITLES.part_c }) as HTMLTextAreaElement;
    const slow = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(slow.promise);
    decideC('accept');
    expect(box.disabled).toBe(true);
    // Simulate an input event that was already queued when the controls froze.
    const correction = box.value + '\nSYNTHETIC-CORRECTION';
    fireEvent.change(box, { target: { value: correction } });
    await act(async () => slow.resolve(authSession()));
    expect(api.posts()).toHaveLength(0);
    expect(box.disabled).toBe(false);
    expect(box.value).toBe(correction);
    expect((screen.getByRole('checkbox', { name: M.screen.attest_document }) as HTMLInputElement).checked).toBe(false);
  });

  it.each(['reject', 'accept'] as const)('leaving during authorisation cancels a final %s before dispatch', async (action) => {
    const api = await openReview(viewOf('two_documents_decided'));
    await openTab(TITLES.part_c);
    const slow = pendingSession();
    vi.mocked(fetchAuthSession).mockReturnValueOnce(slow.promise);
    decideC(action);
    expect(api.posts()).toHaveLength(0);
    click(M.buttons.another);
    returnToFirst();
    await screen.findByRole('tablist');
    changeDose();
    await act(async () => slow.resolve(authSession()));
    expect(api.posts()).toHaveLength(0);
    expect(screen.getByDisplayValue('15mg')).toBeTruthy();
  });

  it.each(['reject', 'accept'] as const)('an outstanding final %s blocks only its generation until a fresh read', async (action) => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const slow = deferred();
    api.onPostReview = () => slow.promise;
    await openTab(TITLES.part_c);
    decideC(action);
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: 'part_c', action, review_rev: view.review_rev });

    click(M.buttons.another);
    api.queue(viewOf('steps_decided'));
    await generate('BED-9-ZZ');
    await screen.findByRole('tablist');
    changeDose();
    returnToFirst();
    // Let the status check finish. A review GET now could still see the old revision.
    await waitFor(() => expect(screen.queryByText(M.screen.job_pending)).toBeNull());
    expect(api.gets()).toHaveLength(2);
    expect(screen.getByText(M.screen.finishing)).toBeTruthy();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.queryByRole('button', { name: M.buttons.edit_medicines })).toBeNull();

    const final = { ...viewOf('finalised_mixed'), job_id: view.job_id };
    if (action === 'accept') final.units.part_c = viewOf('finalised_all').units.part_c;
    const read = deferred();
    api.onGetReview = () => read.promise;
    await act(async () => slow.resolve({ status: 201, body: final }));
    await waitFor(() => expect(api.gets()).toHaveLength(3));
    expect(api.gets()[2].path).toBe(`/generations/${view.job_id}/review`);
    expect(screen.queryByRole('tablist')).toBeNull();
    await act(async () => read.resolve({ status: 200, body: final }));
    await screen.findByText(M.screen.complete);
    expect(screen.queryByRole('button', { name: M.buttons.edit_medicines })).toBeNull();
    expect(screen.queryByDisplayValue('15mg')).toBeNull();
    expect(api.posts()).toHaveLength(1);
  });

  it.each([false, true])('an unchanged read after a lost final reply stays read-only, remounted = %s', async (remount) => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const slow = deferred();
    api.onPostReview = () => slow.promise;
    await openTab(TITLES.part_c);
    decideC('reject');
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    if (remount) {
      click(M.buttons.another);
      returnToFirst();
      await waitFor(() => expect(screen.queryByText(M.screen.job_pending)).toBeNull());
    }
    // The single recovery read may race a late commit. The original revision proves nothing.
    await act(async () => slow.resolve('network'));
    await waitFor(() => expect(api.gets()).toHaveLength(2));
    // Decision 36 (CSO, 18 Dec 2026): the tabs stay disabled while the outcome is unknown,
    // so the tab on screen is the only one, and nothing on it can be decided. A return
    // remounts the screen on the discharge summary; staying keeps the patient version.
    await screen.findByText(M.screen.finish_unknown);
    for (const tab of screen.getAllByRole('tab')) expect((tab as HTMLButtonElement).disabled).toBe(true);
    screen.getByRole('region', { name: remount ? TITLES.part_a : TITLES.part_c });
    const edit = screen.queryByRole('button', { name: M.buttons.edit_medicines }) as HTMLButtonElement | null;
    expect(edit === null || edit.disabled).toBe(true);
    for (const reject of screen.queryAllByRole('button', { name: M.buttons.reject })) {
      expect((reject as HTMLButtonElement).disabled).toBe(true);
    }
    api.views[view.job_id] = { ...viewOf('finalised_mixed'), job_id: view.job_id };
    click(M.buttons.try_again);
    await screen.findByText(M.screen.complete);
    expect(api.gets()).toHaveLength(3);
    expect(api.posts()).toHaveLength(1);
  });

  it.each(['lost', 'stale'])('a %s final reply also requires a new read and never repeats the POST', async (result) => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    const slow = deferred();
    api.onPostReview = () => slow.promise;
    await openTab(TITLES.part_c);
    decideC('reject');
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    click(M.buttons.another);
    returnToFirst();
    await waitFor(() => expect(screen.queryByText(M.screen.job_pending)).toBeNull());
    expect(api.gets()).toHaveLength(1);
    expect(screen.queryByRole('tablist')).toBeNull();

    const lost = result === 'lost';
    api.views[view.job_id] = { ...viewOf(lost ? 'finalised_mixed' : 'after_step_edit'), job_id: view.job_id };
    await act(async () => slow.resolve(lost ? 'network' : { status: 409, body: fixtures.refusals.stale }));
    await screen.findByRole('tablist');
    expect(api.gets()).toHaveLength(2);
    if (lost) {
      expect(screen.getByText(M.screen.complete)).toBeTruthy();
      expect(screen.queryByRole('button', { name: M.buttons.edit_medicines })).toBeNull();
    } else {
      changeDose();
    }
    expect(api.posts()).toHaveLength(1);
  });
});
