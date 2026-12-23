import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, fixtures, openReview, openTab, viewOf } from '../test/harness';
import type { FakeApi, Reply, ViewName } from '../test/harness';
import { LIMIT_VARS, M, describesTheText, fmt, isRefusal } from './text';
import type { DocKey, ReviewView } from './types';

/**
 * Codex round 1 on PR #26, findings 4 and 7 (the author's rulings of 14 Dec 2026, about 15:12, and F, about
 * 15:30); and re-check 1, findings 3 and 5 (ruling G, 15 Dec 2026).
 *
 * FINDING 4, AS ITS CLASS. A refusal of a document edit is true of THE TEXT THAT WAS SENT: a block that is
 * missing, moved or without its blank line, a note left in the patient version, a text that cannot be saved, is
 * too long, or is too large to keep with the generation (every 413: re-check 1, finding 3). Both S9 and S10
 * stayed on the screen over a draft that had been put back as it was. Such a sentence goes as soon as that
 * document's text changes, on "Start this edit again", and when the editor closes. It stays through anything
 * done in another unit, short of sending another decision: every decision sent clears the one message on the
 * screen, and it has to clear this one (K2, below).
 *
 * FINDING 7. The sentence for a refusal this screen cannot act on stays through the read of the view that it asks
 * for. Whether the server refused is read from its answer, not from which sentence was chosen for it: a status
 * below 500 and a code this app knows for that status (re-check 1, finding 5).
 */

const panel = (doc: DocKey) => screen.getByRole('region', { name: TITLES[doc] });
const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const editor = (doc: DocKey) => within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
/** What the document's own message says. (The step units inside PART A have messages of their own.) */
const said = (doc: DocKey) => {
  const alert = panel(doc).querySelector(':scope > [role="alert"]');
  return alert ? (alert.querySelector('p') ?? alert).textContent : null;      // the sentence, not its control
};
// Decision 48 (R-B, 19 Dec 2026): every refused decision marks its unit. While the refusal's own sentence is on
// the document it is the one alert there (decision 45); once a change of the text clears it, the document's
// mark says H4 in its place, until it is decided again or the correction dismissed. Until then nothing was left.
const H4 = M.screen.redecide_document;

function later(of: ReviewView, name: ViewName): ReviewView {
  return { ...viewOf(name), job_id: of.job_id };
}

function open(doc: DocKey, text: (base: string) => string): string {
  fireEvent.click(button(own(doc), M.buttons.edit_document));
  return type(doc, text(editor(doc).value));
}

function type(doc: DocKey, text: string): string {
  fireEvent.change(editor(doc), { target: { value: text } });
  return text;
}

function confirmIt(doc: DocKey): void {
  fireEvent.click(tick(own(doc), M.screen.attest_document));
  fireEvent.click(button(own(doc), M.buttons.confirm_document));
}

const S9 = 'The "PATIENT IDENTIFIERS:" line is not where it was in the draft, before the "LANGUAGE:" line. '
  + 'Put it back there, or press "Start this edit again".';
const S10 = 'The "SAFETY NET:" block must be followed by a blank line. Leave one straight after it, before any other text.';
const TODAY = (block: string, way: string) =>
  `The ${block} is missing or changed. Put it back exactly as it was, or press "Start this edit again". ${way}`;

/** Every refusal of a document edit whose sentence is about the text: the review function's own answers, and for
 *  S9 and S10 to the very text that is sent here. */
const ABOUT_THE_TEXT: Record<string, { status: number; refusal: keyof typeof fixtures.refusals; doc: DocKey; says: string; text?: string }> = {
  'S9, a block out of its order': {
    status: 422, refusal: 'block_moved_first_a', doc: 'part_a', says: S9, text: fixtures.sent.block_moved_first_a.text,
  },
  'S10, no blank line after a box': {
    status: 422, refusal: 'block_not_ended_a', doc: 'part_a', says: S10, text: fixtures.sent.block_not_ended_a.text,
  },
  'a block missing or changed': {
    status: 422, refusal: 'block_medicine_typed_under_a', doc: 'part_a',
    says: TODAY('"MEDICATIONS:" box', M.blocks.ways.medications),
  },
  'a note left in the patient version': {
    status: 422, refusal: 'clinician_note_in_part_c', doc: 'part_c', says: M.review.by_status['422'].clinician_note_in_part_c.text,
  },
  'a text that cannot be saved': {
    status: 422, refusal: 'edit_invalid_text', doc: 'part_b', says: fmt(M.review.edit_invalid.text, LIMIT_VARS),
  },
  'a text that is too long': {
    status: 413, refusal: 'payload_too_large', doc: 'part_b', says: M.review.by_status['413'].payload_too_large.text,
  },
  'an edit that is too large to keep': {
    status: 413, refusal: 'review_state_too_large', doc: 'part_a', says: M.review.by_status['413'].review_state_too_large.text,
  },
};

/** On the review screen, with one of these refusals shown and the editor open on the text that was refused. */
async function refused(kind: keyof typeof ABOUT_THE_TEXT): Promise<{ api: FakeApi; doc: DocKey; says: string; text: string }> {
  const { status, refusal, doc, says, text } = ABOUT_THE_TEXT[kind];
  const api = await openReview(viewOf('steps_accepted'));
  api.onPostReview = () => ({ status, body: fixtures.refusals[refusal] });
  await openTab(TITLES[doc]);
  const typed = open(doc, (base) => text ?? `${base}\nTyped by the clinician.`);
  confirmIt(doc);
  await waitFor(() => expect(said(doc)).toBe(says));
  expect(editor(doc).value).toBe(typed);
  return { api, doc, says, text: typed };
}

const CLEARS: Record<string, (doc: DocKey) => void> = {
  'one character typed in that document': (doc) => { type(doc, `${editor(doc).value}x`); },
  '"Start this edit again"': (doc) => fireEvent.click(button(panel(doc), M.buttons.restart_edit)),
  'the editor closed': (doc) => fireEvent.click(button(own(doc), M.buttons.close_editor)),
};

const other = (doc: DocKey): DocKey => (doc === 'part_b' ? 'part_c' : 'part_b');
const STAYS: Record<string, (doc: DocKey) => Promise<void> | void> = {
  'nothing at all': () => undefined,
  'the attestation ticked': (doc) => { fireEvent.click(tick(own(doc), M.screen.attest_document)); },
  'another document looked at': async (doc) => {
    await openTab(TITLES[other(doc)]);
    await openTab(TITLES[doc]);
  },
  'another document typed in, started again and closed': async (doc) => {
    await openTab(TITLES[other(doc)]);
    open(other(doc), (base) => `${base}\nSomething else.`);
    fireEvent.click(button(panel(other(doc)), M.buttons.restart_edit));
    fireEvent.click(button(own(other(doc)), M.buttons.close_editor));
    await openTab(TITLES[doc]);
  },
  'the medicines list changed on the screen': async (doc) => {
    await openTab(TITLES.part_a);
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.change(within(medicines()).getAllByLabelText('Dose')[0], { target: { value: '250mg' } });
    await openTab(TITLES[doc]);
  },
  'the advice typed in, and its editor closed': async (doc) => {
    await openTab(TITLES.part_a);
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText(M.advice.box_label), { target: { value: 'Rest at home.' } });
    fireEvent.click(button(advice(), M.buttons.close_editor));
    await openTab(TITLES[doc]);
  },
};

describe('finding 4: a refusal of a document edit does not outlive the text it was sent for', () => {
  describe.each(Object.keys(ABOUT_THE_TEXT))('%s', (kind) => {
    it.each(Object.keys(CLEARS))('cleared by %s, and it does not come back', async (action) => {
      const { api, doc, says } = await refused(kind);
      CLEARS[action](doc);
      expect(said(doc)).toBe(H4);
      await openTab(TITLES[other(doc)]);
      await openTab(TITLES[doc]);
      expect(said(doc)).toBe(H4);
      expect(document.body.textContent).not.toContain(says);
      expect([api.posts().length, api.gets().length]).toEqual([1, 1]);       // and nothing is sent or read for it
    });

    it.each(Object.keys(STAYS))('the control: it stays through %s', async (action) => {
      const { api, doc, says, text } = await refused(kind);
      await STAYS[action](doc);
      expect(said(doc)).toBe(says);
      expect(editor(doc).value).toBe(text);
      expect(api.posts()).toHaveLength(1);
    });
  });

  it('the draft put back as it was is confirmed as it stands, with nothing left on the screen', async () => {
    const { doc } = await refused('S10, no blank line after a box');
    fireEvent.click(button(panel(doc), M.buttons.restart_edit));
    expect(editor(doc).value).toBe(viewOf('steps_accepted').units[doc].text);
    expect(said(doc)).toBe(H4);
  });

  it('which refusals those are: five, and for a text that cannot be saved only the document\'s', () => {
    const table = M.review.by_status as Record<string, Record<string, unknown>>;
    const pairs = Object.entries(table).flatMap(([status, codes]) => Object.keys(codes).map((code) => [Number(status), code] as const));
    const about = (detail: Record<string, unknown>) =>
      pairs.filter(([status, code]) => describesTheText(status, code, detail)).map(([status, code]) => `${status} ${code}`);
    expect(about({ field: 'text' }).sort()).toEqual(
      ['413 payload_too_large', '413 review_state_too_large', '422 clinician_note_in_part_c', '422 edit_invalid', '422 required_block_missing']);
    for (const field of ['advice', 'edit', 'dose', undefined]) expect(about({ field })).not.toContain('422 edit_invalid');
    expect(describesTheText(422, 'edit_invalid', { field: 'text', entry: 0 })).toBe(true);
    expect(describesTheText(409, 'required_block_missing')).toBe(false);          // a 409 closes the review
    expect(describesTheText(422, null)).toBe(false);
  });

  it('a message that is not about the text stays when the text changes: "decided 99 times"', async () => {
    const says = M.review.by_status['409'].review_limit.text;
    const reply: Reply = { status: 409, body: { ok: false, error: 'review_limit' } };
    const api = await openReview(viewOf('steps_accepted'));
    api.onPostReview = () => reply;
    open('part_a', (base) => `${base}\nTyped.`);
    confirmIt('part_a');
    await waitFor(() => expect(said('part_a')).toBe(says));
    for (const action of Object.values(CLEARS)) action('part_a');
    expect(said('part_a')).toBe(says);
  });

  it.each([
    ['"the advice cannot be saved"', { status: 422, body: fixtures.refusals.edit_invalid_advice }, fmt(M.review.edit_invalid.advice, LIMIT_VARS)],
    ['"your edits are too large to save"', { status: 413, body: fixtures.refusals.review_state_too_large }, M.review.by_status['413'].review_state_too_large.text],
  ])('another unit\'s message is not cleared by a document\'s text: the advice\'s stays: %s', async (_name, reply: Reply, says) => {
    const api = await openReview(viewOf('steps_accepted'));
    api.onPostReview = () => reply;
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText(M.advice.box_label), { target: { value: 'See [the] leaflet' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(within(advice()).getByRole('alert').textContent).toBe(says));
    open('part_a', (base) => `${base}\nTyped.`);
    for (const action of Object.values(CLEARS)) action('part_a');
    expect(within(advice()).getByRole('alert').textContent).toBe(says);
  });
});

describe('K2: an S9 or an S10 is gone once a step unit is decided again, and the same text is then told less', () => {
  /** A step unit decided from its own controls, while the document's refusal is on the screen. */
  const DECISIONS = {
    'the medicines confirmed again': {
      view: 'medicines_accepted_again', after: 'after_the_medicines', keepsTheEditor: true,
      decide: () => {
        fireEvent.click(tick(medicines(), M.screen.attest_medicines));
        fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
      },
    },
    'the advice changed': {
      view: 'advice_changed_later', after: 'after_the_advice', keepsTheEditor: false,
      decide: () => {
        fireEvent.click(button(advice(), M.buttons.edit_advice));
        fireEvent.change(within(advice()).getByLabelText(M.advice.box_label), { target: { value: 'Come back if you feel worse.' } });
        fireEvent.click(tick(advice(), M.screen.attest_advice));
        fireEvent.click(button(advice(), M.buttons.confirm_advice));
      },
    },
  } as const;
  const NOW = {
    block_moved_first_a_after_the_medicines: TODAY('"LANGUAGE:" line', M.blocks.ways.language_line),
    block_not_ended_a_after_the_medicines: TODAY('"SAFETY NET:" block', M.blocks.ways.safety_net),
    block_moved_first_a_after_the_advice: TODAY('"SAFETY NET:" block', M.blocks.ways.safety_net),
    block_not_ended_a_after_the_advice: TODAY('"SAFETY NET:" block', M.blocks.ways.safety_net),
  } as const;
  const cases = (['block_moved_first_a', 'block_not_ended_a'] as const).flatMap((text) =>
    (Object.keys(DECISIONS) as (keyof typeof DECISIONS)[]).map((decision) => [text, decision] as const));

  it.each(cases)('%s, then %s', async (name, decision) => {
    const { view: next, after, keepsTheEditor, decide } = DECISIONS[decision];
    const view = viewOf('steps_accepted');
    const { text } = fixtures.sent[name];
    const first = name === 'block_moved_first_a' ? S9 : S10;
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals[name] });
    open('part_a', () => text);
    confirmIt('part_a');
    await waitFor(() => expect(said('part_a')).toBe(first));

    api.onPostReview = () => ({ status: 201, body: later(view, next) });
    decide();
    await waitFor(() => expect(within(medicines()).queryAllByRole('button', { name: M.buttons.confirm_medicines })).toHaveLength(1));
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    await waitFor(() => expect(button(own('part_a'), keepsTheEditor ? M.buttons.close_editor : M.buttons.edit_document).disabled).toBe(false));
    // The editor closed by the step change is displaced and A is marked: one hold, whose sentence is displaced_text
    // and not H4 as well (Codex re-check 2 on PR #34, finding 3; decision 58).
    expect(said('part_a')).toBe(keepsTheEditor ? H4 : M.screen.displaced_text);
    expect(document.body.textContent).not.toContain(first);

    // the same document text again
    if (!keepsTheEditor) open('part_a', () => text);
    expect(editor('part_a').value).toBe(text);
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals[`${name}_${after}`] });
    confirmIt('part_a');
    await waitFor(() => expect(said('part_a')).toBe(NOW[`${name}_${after}`]));
    expect(api.posts()[2].body).toMatchObject({ unit: 'part_a', action: 'edit', review_rev: 3, edit: { text } });
  });
});

describe('finding 7: the sentence for a refusal this screen cannot act on is still there after the view is read again', () => {
  const settled = async (api: FakeApi) => waitFor(() => expect(api.gets()).toHaveLength(2));

  it.each<[string, Record<string, unknown>]>([
    ['a block that does not stand at that place in the view (C2)', { block: 'medications', at: 99 }],
    ['a neighbour that does not', { block: 'medications', at: 4, reason: 'out_of_order', before: { block: 'safety_net', at: 0 } }],
    ['a reason this app does not know', { block: 'medications', at: 4, reason: 'made_up' }],
    ['the shape of an earlier server', { block: 'medications' }],
  ])('%s', async (_name, detail) => {
    const api = await openReview(viewOf('steps_accepted'));
    api.onPostReview = () => ({ status: 422, body: { ok: false, error: 'required_block_missing', detail } });
    const typed = open('part_a', (base) => `${base}\nTyped by the clinician.`);
    confirmIt('part_a');
    await settled(api);
    await waitFor(() => expect(said('part_a')).toBe(M.review.fallback.text));
    expect(document.body.textContent).not.toContain(M.review.failed.unknown);
    const aside = within(panel('part_a')).getByText(M.screen.unsent_unknown).closest('.unsent') as HTMLElement;
    expect(aside.querySelector('pre')?.textContent).toBe(typed);       // set aside to the letter, not lost
    expect([api.posts().length, api.gets().length]).toEqual([1, 2]);
  });

  it('the same on the medicines list, for a status reason this app does not know', async () => {
    const api = await openReview(viewOf('steps_accepted'));
    api.onPostReview = () => ({ status: 409, body: { ok: false, error: 'status_contradicts_entries', detail: { reason: 'made_up' } } });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await settled(api);
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(M.review.fallback.text));
  });

  it('what counts as a refusal is the answer\'s status and code, whatever sentence they have', () => {
    const table = M.review.by_status as Record<string, Record<string, unknown>>;
    for (const [status, codes] of Object.entries(table)) {
      for (const code of Object.keys(codes)) expect([status, code, isRefusal(Number(status), code)]).toEqual([status, code, Number(status) < 500]);
    }
    for (const [status, code] of [[409, 'brand_new_code'], [422, 'stale'], [422, null], [502, null], [500, 'review_write_failed'], [409, 'toString']] as const) {
      expect([status, code, isRefusal(status, code)]).toEqual([status, code, false]);
    }
    // A status with one meaning is read by itself where NO code came. A code that came and is not one this app
    // knows is not that meaning (Codex re-check 1 on PR #26, finding 5).
    for (const status of [400, 401, 404, 405, 410]) {
      expect([status, isRefusal(status, null), isRefusal(status, 'brand_new_code'), isRefusal(status, 'toString')]).toEqual([status, true, false, false]);
    }
  });
});
