// @vitest-environment node
import { describe, expect, it } from 'vitest';

import { fixtures, viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { M, ageText, blockName, checkSentences, confirmedReasonSentences, dispatchMessage, markSentences, reviewMessage, warningHeading } from './text';
import { DOCS } from './types';
import type { Entry } from './types';

/**
 * The messages, as the SPA picks them. That every status and code the server can return
 * HAS a message is held in Python (tests/test_review_messages.py reads the same JSON and
 * walks the server's code). These tests hold how a message is chosen and filled in.
 */

const CLOSED = M.review.by_status['409'].rerender_mismatch.text;
const table = M.review.by_status as Record<string, Record<string, { text: string; after: string }>>;
const pairs = Object.entries(table).flatMap(([status, codes]) => Object.keys(codes).map((code) => [Number(status), code] as const));

describe('a refusal is read by HTTP status and code together (ruling a4)', () => {
  it.each(pairs)('%i %s has a sentence', (status, code) => {
    const detail = {
      reason: 'listed_without_entries', entries: [0], field: 'text', block: 'medications',
    };
    const message = reviewMessage(status, code, detail, { doc: 'part_a', docText: 'MEDICATIONS:\n- x', drugNames: ['Aspirin'] });
    expect(message.text.length).toBeGreaterThan(20);
    expect(message.text).not.toMatch(/\{\w+\}/);
    expect(['closed', 'refresh', 'stay']).toContain(message.after);
  });

  it.each(['render_failed', 'placeholder_unfilled', 'pinned_line_missing', 'block_not_found', 'advice_not_readable',
    'edit_invalid', 'clinician_note_in_part_c', 'required_block_missing'])(
    '%s at 409 is "cannot be reviewed"; at 422 it is about the one change', (code) => {
      const at409 = reviewMessage(409, code, { field: 'text', block: 'medications' }, { doc: 'part_a', docText: '' });
      const at422 = reviewMessage(422, code, { field: 'text', block: 'medications' }, { doc: 'part_a', docText: '' });
      expect(at409).toEqual({ text: CLOSED, after: 'closed' });
      expect(at422.after).toBe('stay');
      expect(at422.text).not.toBe(CLOSED);
      expect(at409.text).not.toContain('Change it and try again');
    });

  it('the loader\'s own codes close the generation and say to write the documents by hand', () => {
    for (const code of ['rerender_mismatch', 'not_reviewable', 'render_failed']) {
      expect(reviewMessage(409, code).text).toMatch(/write the documents by hand\.$/);
    }
  });

  it('an unknown pair, an unknown status and an unreadable answer get the fallback and a refresh', () => {
    const fallback = { text: M.review.fallback.text, after: 'refresh' };
    expect(reviewMessage(409, 'something_new')).toEqual(fallback);
    expect(reviewMessage(418, 'stale')).toEqual(fallback);
    expect(reviewMessage(502, null)).toEqual(fallback);
    expect(reviewMessage(422, 'stale')).toEqual(fallback);          // the right code at the wrong status
    expect(reviewMessage(409, 'toString')).toEqual(fallback);       // never an inherited property
    expect(reviewMessage(409, 'status_contradicts_entries', { reason: 'made_up' })).toEqual(fallback);
    expect(reviewMessage(422, 'required_block_missing', { block: 'made_up' }, { doc: 'part_a' })).toEqual(fallback);
  });
});

describe('messages built from the refusal\'s detail', () => {
  const drugNames = ['amoxicillin', 'ramipril', 'zyxoprine', 'paracetamol'];

  it('marks_unresolved names the entries from the browser\'s own rows', () => {
    const many = reviewMessage(409, 'marks_unresolved', fixtures.refusals.marks_unresolved.detail, { drugNames });
    // Each entry by its name and the number in its heading (Codex round 1 on PR #25, P1 3; the author, 13 Dec 2026).
    expect(many.text).toBe('3 entries are still marked: ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Confirm, change or remove each one.');
    const one = reviewMessage(409, 'marks_unresolved', fixtures.refusals.marks_unresolved_one.detail, { drugNames });
    expect(one.text).toBe('1 entry is still marked: ramipril (entry 2). Confirm, change or remove it.');
  });

  it('status_contradicts_entries has a sentence for each reason', () => {
    const active = reviewMessage(409, 'status_contradicts_entries', fixtures.refusals.status_active.detail, { drugNames });
    expect(active.text).toContain(': amoxicillin (entry 1), ramipril (entry 2), zyxoprine (entry 3), paracetamol (entry 4). Change the status');
    expect(active.text).toContain('not stopped or withheld');
    const empty = reviewMessage(409, 'status_contradicts_entries', fixtures.refusals.status_empty.detail, { drugNames });
    expect(empty.text).toBe(M.review.reasons.listed_without_entries);
    expect(active.after).toBe('stay');
  });

  it('edit_invalid quotes the server\'s limits for the field that was refused', () => {
    const field = reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_field.detail);
    // W10 PR B (S4, 13 Dec 2026).
    expect(field.text).toBe('Dose in entry 3 cannot be saved. It must be 120 characters or fewer, on one line, with no tabs, square brackets or braces, none of the wording this system adds to flag something for you, and no character that cannot be sent (usually from copying and pasting). The drug name cannot be empty.');
    expect(reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_advice.detail).text).toContain('4,000 characters');
    expect(reviewMessage(422, 'edit_invalid', fixtures.refusals.edit_invalid_text.detail).text).toContain('60,000 characters');
    for (const detail of [{ field: 'edit' }, { entry: 0, field: 'tag' }, { entry: 0, field: 'entry_id' }, {}]) {
      expect(reviewMessage(422, 'edit_invalid', detail).text).toBe(M.review.edit_invalid.other);
    }
  });

  it('required_block_missing names the block as the document prints it and gives the way through', () => {
    const docText = viewOf('steps_decided').units.part_a.text;
    const message = reviewMessage(422, 'required_block_missing', fixtures.refusals.required_block_missing.detail,
      { doc: 'part_a', docText });
    expect(message.text).toBe('The "MEDICATIONS:" box is missing or changed. Put it back exactly as it was, or press '
      + '"Start this edit again". To change a medicine, use the medicines list.');
  });

  it('every block has a way through that sends the clinician to the right place', () => {
    const ways = M.blocks.ways as Record<string, string>;
    expect(ways.medications).toContain('medicines list');
    expect(ways.safety_net).toContain('safety-net advice');
    for (const block of ['resuscitation_status', 'held_back', 'language_line', 'translation_header']) {
      expect(ways[block]).toContain('reject this document and write it by hand');
    }
    for (const block of ['identifiers_line', 're_line', 'sign_off']) expect(ways[block]).toContain('patient record');
  });
});

describe('a block\'s label is what its document prints (T11)', () => {
  const names = Object.keys(fixtures.views) as ViewName[];
  const cases = names.flatMap((name) => DOCS.flatMap((doc) =>
    viewOf(name).units[doc].required_blocks.map((block) => [name, doc, block] as const)));

  it('the fixtures require every block in every document that can have it', () => {
    const table = M.blocks.names as Record<string, Record<string, unknown>>;
    const every = Object.entries(table).flatMap(([block, docs]) => Object.keys(docs).map((doc) => `${doc}/${block}`));
    expect(new Set(cases.map(([, doc, block]) => `${doc}/${block}`))).toEqual(new Set(every));
  });

  it.each(cases)('%s, %s, %s', (name, doc, block) => {
    const text = viewOf(name).units[doc].text;
    const label = blockName(block, doc, text);
    const quoted = /"([^"]+?)…?"/.exec(label);
    expect(quoted).not.toBeNull();
    const printed = (quoted as RegExpExecArray)[1];
    expect(text.split('\n').some((line) => line.startsWith(printed))).toBe(true);
  });
});

describe('why an entry is marked (T2)', () => {
  const entry = (over: Partial<Entry>): Entry => ({
    entry_id: 'reconciliation.0', drug: 'x', tag: 'continued', dose: null, route: null, frequency: null,
    previous_dose: null, previous_frequency: null, marks: [], not_typable_fields: [], clinician: null, cites: [],
    failsafe_reasons: [], checks: [], ...over,
  });

  it('a fail-safe mark shows its reasons and never the unverified sentence', () => {
    const reasons = Object.keys(M.medicines.failsafe);
    const out = markSentences(entry({ marks: ['unverified'], failsafe_reasons: reasons }));
    expect(out).toEqual(Object.values(M.medicines.failsafe));
    expect(out).not.toContain(M.medicines.marks.unverified);
  });

  it('an unverified entry with no fail-safe reason shows the unverified sentence', () => {
    expect(markSentences(entry({ marks: ['unverified'] }))).toEqual([M.medicines.marks.unverified]);
  });

  it('the other marks keep their own sentences beside a fail-safe reason', () => {
    const out = markSentences(entry({
      marks: ['notes_disagree', 'inferred', 'unverified'], failsafe_reasons: ['change_previous_missing'],
    }));
    expect(out).toEqual([M.medicines.marks.notes_disagree, M.medicines.marks.inferred,
      M.medicines.failsafe.change_previous_missing]);
  });

  it('ruling 11: checks and fail-safe reasons stay on a confirmed entry and go from a changed or added one', () => {
    const checks = Object.keys(M.medicines.checks);
    const failsafe_reasons = Object.keys(M.medicines.failsafe);
    expect(checkSentences(entry({ checks }))).toEqual(Object.values(M.medicines.checks));
    expect(checkSentences(entry({ checks, clinician: 'confirmed' }))).toEqual(Object.values(M.medicines.checks));
    expect(confirmedReasonSentences(entry({ failsafe_reasons, clinician: 'confirmed' }))).toEqual(Object.values(M.medicines.failsafe));
    for (const clinician of ['edited', 'added'] as const) {
      expect(checkSentences(entry({ checks, clinician }))).toEqual([]);
      expect(confirmedReasonSentences(entry({ failsafe_reasons, clinician }))).toEqual([]);
    }
    // On an entry still marked, the reasons are shown once, by the mark, not twice.
    expect(confirmedReasonSentences(entry({ failsafe_reasons, marks: ['unverified'] }))).toEqual([]);
  });
});

describe('small things', () => {
  it('the dispatcher\'s refusals', () => {
    expect(dispatchMessage(413, 'payload_too_large')).toBe('The notes are longer than 50,000 characters and cannot be sent. Shorten them.');
    expect(dispatchMessage(409, 'idempotency_key_reused')).toBe('The notes changed after the first attempt. Press Generate drafts again.');
    for (const [status, code] of [[503, 'worker_invoke_failed'], [500, 'dispatch_failed'], [403, null], [429, 'x']] as const) {
      expect(dispatchMessage(status, code)).toBe('The generation could not be started. Press Generate drafts again.');
    }
    // A 5xx with none of the dispatcher's codes: the generation may have started (re-check 1, ruling 5).
    for (const [status, code] of [[500, null], [502, null], [504, 'x'], [503, null], [500, 'worker_invoke_failed'], [599, 'toString']] as const) {
      expect(dispatchMessage(status, code)).toBe('The server did not answer clearly, so the generation may have started. '
        + 'It will not appear in this list. Press Generate drafts again to start a new one.');
    }
  });

  it('a warning\'s heading is the one its document prints', () => {
    expect(warningHeading('A', 'treatment', '')).toBe('TREATMENT:');
    expect(warningHeading('B', 'admission_summary', '')).toBe('ADMISSION SUMMARY:');
    expect(warningHeading('C', 'why_in_hospital', 'x\nWhy your child was in hospital\ny')).toBe('Why your child was in hospital');
    expect(warningHeading('C', 'why_in_hospital', viewOf('fresh').units.part_c.text)).toBe('Why you were in hospital');
  });

  it('age in words', () => {
    expect([59, 60, 61, 125, 120].map(ageText)).toEqual(['59 minutes', '1 hour', '1 hour 1 minute', '2 hours 5 minutes', '2 hours']);
  });
});
