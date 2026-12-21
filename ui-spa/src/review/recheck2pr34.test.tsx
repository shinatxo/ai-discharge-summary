import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi } from '../test/harness';
import { M } from './text';
import type { DocKey } from './types';

/**
 * Codex re-check 2 on PR #34 (at f26903b), the screen's findings, each reproduced before its fix (decision 52; the
 * plan approved in decision 58). Every test starts from an invented generation in the fixtures; every typed value
 * is invented.
 */

const H2 = M.screen.unanswered_unknown;
const STALE = { status: 409, body: { ok: false, error: 'stale' } };

const region = (name: string) => screen.getByRole('region', { name });
const controls = (doc: DocKey) => region(TITLES[doc]).querySelector(':scope > .controls') as HTMLElement;
const button = (area: HTMLElement, name: string) => within(area).getByRole('button', { name }) as HTMLButtonElement;
const click = (area: HTMLElement, name: string) => fireEvent.click(button(area, name));
const change = (box: HTMLElement, value: string) => fireEvent.change(box, { target: { value } });
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const alertsWith = (text: string) => screen.queryAllByRole('alert').filter((a) => a.textContent?.includes(text));
const meds = () => region(M.medicines.heading);
const advice = () => region(M.advice.heading);

/** The advice confirmed unchanged and answered with nothing: H2 shows, and nothing could finish. */
async function adviceAnsweredWithNothing(api: FakeApi): Promise<void> {
  const before = api.posts().length;
  api.onPostReview = () => 'network';
  fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
  click(advice(), M.buttons.confirm_advice);
  await waitFor(() => expect(api.posts()).toHaveLength(before + 1));
  await settle();
}

/** A medicines change while the GP letter is hand-edited: the lost-edits dialog opens and waits. */
async function openTheLostEditsDialog(): Promise<void> {
  await openTab(TITLES.part_a);
  click(meds(), M.buttons.edit_medicines);
  change(within(meds()).getAllByRole('textbox', { name: M.medicines.fields.dose })[0], 'SYNTHETIC-DOSE 2mg');
  fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
  click(meds(), M.buttons.confirm_medicines);
  await screen.findByRole('alertdialog');
}

/** Every control on the page that is not the dialog's own, and not one that leaves the screen (the generation
 *  list, Start another generation, Sign out). */
function controlsOutsideTheDialog(): HTMLElement[] {
  const dialog = screen.getByRole('alertdialog');
  const nav = screen.getByRole('navigation');
  return ([...document.querySelectorAll('button, input, textarea, select')] as HTMLElement[])
    .filter((el) => !dialog.contains(el) && !nav.contains(el))
    .filter((el) => el.textContent !== M.buttons.another && el.textContent !== 'Sign out');
}
const enabled = (els: HTMLElement[]) => els.filter((el) => !(el as HTMLButtonElement).disabled)
  .map((el) => `${el.tagName.toLowerCase()} ${el.getAttribute('aria-label') ?? el.textContent ?? ''}`.slice(0, 80));

// ---- (iii) finding 7 -----------------------------------------------------------------------------------------------
// CLASS: a control outside the lost-edits dialog that can send, read or change the review's state while the dialog
// holds the screen (round 1 finding 4's class: nothing changes between a decision being built and being sent).

describe('re-check 2, finding 7: nothing outside the lost-edits dialog acts while it is open', () => {
  it('H2\u2019s Try again is disabled while the dialog waits: no read is sent, and the waiting change is still sent', async () => {
    const api = await openReview(viewOf('two_documents_decided'));
    await adviceAnsweredWithNothing(api);
    expect(alertsWith(H2)).toHaveLength(1);
    await openTheLostEditsDialog();
    const tryAgain = button(alertsWith(H2)[0], M.buttons.try_again);
    expect(tryAgain.disabled).toBe(true);
    const reads = api.gets().length;
    fireEvent.click(tryAgain);
    await settle();
    expect(api.gets()).toHaveLength(reads);
    expect(screen.getByRole('alertdialog')).toBeTruthy();
    const posts = api.posts().length;
    api.onPostReview = () => STALE;
    fireEvent.click(screen.getByRole('button', { name: M.buttons.lost_go }));
    await waitFor(() => expect(api.posts()).toHaveLength(posts + 1));
  });

  it.each([
    ['H2 shown', 'h2'],
    ['the advice marked (refused 409), its Dismiss offered', 'mark'],
    ['PART A\u2019s correction set aside by a refusal, its Dismiss offered', 'aside'],
    ['PART A\u2019s editor open with typed text', 'editor'],
  ] as const)('with %s, every control outside the dialog is disabled while it is open', async (_name, state) => {
    const api = await openReview(viewOf('two_documents_decided'));
    if (state === 'h2') await adviceAnsweredWithNothing(api);
    if (state === 'editor' || state === 'aside') {
      click(controls('part_a'), M.buttons.edit_document);
      const box = screen.getByRole('textbox', { name: TITLES.part_a }) as HTMLTextAreaElement;
      change(box, `${box.value}\nSYNTHETIC-PART-A-CORRECTION`);
    }
    if (state === 'mark' || state === 'aside') {
      api.onPostReview = () => STALE;
      fireEvent.click(within(advice()).getByRole('checkbox', { name: M.screen.attest_advice }));
      click(advice(), M.buttons.confirm_advice);
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      await settle();
      expect(within(advice()).getAllByRole('button', { name: M.buttons.discard_aside }).length).toBeGreaterThan(0);
    }
    if (state === 'aside') {
      expect(within(region(TITLES.part_a)).getAllByRole('button', { name: M.buttons.discard_aside }).length).toBeGreaterThan(0);
    }
    await openTheLostEditsDialog();
    expect(enabled(controlsOutsideTheDialog())).toEqual([]);
  });
});
