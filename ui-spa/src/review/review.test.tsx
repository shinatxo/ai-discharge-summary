import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { FakeBroadcastChannel } from '../test/channel';
import { FakeApi, NOTES_SHA, STATUS_OUTPUT_SENTINEL, TITLES, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { M, fmt } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, ReviewView } from './types';

const CLOSED = M.review.by_status['409'].rerender_mismatch.text;

/** Another state of the SAME generation (the fixtures seed one job per state). */
function later(of: ReviewView, name: ViewName): ReviewView {
  const next = viewOf(name);
  next.job_id = of.job_id;
  return next;
}

const panel = (doc: DocKey) => screen.getByRole('region', { name: TITLES[doc] });
const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const tick = (within_: HTMLElement, name: string) => within(within_).getByRole('checkbox', { name }) as HTMLInputElement;
/** The document's OWN controls. PART A's panel also holds the two step units, each with
 *  an Edit, a tick and a Reject of its own. */
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const editor = (doc: DocKey) => within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
const settle = () => new Promise((r) => setTimeout(r, 30));
const FakeApiOf: { current: FakeApi } = { current: undefined as unknown as FakeApi };

async function editDocument(doc: DocKey, change: (text: string) => string): Promise<string> {
  await openTab(TITLES[doc]);
  fireEvent.click(button(own(doc), M.buttons.edit_document));
  const typed = change(editor(doc).value);
  fireEvent.change(editor(doc), { target: { value: typed } });
  fireEvent.click(tick(own(doc), M.screen.attest_document));
  return typed;
}

// ---------------------------------------------------------------------------------------------

describe('documents are read from the review view, never from the status endpoint', () => {
  it('the status endpoint\'s outputs never reach the screen', async () => {
    const view = viewOf('steps_decided');
    await openReview(view);
    for (const doc of DOCS) {
      await openTab(TITLES[doc]);
      expect(document.body.textContent).not.toContain(STATUS_OUTPUT_SENTINEL);
      expect(panel(doc).textContent).toContain(view.units[doc].text.split('\n')[0]);
    }
  });

  it('an undecided document is shown as a draft, and a decided one says it is held', async () => {
    await openReview(viewOf('one_document_decided'));
    expect(panel('part_a').textContent).toContain(M.screen.held);
    expect(panel('part_a').textContent).not.toContain(M.screen.draft_tag);
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain(M.screen.draft_tag);
  });
});

describe('one decision is one POST with exactly the server\'s keys', () => {
  it('accept: unit, action, review_rev, base_sha256, the version\'s number, and nothing typed in the browser', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view, 'LABEL-SENTINEL-77');
    api.onPostReview = () => ({ status: 201, body: later(view, 'one_document_decided') });
    expect(button(own('part_a'), M.buttons.confirm_document).disabled).toBe(true);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(panel('part_a').textContent).toContain(M.screen.held));
    expect(api.posts()).toHaveLength(1);
    expect(api.posts()[0].path).toBe(`/generations/${view.job_id}/review`);
    expect(api.posts()[0].body).toEqual({
      unit: 'part_a', action: 'accept', review_rev: view.review_rev, base_sha256: view.units.part_a.sha256,
      contract: M.rules.contract,
    });
    expect(api.gets()).toHaveLength(1);              // the 201 carries the view: no read after a success
  });

  it('the attestation tick is required and is asked for again after every decision', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'one_document_decided') });
    fireEvent.click(button(panel('part_a'), M.buttons.confirm_document));       // disabled: nothing is sent
    expect(api.posts()).toHaveLength(0);
    fireEvent.click(tick(panel('part_a'), M.screen.attest_document));
    fireEvent.click(button(panel('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    await waitFor(() => expect(panel('part_a').textContent).toContain(M.screen.held));
    expect(tick(panel('part_a'), M.screen.attest_document).checked).toBe(false);
    expect(button(panel('part_a'), M.buttons.confirm_document).disabled).toBe(true);
    await openTab(TITLES.part_b);
    expect(tick(panel('part_b'), M.screen.attest_document).checked).toBe(false);
    expect(button(panel('part_b'), M.buttons.confirm_document).disabled).toBe(true);
  });

  it('the three Edit controls on the discharge summary have three different names (ruling 15)', async () => {
    await openReview(viewOf('steps_decided'));
    expect(screen.getAllByRole('button', { name: 'Edit medicines' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Edit advice' })).toHaveLength(1);
    expect(screen.getAllByRole('button', { name: 'Edit document' })).toHaveLength(1);
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
    expect(medicines().contains(screen.getByRole('button', { name: 'Edit medicines' }))).toBe(true);
    expect(advice().contains(screen.getByRole('button', { name: 'Edit advice' }))).toBe(true);
    expect(own('part_a').contains(screen.getByRole('button', { name: 'Edit document' }))).toBe(true);
  });

  it('the step units have their own attestations, word for word', async () => {
    await openReview(viewOf('fresh'));
    expect(button(medicines(), M.buttons.confirm_medicines).disabled).toBe(true);
    expect(button(advice(), M.buttons.confirm_advice).disabled).toBe(true);
    expect(tick(medicines(), 'I have checked these medicines against the patient record. They are correct as shown.')).toBeTruthy();
    expect(tick(advice(), 'I have checked this advice. It is the advice this patient should be given.')).toBeTruthy();
    cleanup();
    await openReview(viewOf('steps_decided'));
    expect(tick(panel('part_a'), 'I have read this document in full and corrected anything that was wrong. I am responsible for what it says.')).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------------------------

describe('409 stale: refresh, show what was recorded, never send again', () => {
  async function overtaken(reply: FakeApi['onPostReview'], after: ViewName = 'one_document_decided') {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = await editDocument('part_b', (t) => t.replace('Dear Colleague,', 'Dear Colleague, UNSENT-WORDS-41'));
    api.onPostReview = reply;
    api.views[view.job_id] = later(view, after);
    fireEvent.click(button(panel('part_b'), M.buttons.confirm_document));
    return { api, view, typed };
  }

  it('stale: one POST, one read, the refreshed view, the message, and the unsent text read-only', async () => {
    const { api, typed } = await overtaken(() => ({ status: 409, body: fixtures.refusals.stale }));
    await waitFor(() => expect(within(panel('part_b')).getByRole('alert').textContent).toBe(M.review.by_status['409'].stale.text));
    await settle();
    expect(api.posts()).toHaveLength(1);
    expect(api.gets()).toHaveLength(2);
    expect(within(panel('part_b')).queryByRole('textbox')).toBeNull();          // the editor is closed
    const unsent = panel('part_b').querySelector('.unsent') as HTMLElement;
    expect(unsent.textContent).toContain(M.screen.unsent_unknown);       // since re-check 5, decision C: it was M.screen.unsent
    expect(unsent.querySelector('pre')?.textContent).toBe(typed);
    await openTab(TITLES.part_a);
    expect(panel('part_a').textContent).toContain(M.screen.held);             // what the other tab recorded
    expect(api.posts()).toHaveLength(1);
  });

  it('stale on a medicines edit: the message only; the edited list is dropped and no "unsent text" is promised', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    const first = medicines().querySelectorAll('.entry')[0] as HTMLElement;
    fireEvent.change(within(first).getByLabelText('Dose'), { target: { value: 'DOSE-NOT-SAVED-9g' } });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(M.review.by_status['409'].stale.text));
    await settle();
    expect(api.posts()).toHaveLength(1);
    expect(api.gets()).toHaveLength(2);
    expect(document.body.textContent).not.toContain('Your unsent text is below. It was not saved.');
    expect(document.querySelector('.unsent')).toBeNull();
    expect(document.body.innerHTML).not.toContain('DOSE-NOT-SAVED-9g');
    expect(within(medicines()).queryByLabelText('Dose')).toBeNull();            // the editor is closed
    expect(medicines().querySelectorAll('.entry')[0].textContent).toContain('amoxicillin');
  });

  it('a decision that never reached the server: the same view comes back, and the editor still starts again', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = await editDocument('part_b', (t) => t.replace('Dear Colleague,', 'Dear Colleague, UNSENT-WORDS-41'));
    api.onPostReview = () => 'network';                                   // api.views is unchanged
    fireEvent.click(button(panel('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(within(panel('part_b')).getByRole('alert').textContent).toBe(M.review.lost.unknown));
    expect(within(panel('part_b')).queryByRole('textbox')).toBeNull();
    expect(panel('part_b').querySelector('.unsent pre')?.textContent).toBe(typed);
    expect(tick(panel('part_b'), M.screen.attest_document).checked).toBe(false);
    fireEvent.click(button(panel('part_b'), M.buttons.edit_document));
    expect(editor('part_b').value).toBe(view.units.part_b.text);
    expect(api.posts()).toHaveLength(1);
  });

  it('opening the editor again does not bring the overtaken text back', async () => {
    await overtaken(() => ({ status: 409, body: fixtures.refusals.stale }));
    await waitFor(() => expect(panel('part_b').querySelector('.unsent')).not.toBeNull());
    fireEvent.click(button(panel('part_b'), M.buttons.edit_document));
    expect(editor('part_b').value).not.toContain('UNSENT-WORDS-41');
  });

  it('finalised: the screen locks on the refreshed view', async () => {
    const { api } = await overtaken(() => ({ status: 409, body: fixtures.refusals.finalised }), 'finalised_mixed');
    await waitFor(() => expect(document.body.textContent).toContain(M.screen.complete));
    await settle();
    expect(api.posts()).toHaveLength(1);
    expect(screen.queryByRole('button', { name: M.buttons.confirm_document })).toBeNull();
    expect(screen.queryByRole('button', { name: M.buttons.reject })).toBeNull();
  });

  // Codex re-check 2 on PR #34, finding 2: the sentence waits for the read's view. That view is newer, so it settles
  // an unclear outcome and marks B (decision 48, R-B): H4 stands below the sentence. A refusal's own sentence is
  // B's one alert (decision 45). Until then this test caught the sentence before its view came.
  const H4 = M.screen.redecide_document;
  const alertsIn = (area: HTMLElement) => within(area).queryAllByRole('alert').map((a) => (a.querySelector('p') ?? a).textContent ?? '');
  it.each([
    ['no answer at all (something else was recorded meanwhile)', 'network' as const, [M.review.lost.unknown, H4]],
    ['a 500 with a fixed code', { status: 500, body: { ok: false, error: 'review_write_failed' } }, [M.review.failed.unknown, H4]],
    ['a 502 nobody can read', { status: 502, raw: '<html>Bad Gateway</html>' }, [M.review.failed.unknown, H4]],
    ['a code this app does not know', { status: 409, body: { ok: false, error: 'brand_new_code' } }, [M.review.failed.unknown, H4]],
    ['review_record_exists', { status: 409, body: { ok: false, error: 'review_record_exists' } }, [M.review.by_status['409'].review_record_exists.text]],
  ])('%s: one POST, one read, never a retry', async (_name, reply, texts) => {
    const { api } = await overtaken(() => reply);
    await waitFor(() => expect(alertsIn(panel('part_b'))).toEqual(texts));
    await settle();
    expect(api.posts()).toHaveLength(1);
    expect(api.gets()).toHaveLength(2);
  });

  it('if the refresh itself is refused there is no review screen', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(tick(panel('part_a'), M.screen.attest_document));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.onGetReview = () => ({ status: 410, body: fixtures.refusals.outputs_unavailable });
    fireEvent.click(button(panel('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(screen.queryByRole('tablist')).toBeNull());
    expect(screen.getByRole('alert').textContent).toBe('These drafts have expired and can no longer be opened. Start a new generation.');
    expect(api.posts()).toHaveLength(1);
  });
});

describe('the same code at 409 and at 422 (ruling a4)', () => {
  it.each(['render_failed', 'placeholder_unfilled', 'block_not_found'])(
    'a 409 %s on a decision closes the generation; it is never the edit message', async (code) => {
      const view = viewOf('steps_decided');
      const api = await openReview(view);
      await editDocument('part_b', (t) => `${t}\nMore.`);
      api.onPostReview = () => ({ status: 409, body: { ok: false, error: code } });
      fireEvent.click(button(panel('part_b'), M.buttons.confirm_document));
      await waitFor(() => expect(screen.queryByRole('tablist')).toBeNull());
      expect(screen.getByRole('alert').textContent).toBe(CLOSED);
      expect(document.body.textContent).not.toContain('Change it and try again');
      expect(api.gets()).toHaveLength(1);              // closed: nothing more is read or sent
      expect(api.posts()).toHaveLength(1);
    });

  it('a 422 render_failed keeps the editor and what was typed', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    const typed = await editDocument('part_b', (t) => `${t}\nMore.`);
    api.onPostReview = () => ({ status: 422, body: { ok: false, error: 'render_failed' } });
    fireEvent.click(button(panel('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(within(panel('part_b')).getByRole('alert').textContent)
      .toBe(M.review.by_status['422'].render_failed.text));
    expect(M.review.by_status['422'].render_failed.text).toContain('If it keeps happening, start a new generation or write the documents by hand.');
    expect(editor('part_b').value).toBe(typed);
    expect(api.gets()).toHaveLength(1);
  });

  it.each([
    ['rerender_mismatch', 409, fixtures.refusals.rerender_mismatch, CLOSED],
    ['render_failed from the loader', 409, { ok: false, error: 'render_failed' }, CLOSED],
    ['not_reviewable', 409, { ok: false, error: 'not_reviewable' }, CLOSED],
    ['expired', 410, fixtures.refusals.outputs_unavailable, 'These drafts have expired and can no longer be opened. Start a new generation.'],
    ['not found', 404, fixtures.refusals.not_found, 'This generation was not found.'],
  ])('the view refused with %s: no review screen, one fixed message', async (_name, status, body, text) => {
    const api = startApp();
    api.jobs.push('01HZZZAAAAAAAAAAAAAAAAAA01');
    api.onGetReview = () => ({ status, body });
    await generate('BED-1');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(text));
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(document.body.textContent).not.toContain('no such generation for this user');     // never the server's own words
    expect(screen.queryByRole('button', { name: M.buttons.copy })).toBeNull();
  });
});

describe('the first read of the view gets no answer (ruling 8)', () => {
  const SENTENCE = 'The drafts could not be loaded, because no answer came back. Press Try again.';

  async function unanswered() {
    const view = viewOf('steps_decided');
    const api = startApp();
    api.jobs.push(view.job_id);
    api.views[view.job_id] = view;
    const answer = api.onGetReview;
    let fail = true;
    api.onGetReview = (jobId) => (fail ? 'network' : answer(jobId));
    await generate('BED-1');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(SENTENCE));
    return { api, view, mend: () => { fail = false; } };
  }

  it('its own sentence and one control; nothing is read again by itself', async () => {
    const { api } = await unanswered();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
    expect(document.body.textContent).not.toContain('The screen shows what is recorded');
    await new Promise((r) => setTimeout(r, 250));
    expect(api.gets()).toHaveLength(1);
    expect(api.posts()).toHaveLength(0);
  });

  it('"Try again" sends ONE GET of the view and nothing else, and the review opens', async () => {
    const { api, view, mend } = await unanswered();
    const before = api.calls.length;
    mend();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByRole('tablist');
    await settle();
    const since = api.calls.slice(before);
    expect(since.map((c) => `${c.method} ${c.path}`)).toEqual([`GET /generations/${view.job_id}/review`]);
    expect(api.posts()).toHaveLength(0);
    expect(since[0].rawBody).toBeNull();
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  });

  it('pressed twice before the answer, it still reads once', async () => {
    const { api, mend } = await unanswered();
    mend();
    const again = screen.getByRole('button', { name: 'Try again' });
    fireEvent.click(again);
    fireEvent.click(again);
    await screen.findByRole('tablist');
    await settle();
    expect(api.gets()).toHaveLength(2);
  });

  it('if there is still no answer the sentence and the control come back, after one more GET', async () => {
    const { api } = await unanswered();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(api.gets()).toHaveLength(2));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(SENTENCE));
    await new Promise((r) => setTimeout(r, 250));
    expect(api.gets()).toHaveLength(2);
    expect(api.posts()).toHaveLength(0);
  });

  it('a read the server failed can be tried again the same way; a read it refused cannot', async () => {
    const view = viewOf('steps_decided');
    const api = startApp();
    api.jobs.push(view.job_id);
    api.onGetReview = () => ({ status: 500, body: { ok: false, error: 'lookup_failed' } });
    await generate('BED-1');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(
      'The drafts could not be loaded because the server failed. Press Try again. If it keeps happening, start a new generation.'));
    expect(screen.getByRole('alert').textContent).not.toContain('The screen shows what is recorded');
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
    cleanup();
    const other = startApp();
    other.jobs.push(view.job_id);
    other.onGetReview = () => ({ status: 409, body: fixtures.refusals.rerender_mismatch });
    await generate('BED-1');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(CLOSED));
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  });

  it('after a refused decision, a refresh that gets no answer offers the same control and never the POST again', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    fireEvent.click(tick(own('part_a'), M.screen.attest_document));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.stale });
    api.onGetReview = () => 'network';
    fireEvent.click(button(own('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(SENTENCE));
    api.onGetReview = () => ({ status: 200, body: view });
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByRole('tablist');
    await settle();
    expect(api.posts()).toHaveLength(1);
    expect(api.gets()).toHaveLength(3);
  });
});

describe('a refusal that leaves the editor open', () => {
  it('required_block_missing names the block, and "Start this edit again" resets the editor', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    await editDocument('part_a', (t) => t.replace('\nMEDICATIONS:\n', '\nMEDICINES:\n'));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.required_block_missing });
    fireEvent.click(button(panel('part_a'), M.buttons.confirm_document));
    await waitFor(() => expect(within(panel('part_a')).getByRole('alert').textContent).toBe(
      'The "MEDICATIONS:" box is missing or changed. Put it back exactly as it was, or press "Start this edit again". '
      + 'To change a medicine, use the medicines list.'));
    expect(editor('part_a').value).toContain('MEDICINES:');
    expect(panel('part_a').textContent).toContain(M.screen.restart_note);
    fireEvent.click(button(panel('part_a'), 'Start this edit again'));
    expect(editor('part_a').value).toBe(view.units.part_a.text);
    expect(api.posts()).toHaveLength(1);
    expect(api.gets()).toHaveLength(1);
  });

  it('the editor says what cannot be changed, naming each block as the document prints it', async () => {
    const view = viewOf('steps_decided');
    await openReview(view);
    for (const doc of DOCS) {
      await openTab(TITLES[doc]);
      fireEvent.click(button(own(doc), M.buttons.edit_document));
      expect(panel(doc).textContent).toContain(M.screen.editor_note);
      const items = Array.from(panel(doc).querySelectorAll('.required-blocks li'), (li) => li.textContent as string);
      expect(items).toHaveLength(view.units[doc].required_blocks.length);
      for (const item of items) {
        expect(item.startsWith('the ')).toBe(true);
        const printed = (/"([^"]+?)…?"/.exec(item) as RegExpExecArray)[1];
        expect(view.units[doc].text.split('\n').some((line) => line.startsWith(printed))).toBe(true);
      }
    }
    expect(Array.from(panel('part_c').querySelectorAll('.required-blocks li'), (li) => li.textContent)).toEqual([
      'the "FOR TRANSLATION" header', 'the "Your medicines" box',
      'the standard seek-help line ("If you have been given a number to call…")', 'the "Advice and getting help" section',
    ]);
  });

  it('PART C\'s editor starts below the draft banner', async () => {
    const view = viewOf('steps_decided');
    await openReview(view);
    await openTab(TITLES.part_c);
    expect(panel('part_c').textContent).toContain('DRAFT FOR CLINICIAN REVIEW');
    fireEvent.click(button(panel('part_c'), M.buttons.edit_document));
    expect(editor('part_c').value).not.toContain('DRAFT FOR CLINICIAN REVIEW');
    expect(editor('part_c').value.startsWith('Your discharge information')).toBe(true);
  });

  it('marks_unresolved on Confirm medicines names the medicines from the screen', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.marks_unresolved });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(within(medicines()).getByRole('alert').textContent).toBe(
      '3 entries are still marked: ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Confirm, change or remove each one.'));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5A, action: 'accept' });
    expect(api.gets()).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------------------------

describe('the medicines list', () => {
  it('every marked entry carries the marked sentence, its reasons and a tick of its own', async () => {
    const view = viewOf('fresh');
    await openReview(view);
    const entries = Array.from(medicines().querySelectorAll('.entry'));
    expect(entries).toHaveLength(4);
    const texts = entries.map((e) => e.textContent as string);
    expect(texts[0]).not.toContain(M.medicines.marked_entry);
    for (const i of [1, 2, 3]) {
      expect(texts[i]).toContain('This entry is marked. Check it against the notes, then confirm, change or remove it.');
      expect(within(entries[i] as HTMLElement).getByRole('checkbox', { name: M.medicines.confirm_tick })).toBeTruthy();
    }
    expect(texts[1]).toContain(M.medicines.marks.notes_disagree);
    expect(texts[2]).toContain(M.medicines.marks.inferred);
  });

  it('T2: a fail-safe mark shows its reason and not the unverified sentence; with no reason it is the other way', async () => {
    const view = viewOf('fresh');
    expect(view.units[UNIT_5A].entries[3]).toMatchObject({ marks: ['unverified'], failsafe_reasons: ['documented_cite_not_naming_drug'] });
    await openReview(view);
    const withReason = medicines().querySelectorAll('.entry')[3].textContent as string;
    expect(withReason).toContain('no verified discharge quote names it. This check does not recognise abbreviations or brand names (such as "Pred").');
    expect(withReason).not.toContain(M.medicines.marks.unverified);

    const plain = viewOf('fresh');
    plain.units[UNIT_5A].entries[3].failsafe_reasons = [];
    cleanup();
    await openReview(plain);
    const without = medicines().querySelectorAll('.entry')[3].textContent as string;
    expect(without).toContain('The source for this entry could not be verified against the notes.');
    expect(without).not.toContain('abbreviations or brand names');
  });

  it('checks are shown on an unmarked entry, and citations as the draft\'s own', async () => {
    const view = viewOf('fresh');
    view.units[UNIT_5A].entries[0].checks = ['duplicate_drug', 'missing_dh_cite'];
    await openReview(view);
    const first = medicines().querySelectorAll('.entry')[0].textContent as string;
    expect(first).toContain(M.medicines.checks.duplicate_drug);
    expect(first).toContain(M.medicines.checks.missing_dh_cite);
    expect(first).toContain('Discharge medicines, notes line L005: "amoxicillin 500mg TDS 5/7"');
    expect(medicines().querySelectorAll('.entry')[1].textContent).toContain('Drug history, notes line L004: "ramipril 5mg OD"');
    expect(medicines().textContent).toContain('What the draft cited from the notes');
    expect(medicines().textContent).toContain(M.medicines.cites_note);
  });

  // Decision 65, ruling 3 (22 Dec 2026): "more than once" describes the list as it now stands, not values that are no
  // longer there, so ruling 11 does not cover it. Until then this test held it to be hidden on the changed entry.
  it('ruling 11: a confirmed entry keeps why it was marked, under "Confirmed by you"; a changed or added one does not', async () => {
    const view = viewOf('medicines_edited');
    const entries = view.units[UNIT_5A].entries;
    expect(entries.map((e) => e.clinician)).toEqual(['edited', 'confirmed', 'confirmed', 'confirmed', 'added']);
    expect(entries[3].failsafe_reasons).toEqual(['documented_cite_not_naming_drug']);
    entries[0].checks = ['duplicate_drug', 'missing_dh_cite'];   // on the entry the clinician changed
    entries[0].failsafe_reasons = ['change_previous_missing'];
    entries[3].checks = ['missing_discharge_cite'];         // on an entry the clinician confirmed
    entries[4].checks = ['missing_dh_cite'];                // on the entry the clinician added
    await openReview(view);
    const text = Array.from(medicines().querySelectorAll('.entry'), (e) => e.textContent as string);
    expect(text[3]).toContain('Confirmed by you');
    expect(text[3]).toContain(M.medicines.failsafe.documented_cite_not_naming_drug);
    expect(text[3]).toContain(M.medicines.checks.missing_discharge_cite);
    expect(text[3]).not.toContain(M.medicines.marked_entry);           // it is no longer marked
    expect(text[3]).not.toContain(M.medicines.marks.unverified);
    expect(text[0]).toContain('Changed by you');
    expect(text[0]).toContain(M.medicines.checks.duplicate_drug);
    expect(text[0]).not.toContain(M.medicines.checks.missing_dh_cite);
    expect(text[0]).not.toContain(M.medicines.failsafe.change_previous_missing);
    expect(text[4]).toContain('Added by you');
    expect(text[4]).not.toContain(M.medicines.checks.missing_dh_cite);
  });

  it('a citation with no quote kept, and an entry with none', async () => {
    const view = viewOf('fresh');
    view.units[UNIT_5A].entries[0].cites = [{ role: 'discharge', lines: ['L005'], quote: null, quote_state: 'not_kept' }];
    view.units[UNIT_5A].entries[1].cites = [];
    view.units[UNIT_5A].entries[1].cites_omitted = 0;
    await openReview(view);
    expect(medicines().querySelectorAll('.entry')[0].textContent).toContain('Discharge medicines, notes line L005 (no quote kept)');
    expect(medicines().querySelectorAll('.entry')[1].textContent).toContain(M.medicines.cites_none);
  });

  it('ticking each marked entry sends ONE edit: the whole list, each marked entry confirmed', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'steps_decided') });
    for (const box of within(medicines()).getAllByRole('checkbox', { name: M.medicines.confirm_tick })) fireEvent.click(box);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const body = api.posts()[0].body as { unit: string; action: string; edit: { discharge_status: string; entries: Record<string, unknown>[] } };
    expect(body.unit).toBe(UNIT_5A);
    expect(body.action).toBe('edit');
    expect(body.edit.discharge_status).toBe('listed');
    expect(body.edit.entries.map((e) => [e.entry_id, e.drug, e.confirmed])).toEqual([
      ['reconciliation.0', 'amoxicillin', false], ['reconciliation.1', 'ramipril', true],
      ['reconciliation.2', 'zyxoprine', true], ['reconciliation.3', 'paracetamol', true],
    ]);
    expect(body.edit.entries[1]).toEqual({
      entry_id: 'reconciliation.1', tag: 'decreased', drug: 'ramipril', dose: '2.5mg', route: null, frequency: 'OD',
      previous_dose: '5mg', previous_frequency: null, confirmed: true,
    });
  });

  it('Edit: change a dose, the status and add an entry; remove one and put it back', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'medicines_edited') });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    expect(medicines().textContent).toContain('Up to 120 characters in each box. No tabs, square brackets or braces, and none of the wording this system adds to flag something for you.');   // S4, 13 Dec 2026
    const first = medicines().querySelectorAll('.entry')[0] as HTMLElement;
    fireEvent.change(within(first).getByLabelText('Dose'), { target: { value: '250mg' } });
    fireEvent.click(button(first, 'Remove entry'));
    expect(medicines().textContent).toContain('Marked for removal. Confirm medicines to update the list, then check all three documents for other mentions. If the medicine was stopped, put it back and set Change to Stopped so the GP is told.');
    fireEvent.click(button(medicines(), 'Put back'));
    fireEvent.click(button(medicines(), 'Add entry'));
    const added = medicines().querySelectorAll('.entry')[4] as HTMLElement;
    fireEvent.change(within(added).getByLabelText('Medicine'), { target: { value: 'quvalimab' } });
    fireEvent.change(within(added).getByLabelText('Change'), { target: { value: 'stopped' } });
    expect(within(medicines()).getAllByRole('option', { name: 'See separate list' }).length).toBe(1);
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const edit = (api.posts()[0].body as { edit: { entries: Record<string, unknown>[] } }).edit;
    expect(edit.entries).toHaveLength(5);
    expect(edit.entries[0]).toMatchObject({ entry_id: 'reconciliation.0', dose: '250mg' });
    expect(edit.entries[4]).toEqual({
      entry_id: null, tag: 'stopped', drug: 'quvalimab', dose: null, route: null, frequency: null,
      previous_dose: null, previous_frequency: null,
    });
  });

  it('a removed entry is left out of the edit', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'medicines_edited') });
    fireEvent.click(button(medicines(), M.buttons.edit_medicines));
    fireEvent.click(button(medicines().querySelectorAll('.entry')[3] as HTMLElement, 'Remove entry'));
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    const edit = (api.posts()[0].body as { edit: { entries: { entry_id: string }[] } }).edit;
    expect(edit.entries.map((e) => e.entry_id)).toEqual(['reconciliation.0', 'reconciliation.1', 'reconciliation.2']);
  });

  it('confirming again with nothing changed is an accept, not an edit', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'steps_decided') });
    fireEvent.click(tick(medicines(), M.screen.attest_medicines));
    fireEvent.click(button(medicines(), M.buttons.confirm_medicines));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toEqual({
      unit: UNIT_5A, action: 'accept', review_rev: view.review_rev, base_sha256: view.units[UNIT_5A].sha256,
      contract: M.rules.contract,
    });
    expect(medicines().textContent).toContain('Confirmed by you');
  });

  it('the four status choices and the seven tags are the approved words', () => {
    expect(M.medicines.status).toEqual({
      listed: 'Listed below', none_required: 'None required', not_documented: 'Not documented',
      referenced_not_listed: 'See separate list',
    });
    expect(Object.values(M.medicines.tags)).toEqual(['New', 'Continued', 'Increased', 'Decreased', 'Changed', 'Stopped', 'Withheld']);
  });
});

describe('the safety-net advice', () => {
  it('the pinned line is shown and cannot be edited; the editor says the advice is not checked', async () => {
    const view = viewOf('fresh');
    await openReview(view);
    expect(advice().textContent).toContain(view.units[UNIT_5B].pinned_line as string);
    expect(advice().textContent).toContain('This line is fixed and is always included.');
    expect(advice().textContent).not.toContain(M.advice.unchecked);
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    const box = within(advice()).getByLabelText('Advice for this patient') as HTMLTextAreaElement;
    expect(box.value).toBe(view.units[UNIT_5B].advice_text);
    expect(box.value).not.toContain('If you have been given a number to call');
    expect(advice().textContent).toContain('Advice you type here is not checked against the notes. It is your advice to this patient.');
    expect(advice().textContent).toContain('No line may look like a heading: words in capitals followed by a colon or standing alone on a line, or a line that starts "Safety net" or "Patient advice".');
    expect(advice().textContent).toContain('Up to 4,000 characters.');
  });

  it('Confirm advice with no change is an accept; with a change it is an edit of the advice only', async () => {
    const view = viewOf('fresh');
    const api = await openReview(view);
    api.onPostReview = () => {
      const next = later(view, 'fresh');          // as the server does: every recorded decision is a new revision
      next.review_rev = api.posts().length;
      next.units[UNIT_5B].state = { action: 'accepted_unchanged', seq: api.posts().length };
      return { status: 201, body: next };
    };
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'accept' });
    expect(api.posts()[0].body).not.toHaveProperty('edit');
    await waitFor(() => expect(advice().textContent).toContain('Confirmed'));
    expect(tick(advice(), M.screen.attest_advice).checked).toBe(false);

    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText('Advice for this patient'), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(2));
    expect(api.posts()[1].body).toMatchObject({ unit: UNIT_5B, action: 'edit', edit: { advice: 'Come back if you feel worse.' } });
  });

  it('advice_not_readable keeps the editor and gives both conditions', async () => {
    const api = await openReview(viewOf('fresh'));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals.advice_not_readable });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    const typed = 'Return if worse.\nFOLLOW UP: see the GP in 2 days.';
    fireEvent.change(within(advice()).getByLabelText('Advice for this patient'), { target: { value: typed } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(within(advice()).getByRole('alert').textContent).toContain('one of its lines reads as a heading'));
    expect(within(advice()).getByRole('alert').textContent).toContain('"Safety net", "Patient advice", "Parent advice", "Carer advice" or "Author:"');
    expect((within(advice()).getByLabelText('Advice for this patient') as HTMLTextAreaElement).value).toBe(typed);
  });

  it('with no advice from the notes the screen says only the standard line will be shown', async () => {
    const view = viewOf('fresh');
    view.units[UNIT_5B].advice_text = '';
    await openReview(view);
    expect(advice().textContent).toContain(M.advice.empty);
  });
});

// ---------------------------------------------------------------------------------------------

describe('before a step change that drops a hand-edited document (carried 5)', () => {
  async function changeAdvice() {
    const view = viewOf('before_step_edit');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'after_step_edit') });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText('Advice for this patient'), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    return { api, view };
  }

  it('the dialog names the document and the lines that will be lost, and nothing is sent yet', async () => {
    const { api } = await changeAdvice();
    const dialog = screen.getByRole('alertdialog');
    expect(dialog.textContent).toContain('This change will remove your decision on the GP letter. These edits will be lost:');
    expect(Array.from(dialog.querySelectorAll('ins'), (el) => el.textContent)).toEqual(['Right lower lobe pneumonia, improving on treatment.']);
    expect(Array.from(dialog.querySelectorAll('del'), (el) => el.textContent)).toEqual(['Right lower lobe pneumonia.']);
    expect(dialog.textContent).toContain('You will need to make them again.');
    expect(dialog.textContent).toContain('Any other document whose text changes will need to be decided again.');
    await settle();
    expect(api.posts()).toHaveLength(0);
  });

  it('"Cancel the change and keep my edits" sends nothing and keeps what was typed', async () => {
    const { api } = await changeAdvice();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel the change and keep my edits' }));
    await settle();
    expect(api.posts()).toHaveLength(0);
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect((within(advice()).getByLabelText('Advice for this patient') as HTMLTextAreaElement).value).toBe('Come back if you feel worse.');
  });

  it('"Make the change and lose these edits" sends it once; each document that lost its decision says so', async () => {
    const { api } = await changeAdvice();
    fireEvent.click(screen.getByRole('button', { name: 'Make the change and lose these edits' }));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: UNIT_5B, action: 'edit' });
    const reset = 'The medicines or advice changed after you confirmed this document. Read it again and confirm it again.';
    await waitFor(() => expect(panel('part_a').textContent).toContain(reset));
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).toContain(reset);
    await openTab(TITLES.part_c);
    expect(panel('part_c').textContent).not.toContain(reset);           // it had no decision to lose
    expect(api.posts()).toHaveLength(1);
  });

  it('a step decision that changes no content is sent without the dialog', async () => {
    const view = viewOf('before_step_edit');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'before_step_edit') });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('with no hand-edited document there is no dialog', async () => {
    const view = viewOf('one_document_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'after_step_edit') });
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText('Advice for this patient'), { target: { value: 'Come back if you feel worse.' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });
});

describe('the sentence before the decision that flips the row (correction G, W8)', () => {
  const G = 'This is the last document to decide. After this, nothing can be changed. A correction will need a new generation.';

  it('with another document standing, it is shown for every action, and a Reject is the one that flips', async () => {
    const view = viewOf('two_documents_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: later(view, 'finalised_mixed') });
    expect(panel('part_a').textContent).not.toContain(G);        // a document that is already decided
    await openTab(TITLES.part_c);
    const controls = panel('part_c').querySelector('.controls') as HTMLElement;
    const sentences = Array.from(controls.querySelectorAll('.last-decision'));
    expect(sentences.map((p) => p.textContent)).toEqual([G]);
    expect(sentences[0].parentElement).toBe(controls);            // above ALL the controls, the Reject included
    expect(sentences[0].compareDocumentPosition(button(controls, M.buttons.reject)) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(button(controls, M.buttons.reject));
    await waitFor(() => expect(document.body.textContent).toContain(M.screen.complete));
    expect(api.posts()[0].body).toMatchObject({ unit: 'part_c', action: 'reject' });
  });

  it('with both others rejected, only a Confirm flips the row, and the sentence sits with Confirm', async () => {
    await openReview(viewOf('two_rejected'));
    await openTab(TITLES.part_c);
    const controls = panel('part_c').querySelector('.controls') as HTMLElement;
    const sentences = Array.from(controls.querySelectorAll('.last-decision'));
    expect(sentences.map((p) => p.textContent)).toEqual([G]);
    expect(sentences[0].parentElement?.className).toBe('confirm-group');
  });

  it.each([['steps_decided', 'part_a'], ['steps_decided', 'part_c'], ['one_document_decided', 'part_b'],
    ['one_document_decided', 'part_c']] as const)('%s, %s: not the last decision, no sentence', async (name, doc) => {
    await openReview(viewOf(name));
    await openTab(TITLES[doc]);
    expect(panel(doc).textContent).not.toContain(G);
  });

  it('all three rejected: nothing is released, and the screen says what can be done', async () => {
    await openReview(viewOf('all_rejected'));
    expect(document.body.textContent).toContain('All three documents are rejected. Nothing is released. You can change a decision, or write the documents by hand.');
    expect(panel('part_a').querySelector('.confirm-group .last-decision')?.textContent).toBe(G);
  });
});

describe('order: the step units first', () => {
  it('before both are decided the documents have no decision controls', async () => {
    await openReview(viewOf('fresh'));
    expect(document.body.textContent).toContain('Confirm or correct the medicines list and the safety-net advice first. The three documents open after that.');
    for (const doc of DOCS) {
      await openTab(TITLES[doc]);
      expect(within(panel(doc)).queryByRole('button', { name: M.buttons.confirm_document })).toBeNull();
    }
  });

  it('a rejected step does not open the documents, and the screen says how to go on', async () => {
    await openReview(viewOf('step_rejected'));
    expect(document.body.textContent).toContain('The medicines list was rejected, so the documents cannot be decided. Correct it with Edit medicines, or start a new generation.');
    expect(document.body.textContent).not.toContain(M.screen.steps_first);
    expect(screen.queryByRole('button', { name: M.buttons.confirm_document })).toBeNull();
    expect(medicines().textContent).toContain('Rejected');
  });

  it('the same for the advice', async () => {
    const view = viewOf('fresh');
    view.units[UNIT_5B].state = { action: 'rejected', seq: 1 };
    await openReview(view);
    expect(document.body.textContent).toContain('The safety-net advice was rejected, so the documents cannot be decided. Correct it with Edit advice, or start a new generation.');
  });

  it('PART C under "not documented": the way through is the medicines list, and it cannot be confirmed or edited', async () => {
    const view = viewOf('part_c_blocked');
    FakeApiOf.current = await openReview(view);
    await openTab(TITLES.part_c);
    expect(panel('part_c').textContent).toContain(M.screen.part_c_blocked);
    expect(M.screen.part_c_blocked).toContain('Find out what the discharge medicines are and record them in the medicines list, or record that none are required if that is the case.');
    expect(button(panel('part_c'), M.buttons.confirm_document).disabled).toBe(true);
    expect(button(panel('part_c'), M.buttons.edit_document).disabled).toBe(true);
    expect(tick(panel('part_c'), M.screen.attest_document).disabled).toBe(true);
    expect(button(panel('part_c'), M.buttons.reject).disabled).toBe(false);
    const api = FakeApiOf.current;
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.unit_order });
    fireEvent.click(button(panel('part_c'), M.buttons.confirm_document));          // disabled: nothing is sent
    fireEvent.click(button(panel('part_c'), M.buttons.edit_document));
    expect(within(panel('part_c')).queryByRole('textbox')).toBeNull();
    expect(api.posts()).toHaveLength(0);
    fireEvent.click(button(panel('part_c'), M.buttons.reject));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].body).toMatchObject({ unit: 'part_c', action: 'reject' });
    await openTab(TITLES.part_b);
    expect(panel('part_b').textContent).not.toContain(M.screen.part_c_blocked);
    expect(button(panel('part_b'), M.buttons.edit_document).disabled).toBe(false);
  });

  it('"see separate list" blocks PART C too, and "listed" does not', async () => {
    const view = viewOf('steps_decided');
    view.units[UNIT_5A].discharge_status = 'referenced_not_listed';
    await openReview(view);
    await openTab(TITLES.part_c);
    expect(panel('part_c').textContent).toContain(M.screen.part_c_blocked);
    expect(button(panel('part_c'), M.buttons.confirm_document).disabled).toBe(true);
    expect(button(panel('part_c'), M.buttons.edit_document).disabled).toBe(true);
    expect(button(panel('part_c'), M.buttons.reject).disabled).toBe(false);
    cleanup();
    await openReview(viewOf('steps_decided'));
    await openTab(TITLES.part_c);
    expect(panel('part_c').textContent).not.toContain(M.screen.part_c_blocked);
  });
});

// ---------------------------------------------------------------------------------------------

describe('review warnings (ruling a3)', () => {
  it('the fixture\'s own warning is shown where PART C\'s banner counts it', async () => {
    const view = viewOf('fresh');
    expect(view.warnings.filter((w) => w.part === 'C')).toHaveLength(1);
    expect(view.units.part_c.text).toContain('1 review warning.');
    await openReview(view);
    await openTab(TITLES.part_c);
    const box = within(panel('part_c')).getByLabelText('review warnings');
    expect(box.textContent).toContain('Review warnings for this document: 1');
    expect(box.textContent).toContain('Checks may miss problems. They refer to the draft and its sentence numbers. Check your edits separately.');
    expect(box.querySelectorAll('li')).toHaveLength(1);
  });

  it('every kind, on the document it belongs to, under the heading the document prints', async () => {
    const view = viewOf('fresh');
    const kinds = Object.keys(M.warnings.kinds);
    view.warnings = [
      { part: 'A', heading: 'treatment', kind: 'unit_added', sentence: 2 },
      { part: 'A', heading: 'follow_up', kind: 'dose_outside_box', sentence: 1 },
      { part: 'B', heading: 'admission_summary', kind: 'drug_not_in_cited_facts', sentence: 3 },
      { part: 'C', heading: 'what_we_did', kind: 'cause_added', sentence: 1 },
      { part: 'C', heading: 'what_we_did', kind: 'certainty_added', sentence: 2 },
      { part: 'C', heading: 'next_steps', kind: 'qualifier_dropped', sentence: null },
      { part: 'C', heading: 'what_we_did', kind: 'test_term_added', sentence: 1 },
      { part: 'C', heading: 'why_in_hospital', kind: 'diagnosis_unreached', sentence: null },
    ];
    expect(new Set(view.warnings.map((w) => w.kind))).toEqual(new Set(kinds));
    await openReview(view);
    const rows = (doc: DocKey) => Array.from(within(panel(doc)).getByLabelText('review warnings').querySelectorAll('li'), (li) => li.textContent);
    expect(rows('part_a')).toEqual([
      `TREATMENT:, sentence 2: ${M.warnings.kinds.unit_added}`,
      `FOLLOW UP:, sentence 1: ${M.warnings.kinds.dose_outside_box}`,
    ]);
    await openTab(TITLES.part_b);
    expect(rows('part_b')).toEqual([`ADMISSION SUMMARY:, sentence 3: ${M.warnings.kinds.drug_not_in_cited_facts}`]);
    await openTab(TITLES.part_c);
    expect(rows('part_c')).toEqual([
      `What we did, sentence 1: ${M.warnings.kinds.cause_added}`,
      `What we did, sentence 2: ${M.warnings.kinds.certainty_added}`,
      `What happens next: ${M.warnings.kinds.qualifier_dropped}`,
      `What we did, sentence 1: ${M.warnings.kinds.test_term_added}`,
      `Why you were in hospital: ${M.warnings.kinds.diagnosis_unreached}`,
    ]);
    expect(M.warnings.kinds.diagnosis_unreached).toBe('A diagnosis in the discharge summary is not in the patient version. Check that the patient version tells the patient why they were in hospital.');
  });

  it('with no warning the screen still says these are checks', async () => {
    const view = viewOf('fresh');
    view.warnings = [];
    await openReview(view);
    const box = within(panel('part_a')).getByLabelText('review warnings');
    expect(box.textContent).toBe('No review warnings for this document. ' + M.warnings.caveat);
  });
});

// ---------------------------------------------------------------------------------------------

describe('editor state belongs to one generation (ruling a5, HAZ-15)', () => {
  async function two() {
    const one = viewOf('steps_decided');
    const other = viewOf('one_document_decided');
    expect(other.job_id).not.toBe(one.job_id);
    const api = startApp();
    api.queue(one);
    api.queue(other);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    await editDocument('part_b', (t) => t.replace('Dear Colleague,', 'Dear Colleague, UNSENT-FOR-ONE'));
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    await screen.findByRole('tablist');
    return { api, one, other };
  }

  it('the second generation shows none of the first one\'s unsent text, open editor or tick', async () => {
    await two();
    expect(document.body.textContent).not.toContain('Patient label: LABEL-ONE-AA');
    for (const doc of DOCS) {
      await openTab(TITLES[doc]);
      expect(panel(doc).innerHTML).not.toContain('UNSENT-FOR-ONE');
      expect(within(panel(doc)).queryByRole('textbox')).toBeNull();
      expect(tick(panel(doc), M.screen.attest_document).checked).toBe(false);
    }
  });

  it('a decision on the second generation goes to its own id and carries nothing of the first', async () => {
    const { api, one, other } = await two();
    api.onPostReview = () => ({ status: 201, body: later(other, 'two_documents_decided') });
    await openTab(TITLES.part_b);
    fireEvent.click(button(panel('part_b'), M.buttons.edit_document));
    expect(editor('part_b').value).toBe(other.units.part_b.text);
    fireEvent.click(tick(panel('part_b'), M.screen.attest_document));
    fireEvent.click(button(panel('part_b'), M.buttons.confirm_document));
    await waitFor(() => expect(api.posts()).toHaveLength(1));
    expect(api.posts()[0].path).toBe(`/generations/${other.job_id}/review`);
    expect(api.posts()[0].path).not.toContain(one.job_id);
    expect(api.posts()[0].rawBody).not.toContain('UNSENT-FOR-ONE');
    expect((api.posts()[0].body as { base_sha256: string }).base_sha256).toBe(other.units.part_b.sha256);
  });

  it('going back to the first generation shows its own unsent edit, with the tick cleared', async () => {
    await two();
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    await openTab(TITLES.part_b);
    expect(editor('part_b').value).toContain('UNSENT-FOR-ONE');
    expect(tick(panel('part_b'), M.screen.attest_document).checked).toBe(false);
  });

  it('the hash check runs for each generation before its view is read', async () => {
    const { api, one, other } = await two();
    for (const job of [one.job_id, other.job_id]) {
      const paths = api.calls.map((c) => `${c.method} ${c.path}`);
      const status = paths.indexOf(`GET /generations/${job}`);
      const review = paths.indexOf(`GET /generations/${job}/review`);
      expect(status).toBeGreaterThanOrEqual(0);
      expect(review).toBeGreaterThan(status);
    }
  });

  // The class: anything one generation's panel holds (its hash-check result, a refusal's
  // message, an open dialog, a request about to be sent) carried to another generation when
  // the clinician switches STRAIGHT from one to the other in the list. The panel is keyed
  // by job id, so a switch builds a new one.
  it('a straight switch runs the hash check again: the other generation is not shown on the first one\'s result', async () => {
    const { api, one, other } = await two();
    const readsOfOne = () => api.calls.filter((c) => c.path === `/generations/${one.job_id}/review`).length;
    expect(readsOfOne()).toBe(1);
    api.onStatus = (jobId) => ({
      status: 200, body: { ok: true, job_id: jobId, status: 'complete', input_sha256: jobId === one.job_id ? 'f'.repeat(64) : NOTES_SHA },
    });
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));          // from TWO straight to ONE
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(M.screen.hash_mismatch));
    await settle();
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(readsOfOne()).toBe(1);                                                // its view was not read again
    expect(other.job_id).not.toBe(one.job_id);
  });

  it('a straight switch drops the other generation\'s refusal message', async () => {
    const { api } = await two();
    api.onPostReview = () => ({ status: 409, body: fixtures.refusals.unit_order });
    await openTab(TITLES.part_b);
    fireEvent.click(button(panel('part_b'), M.buttons.reject));
    await waitFor(() => expect(within(panel('part_b')).getByRole('alert').textContent).toBe(M.review.by_status['409'].unit_order.text));
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    for (const doc of DOCS) {
      await openTab(TITLES[doc]);
      expect(document.body.textContent).not.toContain(M.review.by_status['409'].unit_order.text);
    }
  });

  it('a straight switch closes an open lost-edits dialog: its change can never be sent to another generation', async () => {
    const first = viewOf('steps_decided');
    const second = viewOf('before_step_edit');
    const api = startApp();
    api.queue(first);
    api.queue(second);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    await screen.findByRole('tablist');
    fireEvent.click(button(advice(), M.buttons.edit_advice));
    fireEvent.change(within(advice()).getByLabelText('Advice for this patient'), { target: { value: 'ADVICE-FOR-TWO-ONLY' } });
    fireEvent.click(tick(advice(), M.screen.attest_advice));
    fireEvent.click(button(advice(), M.buttons.confirm_advice));
    expect(screen.getByRole('alertdialog')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));          // from TWO straight to ONE
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    await screen.findByRole('tablist');
    expect(screen.queryByRole('alertdialog')).toBeNull();
    expect(screen.queryByRole('button', { name: M.buttons.lost_go })).toBeNull();
    expect(document.body.innerHTML).not.toContain('ADVICE-FOR-TWO-ONLY');
    await settle();
    expect(api.posts()).toHaveLength(0);
  });

  it('a second generation whose hash does not match is not shown and its view is never read', async () => {
    const one = viewOf('steps_decided');
    const other = viewOf('one_document_decided');
    const api = startApp();
    api.queue(one);
    api.queue(other);
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    api.onStatus = (jobId) => ({
      status: 200, body: { ok: true, job_id: jobId, status: 'complete', input_sha256: jobId === other.job_id ? 'f'.repeat(64) : NOTES_SHA },
    });
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(M.screen.hash_mismatch));
    expect(api.calls.some((c) => c.path === `/generations/${other.job_id}/review`)).toBe(false);
    expect(screen.queryByRole('tablist')).toBeNull();
  });
});

// ---------------------------------------------------------------------------------------------

describe('the flags (HAZ-15)', () => {
  const COMPLETED = Date.parse('2026-12-04T10:01:00+00:00');

  it.each([[59 * 60_000 + 59_000, false], [60 * 60_000, true], [125 * 60_000, true]])(
    'at %i ms after completion the stale flag is shown: %s', async (after, shown) => {
      vi.useFakeTimers({ toFake: ['Date'] });
      vi.setSystemTime(COMPLETED + after);
      try {
        const view = viewOf('fresh');
        expect(Date.parse(view.completed_at as string)).toBe(COMPLETED);
        await openReview(view, 'BED-9-KK');
        const flag = fmt(M.screen.stale_flag, { age: after >= 120 * 60_000 ? '2 hours 5 minutes' : '1 hour', label: 'BED-9-KK' });
        expect(document.body.textContent?.includes(flag)).toBe(shown);
        if (!shown) expect(document.body.textContent).not.toContain('These drafts were generated');
      } finally {
        vi.useRealTimers();
      }
    });

  it('the stale flag, word for word', () => {
    expect(fmt(M.screen.stale_flag, { age: '1 hour', label: 'BED 4' }))
      .toBe('These drafts were generated 1 hour ago for: BED 4. Check they are for the patient you are working on now.');
    expect(M.limits.stale_minutes).toBe(60);
  });

  it('a newer generation in this tab flags the older one, not the newer', async () => {
    let clock = Date.parse('2026-12-04T10:05:00+00:00');
    vi.spyOn(Date, 'now').mockImplementation(() => clock);
    const api = startApp();
    api.queue(viewOf('steps_decided'));
    api.queue(viewOf('one_document_decided'));
    await generate('LABEL-ONE-AA');
    await screen.findByRole('tablist');
    expect(document.body.textContent).not.toContain('A newer generation was started');
    clock += 3 * 60_000;
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    await generate('LABEL-TWO-BB');
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-TWO-BB'));
    expect(document.body.textContent).not.toContain('A newer generation was started');
    fireEvent.click(screen.getByRole('button', { name: /LABEL-ONE-AA/ }));
    await waitFor(() => expect(document.body.textContent).toContain('Patient label: LABEL-ONE-AA'));
    const flag = screen.getAllByRole('alert').map((a) => a.textContent).find((t) => t?.startsWith('A newer generation'));
    expect(flag).toMatch(/^A newer generation was started in this browser at \d\d:\d\d\. Check which patient this one is for\.$/);
    expect(flag).not.toContain('LABEL');                      // the label would have to cross tabs
  });

  it('a generation started in another tab flags this one; what crosses tabs is a job id and a time', async () => {
    await openReview(viewOf('steps_decided'), 'LABEL-SENTINEL-77');
    expect(document.body.textContent).not.toContain('A newer generation was started');
    const otherTab = new FakeBroadcastChannel('discharge-generations');
    otherTab.postMessage({ job_id: '01HZZZAAAAAAAAAAAAAAAAAA99', started_at: Date.now() + 60_000 });
    await waitFor(() => expect(document.body.textContent).toContain('A newer generation was started in this browser at'));
    const mine = FakeBroadcastChannel.sent[0];
    expect(FakeBroadcastChannel.sent).toHaveLength(2);
    expect(mine.channel).toBe('discharge-generations');
    expect(Object.keys(mine.data as object).sort()).toEqual(['job_id', 'started_at']);
    expect((mine.data as { job_id: string }).job_id).toBe(viewOf('steps_decided').job_id);
    expect(typeof (mine.data as { started_at: unknown }).started_at).toBe('number');
    expect(JSON.stringify(FakeBroadcastChannel.sent)).not.toContain('LABEL-SENTINEL-77');
  });

  it('a malformed message from another tab is ignored', async () => {
    await openReview(viewOf('steps_decided'));
    const otherTab = new FakeBroadcastChannel('discharge-generations');
    for (const bad of [null, 'x', { job_id: 'short', started_at: Date.now() + 60_000 }, { job_id: '01HZZZAAAAAAAAAAAAAAAAAA99' },
      { job_id: '01HZZZAAAAAAAAAAAAAAAAAA99', started_at: 'soon' }]) otherTab.postMessage(bad);
    await settle();
    expect(document.body.textContent).not.toContain('A newer generation was started');
  });

  it('the expiry line promises no deletion time, and gives a local date and time', async () => {
    const view = viewOf('fresh');
    await openReview(view);
    const time = new Date(view.expires_at * 1000).toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' });
    expect(time).toMatch(/2026/);
    expect(document.body.textContent).toContain(`This review expires at ${time}. After that it cannot be opened.`);
  });
});
