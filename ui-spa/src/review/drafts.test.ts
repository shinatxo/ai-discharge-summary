// @vitest-environment node
import { describe, expect, it } from 'vitest';

import formSource from '../components/GenerateForm.tsx?raw';
import { fixtures, viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { baseOf, lostEdits, normalAdvice, normalDocument, outcomeOf, reconcile, unitBaseOf } from './drafts';
import type { Sent } from './drafts';
import { M } from './text';
import { DOCS, UNIT_5A, UNIT_5B, emptyDrafts } from './types';
import type { DocumentUnit, ReviewView } from './types';
import { isUlid, readView, token } from './validate';

/**
 * The pure parts of Codex round 1's fixes: reading a view, holding drafts to a view,
 * recognising a sent decision in a later view, and the line diff. The screens' behaviour
 * is in codex1.test.tsx.
 */

const names = Object.keys(fixtures.views) as ViewName[];

describe('reading a view (findings 1, 5, 9)', () => {
  it.each(names)('the real view "%s" is readable under its own job id and under no other', (name) => {
    const view = viewOf(name);
    expect(readView(view, view.job_id)).toBe(view);
    expect(readView(view, '01HZZZAAAAAAAAAAAAAAAAAA99')).toBeNull();
    expect(readView({ ...view, job_id: undefined }, view.job_id)).toBeNull();
  });

  it.each([null, undefined, 'text', 7, [], {}, { ok: true }])('%j is not a view', (body) => {
    expect(readView(body, '01HZZZAAAAAAAAAAAAAAAAAA01')).toBeNull();
  });

  it('the known sets are the ones in the messages file, which pytest holds to the server', () => {
    const view = viewOf('fresh');
    for (const status of Object.keys(M.medicines.status)) {
      view.units[UNIT_5A].discharge_status = status;
      expect(readView(view, view.job_id)).not.toBeNull();
    }
    for (const tag of Object.keys(M.medicines.tags)) {
      view.units[UNIT_5A].entries[0].tag = tag;
      expect(readView(view, view.job_id)).not.toBeNull();
    }
    for (const inherited of ['toString', 'constructor', '__proto__', 'hasOwnProperty']) {
      const bad = viewOf('fresh');
      bad.units[UNIT_5A].entries[0].tag = inherited;
      expect(readView(bad, bad.job_id)).toBeNull();
      const worse = viewOf('fresh');
      worse.units[UNIT_5A].discharge_status = inherited;
      expect(readView(worse, worse.job_id)).toBeNull();
    }
  });

  it('a job id is a ULID; a token is a plain token', () => {
    expect(isUlid('01HZZZAAAAAAAAAAAAAAAAAA01')).toBe(true);
    for (const bad of ['01HZZZAAAAAAAAAAAAAAAAAA0', '01hzzzaaaaaaaaaaaaaaaaaa01', '01HZZZAAAAAAAAAAAAAAAAAAIL', ' 01HZZZAAAAAAAAAAAAAAAAAA01',
      '01HZZZAAAAAAAAAAAAAAAAAA01\n', '', 7, null, undefined, {}]) expect(isUlid(bad)).toBe(false);
    expect(token('anthropic.claude-sonnet-4-6')).toBe('anthropic.claude-sonnet-4-6');
    expect(token('gate_failed')).toBe('gate_failed');
    for (const bad of ['two words', '<b>x</b>', 'a'.repeat(81), '', '.leading', 'new\nline', 7, null]) expect(token(bad)).toBeNull();
  });
});

describe('text as the review function stores it (for comparing what was sent with a later view)', () => {
  const documents = fixtures.normal_cases.documents.filter((c) => c.final !== null);
  it('the cases come from the server, and some of them the server refuses', () => {
    expect(documents.length).toBeGreaterThanOrEqual(15);
    expect(fixtures.normal_cases.documents.length).toBeGreaterThan(documents.length);
  });

  it.each(documents.map((c, i) => [i, c] as const))('document case %i is normalised as the server does', (_i, c) => {
    expect(normalDocument(c.sent, c.banner ?? undefined)).toBe(c.final);
  });

  it.each(fixtures.normal_cases.advice.filter((c) => c.clean !== null).map((c, i) => [i, c] as const))(
    'advice case %i is cleaned as the server does', (_i, c) => {
      expect(normalAdvice(c.sent)).toBe(c.clean);
    });
});

describe('after a lost answer: is the decision in the refreshed view? (finding 8)', () => {
  const before = viewOf('one_document_decided');
  const same = viewOf('one_document_decided');
  const after = viewOf('two_documents_decided');
  after.job_id = before.job_id;
  const bFinal = after.units.part_b.final_text as string;
  const base = before.units.part_b.sha256;
  const edit = (text: string): Sent => ({ unit: 'part_b', action: 'edit', base, text });

  it('the revision did not move: that shows nothing, whatever was sent (never "not recorded")', () => {
    for (const sent of [edit(bFinal), { unit: 'part_b', action: 'accept', base } as Sent, { unit: 'part_b', action: 'reject', base } as Sent,
      { unit: UNIT_5A, action: 'accept', base: before.units[UNIT_5A].sha256 } as Sent]) {
      expect(outcomeOf(before, same, sent)).toBe('unknown');
    }
  });

  it('a view at the same or an older revision settles nothing, even one that seems to hold the decision', () => {
    // No real view is like this: a recorded decision always moves the revision. A view that
    // claims the decision without it is not believed.
    for (const rev of [before.review_rev, before.review_rev - 1]) {
      const claims = structuredClone(after);
      claims.review_rev = rev;
      expect(outcomeOf(before, claims, edit(bFinal))).toBe('unknown');
    }
    expect(outcomeOf(before, after, edit(bFinal))).toBe('recorded');          // the control
  });

  it('it moved and the unit holds the text that was sent: recorded', () => {
    expect(outcomeOf(before, after, edit(bFinal))).toBe('recorded');
    expect(outcomeOf(before, after, edit(`${bFinal.trimEnd()}   \n\n`))).toBe('recorded');
  });

  it.each([
    ['other text', edit(bFinal.replace('improving', 'worsening'))],
    ['an accept, where an edit is recorded', { unit: 'part_b', action: 'accept', base } as Sent],
    ['a reject, where an edit is recorded', { unit: 'part_b', action: 'reject', base } as Sent],
    ['a decision on a unit with no newer decision', { unit: 'part_c', action: 'reject', base: before.units.part_c.sha256 } as Sent],
    ['the document itself changed since', edit(bFinal) && { ...edit(bFinal), base: 'f'.repeat(64) }],
  ])('it moved, but not to this (%s): cannot tell', (_name, sent) => {
    expect(outcomeOf(before, after, sent)).toBe('unknown');
  });

  it('a unit that already had a decision needs a NEWER one to count', () => {
    const decided = viewOf('two_documents_decided');
    const later = structuredClone(decided);
    later.review_rev += 1;                                        // something else was recorded
    const again: Sent = { unit: 'part_b', action: 'edit', base: decided.units.part_b.sha256, text: decided.units.part_b.final_text as string };
    expect(outcomeOf(decided, later, again)).toBe('unknown');     // same seq: not this request
    later.units.part_b.state = { action: 'edited', seq: (decided.units.part_b.state?.seq ?? 0) + 1 };
    expect(outcomeOf(decided, later, again)).toBe('recorded');
  });

  it('rejections, step accepts and a medicines list', () => {
    const b = viewOf('two_documents_decided');
    const fin = viewOf('finalised_mixed');
    fin.job_id = b.job_id;
    expect(outcomeOf(b, fin, { unit: 'part_c', action: 'reject', base: b.units.part_c.sha256 })).toBe('recorded');
    expect(outcomeOf(b, fin, { unit: 'part_c', action: 'accept', base: b.units.part_c.sha256 })).toBe('unknown');

    const fresh = viewOf('fresh');
    const stepped = viewOf('steps_decided');
    stepped.job_id = fresh.job_id;
    const list = {
      discharge_status: 'listed',
      entries: stepped.units[UNIT_5A].entries.map((e) => ({
        entry_id: e.entry_id, tag: e.tag, drug: `  ${e.drug}  `, dose: e.dose, route: e.route ?? '', frequency: e.frequency,
        previous_dose: e.previous_dose, previous_frequency: e.previous_frequency, confirmed: true,
      })),
    };
    expect(outcomeOf(fresh, stepped, { unit: UNIT_5A, action: 'edit', base: fresh.units[UNIT_5A].sha256, list })).toBe('recorded');
    const other = structuredClone(list);
    other.entries[0].dose = '1g';
    expect(outcomeOf(fresh, stepped, { unit: UNIT_5A, action: 'edit', base: fresh.units[UNIT_5A].sha256, list: other })).toBe('unknown');
    expect(outcomeOf(fresh, stepped, { unit: UNIT_5B, action: 'accept', base: fresh.units[UNIT_5B].sha256 })).toBe('recorded');
    expect(outcomeOf(fresh, stepped, { unit: UNIT_5B, action: 'accept', base: 'e'.repeat(64) })).toBe('unknown');
    expect(outcomeOf(fresh, stepped, { unit: UNIT_5B, action: 'edit', base: fresh.units[UNIT_5B].sha256, text: stepped.units[UNIT_5B].advice_text })).toBe('recorded');
  });
});

describe('a draft is held to every view (findings 12, 13)', () => {
  const view = viewOf('steps_decided');
  const typed = (v: ReviewView) => {
    const drafts = emptyDrafts();
    for (const doc of DOCS) {
      drafts.documents[doc] = { text: `typed in ${doc}`, base: baseOf(v, doc) };
    }
    drafts.advice = { text: 'typed advice', base: unitBaseOf(v, UNIT_5B) };
    drafts.medicines = { status: 'listed', rows: [], editing: true, base: unitBaseOf(v, UNIT_5A) };
    return drafts;
  };
  const kept = (d: ReturnType<typeof typed>) => ({
    docs: DOCS.filter((x) => d.documents[x]), aside: Object.keys(d.unsent).sort(), advice: !!d.advice, medicines: !!d.medicines,
  });

  it('the same view keeps every draft', () => {
    const d = typed(view);
    reconcile(d, structuredClone(view));
    expect(kept(d)).toEqual({ docs: [...DOCS], aside: [], advice: true, medicines: true });
  });

  it.each([
    ['5a changed', (v: ReviewView) => { v.units[UNIT_5A].sha256 = 'a'.repeat(64); }, [], [...DOCS], true, false],
    ['5b changed', (v: ReviewView) => { v.units[UNIT_5B].sha256 = 'a'.repeat(64); }, [], [...DOCS, UNIT_5B], false, true],
    ['only the letter changed', (v: ReviewView) => { v.units.part_b.sha256 = 'a'.repeat(64); }, ['part_a', 'part_c'], ['part_b'], true, true],
    ['the documents closed', (v: ReviewView) => { v.documents_open = false; }, [], [...DOCS], true, true],
    ['PART C blocked', (v: ReviewView) => { v.units[UNIT_5A].discharge_status = 'referenced_not_listed'; }, ['part_a', 'part_b'], ['part_c'], true, true],
    ['finalised', (v: ReviewView) => { v.finalised = true; }, [], [...DOCS, UNIT_5B], false, false],
  ] as const)('%s', (_name, change, docs, aside, advice, medicines) => {
    const d = typed(view);
    const next = structuredClone(view);
    change(next);
    reconcile(d, next);
    expect(kept(d)).toEqual({ docs: [...docs], aside: [...aside].sort(), advice, medicines });
    for (const unit of aside) expect(d.unsent[unit]?.saved).toBe('no');
  });
});

describe('the line diff of the lost-edits dialog (finding 14)', () => {
  const unit = (text: string, final: string): DocumentUnit => ({
    sha256: 'a'.repeat(64), state: { action: 'edited', seq: 1 }, text, text_label: '', required_blocks: [],
    final_text: final, can_release: false,
  });
  const diff = (a: string[], b: string[]) => lostEdits(unit(a.join('\n'), b.join('\n'))).map((l) => `${l.kind === 'removed' ? '-' : '+'}${l.line}`);

  it.each([
    ['removed', ['a', 'b', 'c'], ['a', 'c'], ['-b']],
    ['added', ['a', 'c'], ['a', 'b', 'c'], ['+b']],
    ['changed', ['a', 'b', 'c'], ['a', 'B', 'c'], ['-b', '+B']],
    ['moved down', ['a', 'b', 'c', 'd'], ['a', 'c', 'd', 'b'], ['-b', '+b']],
    ['moved up', ['a', 'b', 'c', 'd'], ['d', 'a', 'b', 'c'], ['+d', '-d']],
    ['duplicated', ['a', 'b'], ['a', 'b', 'b'], ['+b']],
    ['one of two copies removed', ['a', 'b', 'b'], ['a', 'b'], ['-b']],
    ['everything removed', ['a', 'b'], [''], ['-a', '-b']],
    ['nothing', ['a', 'b'], ['a', 'b'], []],
    ['only blank lines', ['a', 'b'], ['a', '', 'b', ''], []],
    ['a mix', ['a', 'b', 'c', 'd', 'e'], ['a', 'x', 'c', 'e', 'y'], ['-b', '+x', '-d', '+y']],
  ])('%s', (_name, a, b, expected) => {
    expect(diff(a, b)).toEqual(expected);
  });

  it('PART C is compared below its banner; an undecided document has nothing to lose', () => {
    const c = viewOf('finalised_all').units.part_c;
    expect(lostEdits(c)).toEqual([]);
    expect(lostEdits({ ...c, final_text: null })).toEqual([]);
  });
});

describe('the Idempotency-Key reference (finding 10)', () => {
  it('holds a value, the notes hash and the label, and never the notes', () => {
    const literals = Array.from(formSource.matchAll(/key\.current = (\{[^}]*\})/g), (m: RegExpMatchArray) => m[1]);
    expect(literals).toEqual(['{ value: newIdempotencyKey(), notesSha, label: sentLabel, firstPressedAt: pressedAt }']);
    expect(formSource).toMatch(/interface KeyFor \{ value: string; notesSha: string; label: string; firstPressedAt: number \}/);
  });
});
