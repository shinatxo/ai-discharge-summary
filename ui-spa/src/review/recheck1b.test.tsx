import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { fixtures, openReview, viewOf } from '../test/harness';
import type { FakeApi, Reply } from '../test/harness';
import { M } from './text';
import { UNIT_5A, UNIT_5B } from './types';

/**
 * Codex re-check 1 on PR #25 (at f0501a8), 13 Dec 2026, P1; the ruling is Shina's (author/CSO),
 * the same day at about 18:50.
 *
 * THE CLASS. Every message on the medicines unit that names entries by number or by name — the
 * still-marked refusal in all its cases, the two status reasons, and "{field} in entry {n}
 * cannot be saved" — describes the list AS IT WAS SENT. It must not outlive that list. Codex's
 * case: amoxicillin, then two entries named ramipril, the first of them held. The refusal says
 * "ramipril (entry 2) cannot be confirmed as written: change or remove it". Entry 1 is then
 * removed; the headings renumber; entry 2 is now the OTHER ramipril, which has a confirm tick,
 * and the sentence still stood. A clinician could change or remove the wrong dose.
 *
 * So such a message is cleared as soon as the medicines list on the screen changes in any way: a
 * field typed, a tick given or taken, an entry removed, added or put back, the discharge status
 * changed. Pressing Confirm again gives a fresh refusal, true of the list as it then is. Nothing
 * else on the screen changes: opening the editor is not a change of the list, nor is the
 * attestation tick, nor anything typed in another unit; and a message that describes no list
 * stays.
 */

const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const entry = (i: number) => medicines().querySelectorAll('.entry')[i] as HTMLElement;
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const box = (i: number, label: string) => within(entry(i)).getByLabelText(label) as HTMLInputElement;
const entryTick = (i: number) => within(entry(i)).getByRole('checkbox', { name: M.medicines.confirm_tick }) as HTMLInputElement;
const entryTicks = (i: number) => within(entry(i)).queryAllByRole('checkbox', { name: M.medicines.confirm_tick });
const status = () => within(medicines()).getByRole('combobox', { name: M.medicines.status_label }) as HTMLSelectElement;
const headings = () => Array.from(medicines().querySelectorAll('.entry-head strong')).map((h) => h.textContent as string);
const said = () => {
  const alert = within(medicines()).queryByRole('alert');
  return alert ? (alert.querySelector('p') ?? alert).textContent : null;      // the sentence, not its control
};
// Decision 48 (R-B, 19 Dec 2026): every refused decision marks its unit. While the refusal's own sentence is on
// the list it is the one alert there (decision 45); once a change of the list clears it, the list's mark says
// H3 in its place, until the list is confirmed again or the correction dismissed. Until then nothing was left.
const H3 = M.medicines.redecide;
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));

async function confirmMedicines(): Promise<void> {
  fireEvent.click(tick(medicines(), M.screen.attest_medicines));
  fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
}

const S3 = '3 entries are still marked: ramipril (entry 1), zyxoprine (entry 2), paracetamol (entry 3). Confirm, change or remove each one.';
const STATUS = 'The status says there are no discharge medicines to list, but the list has medicines that are not stopped or withheld: '
  + 'ramipril (entry 1), zyxoprine (entry 2), paracetamol (entry 3). Change the status or the entries.';
const FIELD = 'Dose in entry 3 cannot be saved. It must be 120 characters or fewer, on one line, with no tabs, square brackets or '
  + 'braces, none of the wording this system adds to flag something for you, and no character that cannot be sent (usually '
  + 'from copying and pasting). The drug name cannot be empty.';

/**
 * The three kinds of refusal that describe the list, each arrived at on the review screen with
 * the editor open and the first entry removed (so that an entry can be put back afterwards).
 * The answers are the real review function's.
 */
const KINDS: Record<string, { reply: Reply; says: string; before: () => void }> = {
  'the still-marked refusal (S3)': {
    reply: { status: 409, body: fixtures.refusals.marks_unresolved_first_removed }, says: S3, before: () => undefined,
  },
  'a status reason': {
    reply: { status: 409, body: fixtures.refusals.status_active_first_removed }, says: STATUS,
    before: () => {
      fireEvent.change(status(), { target: { value: 'none_required' } });
      for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    },
  },
  'a field in an entry that cannot be saved (S4)': {
    reply: { status: 422, body: fixtures.refusals.edit_invalid_field }, says: FIELD,
    before: () => fireEvent.change(box(3, 'Dose'), { target: { value: 'x'.repeat(121) } }),
  },
};

async function refused(kind: keyof typeof KINDS): Promise<FakeApi> {
  const api = await openReview(viewOf('fresh'));
  api.onPostReview = () => KINDS[kind].reply;
  fireEvent.click(button(medicines(), M.buttons.edit_medicines));
  fireEvent.click(button(entry(0), M.buttons.remove_entry));
  KINDS[kind].before();
  await confirmMedicines();
  await waitFor(() => expect(said()).toBe(KINDS[kind].says));
  expect(api.posts()).toHaveLength(1);
  return api;
}

/**
 * The retry, once entry 1 has been put back: what the screen sends, and the review function's answer to
 * that very list (Codex re-check 2 on PR #25, P2; tests/build_review_views.py sends the same list). With
 * nothing but the removal undone the list is the view's own, so the still-marked branch sends an accept.
 */
const RETRIES: Record<keyof typeof KINDS, { reply: Reply; says: string; sent: { action: string; edit?: unknown } }> = {
  'the still-marked refusal (S3)': {
    reply: { status: 409, body: fixtures.refusals.marks_unresolved }, sent: { action: 'accept' },
    says: '3 entries are still marked: ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Confirm, change or remove each one.',
  },
  'a status reason': {
    reply: { status: 409, body: fixtures.refusals.status_active_first_put_back },
    sent: { action: 'edit', edit: fixtures.sent.status_active_first_put_back },
    says: 'The status says there are no discharge medicines to list, but the list has medicines that are not stopped or withheld: '
      + 'amoxicillin (entry 1), ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Change the status or the entries.',
  },
  'a field in an entry that cannot be saved (S4)': {
    reply: { status: 422, body: fixtures.refusals.edit_invalid_first_put_back },
    sent: { action: 'edit', edit: fixtures.sent.edit_invalid_first_put_back },
    says: FIELD.replace('entry 3', 'entry 4'),
  },
};

const THE_CHANGE_WORD = 'the change word of an entry changed';

/** Each kind of change to the medicines list on the screen. */
const CHANGES: Record<string, () => void> = {
  'a field typed': () => fireEvent.change(box(1, 'Frequency'), { target: { value: 'BD' } }),
  'one space typed at the end of a field': () => fireEvent.change(box(2, 'Dose'), { target: { value: `${box(2, 'Dose').value} ` } }),
  'a tick given or taken': () => fireEvent.click(entryTick(2)),
  [THE_CHANGE_WORD]: () => fireEvent.change(within(entry(1)).getByLabelText(M.medicines.tag_label), { target: { value: 'stopped' } }),
  'an entry removed': () => fireEvent.click(button(entry(2), M.buttons.remove_entry)),
  'an entry put back': () => fireEvent.click(button(entry(0), M.buttons.put_back)),
  'an entry added': () => fireEvent.click(button(medicines(), M.buttons.add_entry)),
  'the discharge status changed': () => fireEvent.change(status(), { target: { value: 'referenced_not_listed' } }),
  'the editor closed, which discards the changes': () => fireEvent.click(button(medicines(), M.buttons.discard_changes)),
};

describe('a refusal that names entries does not outlive the list it was sent for', () => {
  for (const kind of Object.keys(KINDS)) {
    // (For a status reason every entry left has a tick, which goes with its change word and would clear the
    // refusal by itself: that case is below, on an entry that has none.)
    const changes = Object.keys(CHANGES).filter((change) => !(kind === 'a status reason' && change === THE_CHANGE_WORD));
    it.each(changes)(`${kind}: cleared by %s`, async (change) => {
      const api = await refused(kind);
      CHANGES[change]();
      expect(said()).toBe(H3);
      // nothing was sent by the change, and nothing read again
      expect(api.posts()).toHaveLength(1);
      expect(api.gets()).toHaveLength(1);
    });

    it(`${kind}: with no change it stays, through the attestation tick and through typing in another unit`, async () => {
      await refused(kind);
      await settle();
      expect(said()).toBe(KINDS[kind].says);
      fireEvent.click(tick(medicines(), M.screen.attest_medicines));        // the attestation is not the list
      fireEvent.click(tick(medicines(), M.screen.attest_medicines));
      fireEvent.click(button(advice(), M.buttons.edit_advice));             // another unit
      fireEvent.change(within(advice()).getByLabelText(M.advice.box_label), { target: { value: 'Rest at home.' } });
      fireEvent.click(button(advice(), M.buttons.close_editor));
      expect(said()).toBe(KINDS[kind].says);
    });

    it(`${kind}: after the change, Confirm gives a fresh refusal, true of the list as it then is`, async () => {
      const api = await refused(kind);
      fireEvent.click(button(entry(0), M.buttons.put_back));
      expect(said()).toBe(H3);
      const { reply, says, sent } = RETRIES[kind];
      api.onPostReview = () => reply;
      await confirmMedicines();
      await waitFor(() => expect(said()).toBe(says));
      expect(headings()).toEqual(['Entry 1: amoxicillin', 'Entry 2: ramipril', 'Entry 3: zyxoprine', 'Entry 4: paracetamol']);
      // ... and the answer is the review function's to what was sent, to the letter
      const view = viewOf('fresh');
      expect(api.posts()).toHaveLength(2);
      expect(api.posts()[1].body).toEqual({
        unit: UNIT_5A, review_rev: view.review_rev, base_sha256: view.units[UNIT_5A].sha256, contract: M.rules.contract, ...sent,
      });
    });
  }

  it(`a status reason: cleared by ${THE_CHANGE_WORD}, and by nothing else that changes with it`, async () => {
    // Nothing is removed here: entry 1 is marked by nothing, so it has no tick to lose. The list sent is the
    // one the retry above sends, and so is its answer.
    const api = await openReview(viewOf('fresh'));
    const { reply, says, sent } = RETRIES['a status reason'];
    api.onPostReview = () => reply;
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(status(), { target: { value: 'none_required' } });
    for (const i of [1, 2, 3]) fireEvent.click(entryTick(i));
    await confirmMedicines();
    await waitFor(() => expect(said()).toBe(says));
    expect(api.posts()[0].body).toMatchObject(sent);
    expect(entryTicks(0)).toHaveLength(0);
    fireEvent.change(within(entry(0)).getByLabelText(M.medicines.tag_label), { target: { value: 'stopped' } });
    expect(said()).toBe(H3);
    expect([1, 2, 3].map((i) => entryTick(i).checked)).toEqual([true, true, true]);      // no tick went with it
    expect(api.posts()).toHaveLength(1);
  });
});

describe('Codex\'s case: amoxicillin, then two entries named ramipril, the first of them held', () => {
  const REFUSAL = '2 entries are still marked: ramipril (entry 2), ramipril (entry 3). Confirm, change or remove each one. '
    + 'ramipril (entry 2) cannot be confirmed as written: change or remove it.';

  it('the refusal is true when it arrives; opening the editor keeps it; removing entry 1 clears it', async () => {
    const api = await openReview(viewOf('two_alike'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_two_alike });
    expect(headings()).toEqual(['Entry 1: amoxicillin', 'Entry 2: ramipril', 'Entry 3: ramipril']);
    await confirmMedicines();
    await waitFor(() => expect(said()).toBe(REFUSAL));
    expect((api.posts()[0].body as { action: string }).action).toBe('accept');
    expect(entryTicks(1)).toHaveLength(0);                      // entry 2 is the one that cannot be confirmed
    expect(entryTicks(2)).toHaveLength(1);

    // Opening the editor is not a change of the list: the sentence the clinician is acting on stays.
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    expect(said()).toBe(REFUSAL);

    fireEvent.click(button(entry(0), M.buttons.remove_entry));
    // Entry 2 is now the OTHER ramipril, with a confirm tick: the sentence would point at it.
    expect(headings()).toEqual(['Entry 1: ramipril', 'Entry 2: ramipril']);
    expect(entryTicks(1)).toHaveLength(0);
    expect(entryTicks(2)).toHaveLength(1);
    expect(said()).toBe(H3);
    expect(medicines().textContent).not.toContain('(entry 2) cannot be confirmed as written');

    // Confirm again: the server answers for the list as sent, and its entry 1 is the held ramipril.
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_two_alike_first_removed });
    await confirmMedicines();
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    const sent = api.posts()[1].body as { action: string; edit: { entries: Record<string, unknown>[] } };
    expect(sent.action).toBe('edit');
    expect(sent.edit.entries.map((e) => [e.drug, e.dose])).toEqual([['ramipril', '2.5mg\tstat'], ['ramipril', '5mg']]);
    await waitFor(() => expect(said()).toBe(
      'Dose in entry 1 cannot be saved. It must be 120 characters or fewer, on one line, with no tabs, square brackets or '
      + 'braces, none of the wording this system adds to flag something for you, and no character that cannot be sent (usually '
      + 'from copying and pasting). The drug name cannot be empty.'));
    expect(box(1, 'Dose').value).toBe('2.5mg␉stat');           // and entry 1 on the screen is that entry
  });

  it('the control: the editor opened and closed with nothing changed, the refusal stays', async () => {
    const api = await openReview(viewOf('two_alike'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_two_alike });
    await confirmMedicines();
    await waitFor(() => expect(said()).toBe(REFUSAL));
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(button(medicines(), M.buttons.discard_changes));
    await settle();
    expect(said()).toBe(REFUSAL);
    expect(headings()).toEqual(['Entry 1: amoxicillin', 'Entry 2: ramipril', 'Entry 3: ramipril']);
  });

  it('with the editor closed, a tick given on the other ramipril clears it', async () => {
    const api = await openReview(viewOf('two_alike'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved_two_alike });
    await confirmMedicines();
    await waitFor(() => expect(said()).toBe(REFUSAL));
    fireEvent.click(entryTick(2));
    expect(said()).toBe(H3);
  });
});

describe('nothing else on the screen changes', () => {
  // Decision 63 (22 Dec 2026): a 413 describes the list that was sent, and goes with it (recheck4pr34.test.tsx). Until
  // then this test held "too large to save" to staying. A unit's count of decisions still describes no list.
  it('a message on the medicines unit that describes no list stays when the list changes', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 409, body: { ok: false, error: 'review_limit' } });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(button(entry(0), M.buttons.remove_entry));
    await confirmMedicines();
    const limit = M.review.by_status['409'].review_limit.text;
    await waitFor(() => expect(said()).toBe(limit));
    fireEvent.change(box(1, 'Frequency'), { target: { value: 'BD' } });
    fireEvent.click(button(entry(0), M.buttons.put_back));
    expect(said()).toBe(limit);
  });

  it('a refusal on the advice unit is not cleared by a change to the medicines list', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.edit_invalid_advice });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText(M.advice.box_label), { target: { value: 'See [the] leaflet' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(within(advice()).getByRole('alert').textContent).toContain('The advice cannot be saved.'));
    fireEvent.click(entryTick(1));
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(box(1, 'Frequency'), { target: { value: 'BD' } });
    expect(within(advice()).getByRole('alert').textContent).toContain('The advice cannot be saved.');
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'edit' });
  });

  it('the refusal clears no tick, no typed value and no attestation with it; only the sentence goes', async () => {
    const api = await refused('the still-marked refusal (S3)');
    fireEvent.change(box(1, 'Frequency'), { target: { value: 'BD' } });
    expect(said()).toBe(H3);
    expect(box(1, 'Frequency').value).toBe('BD');
    expect(medicines().querySelectorAll('.entry-removed')).toHaveLength(1);
    expect(headings()).toEqual(['Entry 1: ramipril', 'Entry 2: zyxoprine', 'Entry 3: paracetamol']);
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5A, action: 'edit' });
  });
});
