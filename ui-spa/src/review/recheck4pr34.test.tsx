import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { fixtures, openReview, viewOf } from '../test/harness';
import type { FakeApi, Reply } from '../test/harness';
import { LIMIT_VARS, M, fmt } from './text';

/**
 * Codex re-check 4 on PR #34 (at c8935ac), the screen's findings, each reproduced before its fix (decision 63; the plan
 * approved in decision 65). Every test starts from an invented generation in the fixtures; every typed value is invented.
 */

const H3 = M.medicines.redecide;
const BY = M.review.by_status;
const FIELDS = M.medicines.fields;

const meds = () => screen.getByRole('region', { name: M.medicines.heading });
const entry = (n: number) => meds().querySelectorAll('ol.entries > li')[n] as HTMLElement;
const box = (n: number, label: string) => within(entry(n)).getByLabelText(label) as HTMLInputElement;
const type = (n: number, label: string, value: string) => fireEvent.change(box(n, label), { target: { value } });
const press = (area: HTMLElement, name: string) => fireEvent.click(within(area).getByRole('button', { name }));
const tick = (n: number) => fireEvent.click(within(entry(n)).getByRole('checkbox', { name: M.medicines.confirm_tick }));
const dismissals = () => within(meds()).queryAllByRole('button', { name: M.buttons.discard_aside });
const settle = (ms = 30) => act(() => new Promise((r) => setTimeout(r, ms)));
const editorOpen = () => within(meds()).queryByRole('button', { name: M.buttons.discard_changes }) !== null;
/** Every alert on the medicines unit, in the order drawn: a refusal's sentence, or H3 with its Dismiss button. */
const alerts = () => within(meds()).queryAllByRole('alert').map((a) => a.querySelector('p')?.textContent ?? a.textContent);

/** The list confirmed as it stands on the screen, and answered. */
async function confirmList(api: FakeApi, reply: Reply): Promise<void> {
  const before = api.posts().length;
  api.onPostReview = () => reply;
  fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
  press(meds(), M.buttons.confirm_medicines);
  await waitFor(() => expect(api.posts()).toHaveLength(before + 1));
  await settle();
}

const refusal = (status: number, error: string, detail?: unknown): Reply =>
  ({ status, body: { ok: false, error, ...(detail === undefined ? {} : { detail }) } });

// ---- A2, finding 2 --------------------------------------------------------------------------------------------------
// CLASS: a refusal on 5a whose sentence is about the edit that was sent, still shown once that edit is gone from the
// screen, in the place of H3. Two kinds: every 413, and the four that say the change could not be built (decision 65).

const OF_THE_EDIT: [string, Reply, string][] = [
  ['413 payload_too_large', { status: 413, body: fixtures.refusals.payload_too_large }, BY['413'].payload_too_large.text],
  ['413 review_state_too_large', { status: 413, body: fixtures.refusals.review_state_too_large }, BY['413'].review_state_too_large.text],
  ...(['render_failed', 'placeholder_unfilled', 'pinned_line_missing', 'block_not_found'] as const).map(
    (code): [string, Reply, string] => [`422 ${code}`, refusal(422, code), BY['422'][code].text]),
];

/** The first entry's dose changed, confirmed, and refused: the refusal is the unit's one alert. */
async function doseRefused(reply: Reply, says: string): Promise<{ api: FakeApi; was: string }> {
  const api = await openReview(viewOf('fresh'));
  press(meds(), M.buttons.edit_medicines);
  const was = box(0, FIELDS.dose).value;
  type(0, FIELDS.dose, 'SYNTHETIC-DOSE');
  await confirmList(api, reply);
  expect(alerts()).toEqual([says]);
  return { api, was };
}

/** The three marked entries of `fresh` ticked in the open editor, and nothing else done: Discard changes keeps the
 *  ticks, so it leaves the list as it was. */
async function ticksRefused(reply: Reply, says: string, ticked = [1, 2, 3]): Promise<FakeApi> {
  const api = await openReview(viewOf('fresh'));
  press(meds(), M.buttons.edit_medicines);
  for (const n of ticked) tick(n);
  await confirmList(api, reply);
  expect(alerts()).toEqual([says]);
  return api;
}
const ticks = () => [1, 2, 3].map((n) => (within(entry(n)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement).checked);

describe('re-check 4, finding 2: a refusal about the edit that was sent goes with that edit, on the medicines list', () => {
  describe.each(OF_THE_EDIT)('%s', (_name, reply, says) => {
    it('Codex\u2019s steps: the dose restored, then Discard changes: it is gone at the first, and H3 shows with its mark', async () => {
      const { api, was } = await doseRefused(reply, says);
      type(0, FIELDS.dose, was);
      expect(alerts()).toEqual([H3]);
      press(meds(), M.buttons.discard_changes);
      expect(editorOpen()).toBe(false);
      expect(alerts()).toEqual([H3]);
      expect(dismissals()).toHaveLength(1);
      expect([api.posts().length, api.gets().length]).toEqual([1, 1]);       // nothing is sent or read for it
    });

    it('Discard changes with the dose still changed: gone, and H3 shows', async () => {
      await doseRefused(reply, says);
      press(meds(), M.buttons.discard_changes);
      expect(alerts()).toEqual([H3]);
      expect(dismissals()).toHaveLength(1);
    });

    it('Discard changes that leaves the list as it was (only ticks were given): gone all the same', async () => {
      await ticksRefused(reply, says);
      press(meds(), M.buttons.discard_changes);
      expect(ticks()).toEqual([true, true, true]);                           // the same list, on the screen
      expect(alerts()).toEqual([H3]);
      expect(dismissals()).toHaveLength(1);
    });

    it('the view read again: gone, as every sentence about what was sent', async () => {
      const view = viewOf('fresh');
      const api = await openReview(view);
      api.onPostReview = () => 'network';                                    // the advice, answered with nothing: H2
      const advice = screen.getByRole('region', { name: M.advice.heading });
      press(advice, M.buttons.reject);
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      await settle();
      press(meds(), M.buttons.edit_medicines);
      type(0, FIELDS.dose, 'SYNTHETIC-DOSE');
      await confirmList(api, reply);
      expect(alerts()).toEqual([says]);
      fireEvent.click(screen.getByRole('button', { name: M.buttons.try_again }));
      await waitFor(() => expect(api.gets().length).toBeGreaterThan(2));
      await settle();
      expect(alerts()).toEqual([H3]);
    });

    it('the control: it stays while the list is as it was sent (the attestation ticked again)', async () => {
      await doseRefused(reply, says);
      fireEvent.click(within(meds()).getByRole('checkbox', { name: M.screen.attest_medicines }));
      expect(alerts()).toEqual([says]);
    });
  });

  // Still true of the list on the screen, so Discard changes that leaves that list as it was does not clear them
  // (decision 65, ruling 4).
  const OF_THE_LIST: [string, Reply, string][] = [
    ['marks_unresolved', refusal(409, 'marks_unresolved', { entries: [3] }),
      fmt(M.review.marks_unresolved_one, { names: 'paracetamol (entry 4)' })],
    ['status_contradicts_entries', refusal(409, 'status_contradicts_entries', { reason: 'listed_without_entries', entries: [] }),
      M.review.reasons.listed_without_entries],
    ['edit_invalid naming a box', refusal(422, 'edit_invalid', { entry: 3, field: 'dose' }),
      fmt(M.review.edit_invalid.entry_field, { ...LIMIT_VARS, field: FIELDS.dose, n: 4 })],
  ];
  it.each(OF_THE_LIST)('partner: %s stays through Discard changes that leaves the list as it was, and goes when the list changes', async (_name, reply, says) => {
    await ticksRefused(reply, says, [1, 2]);                                 // some of the marked entries, not the last
    press(meds(), M.buttons.discard_changes);
    expect(ticks()).toEqual([true, true, false]);
    expect(alerts()).toEqual([says]);
    tick(3);
    expect(alerts()).toEqual([H3]);
  });

  // About the request alone, or the unit's count: nothing done to the list makes it untrue (decision 58).
  const STAYS: [string, Reply, string][] = [
    ['409 review_limit', refusal(409, 'review_limit'), BY['409'].review_limit.text],
    ['400 bad_request', refusal(400, 'bad_request'), BY['400'].bad_request.text],
    ['422 edit_invalid with a field that is not an entry\u2019s', refusal(422, 'edit_invalid', { field: 'entries' }), M.review.edit_invalid.other],
  ];
  it.each(STAYS)('partner: %s stays through both', async (_name, reply, says) => {
    const { was } = await doseRefused(reply, says);
    type(0, FIELDS.dose, was);
    expect(alerts()).toEqual([says]);
    press(meds(), M.buttons.discard_changes);
    expect(alerts()).toEqual([says]);
  });
});
