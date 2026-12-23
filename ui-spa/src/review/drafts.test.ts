// @vitest-environment node
import { describe, expect, it } from 'vitest';

import formSource from '../components/GenerateForm.tsx?raw';
import { fixtures, viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { baseOf, lostEdits, needsResolution, normalAdvice, reconcile, rowsNamedTwice, setAside, unitBaseOf } from './drafts';
import { M } from './text';
import { DOCS, UNIT_5A, UNIT_5B, emptyDrafts } from './types';
import type { DocumentUnit, ReviewView } from './types';
import { isUlid, readView, token } from './validate';

/**
 * The pure parts of Codex round 1's fixes: reading a view, holding drafts to a view, and the
 * line diff. The screens' behaviour is in codex1.test.tsx. (Recognising a sent decision in
 * a later view was tested here until Codex re-check 2: that comparison is withdrawn, and
 * its tests with it.)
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

// The document cases of fixtures.normal_cases were tested here against normalDocument, which
// served only the choice of a caption. It went with that choice at re-check 5 (decision C); the
// fixture keeps the cases, which the review function builds.
describe('advice as the review function cleans it (for telling an advice edit from the advice on screen)', () => {
  it.each(fixtures.normal_cases.advice.filter((c) => c.clean !== null).map((c, i) => [i, c] as const))(
    'advice case %i is cleaned as the server does', (_i, c) => {
      expect(normalAdvice(c.sent)).toBe(c.clean);
    });
});

describe('a draft is held to every view (findings 12, 13)', () => {
  const view = viewOf('steps_decided');
  const typed = (v: ReviewView) => {
    const drafts = emptyDrafts();
    for (const doc of DOCS) {
      drafts.documents[doc] = { text: `typed in ${doc}`, opened: 'as the editor opened', base: baseOf(v, doc) };
    }
    drafts.advice = { text: 'typed advice', opened: 'as the editor opened', base: unitBaseOf(v, UNIT_5B) };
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
    ['5a changed', (v: ReviewView) => { v.units[UNIT_5A].sha256 = 'a'.repeat(64); }, [], [...DOCS, UNIT_5B], false, false],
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
    // `upTo` (Codex re-check 2 on PR #34, finding 3): typed before request 1, the first this tab will send, so a 201
    // on that unit for request 1 or later settles it.
    for (const unit of aside) expect(d.unsent[unit]).toEqual({
      text: unit === UNIT_5B ? 'typed advice' : `typed in ${unit}`, needsReview: 'displaced', upTo: 1,
    });
  });
});

describe('the line diff of the lost-edits dialog (finding 14)', () => {
  const unit = (text: string, final: string): DocumentUnit => ({
    sha256: 'a'.repeat(64), state: { action: 'edited', seq: 1 }, text, text_label: '', required_blocks: [],
    final_text: final, can_release: false,
  });
  const diff = (a: string[], b: string[]) => lostEdits(unit(a.join('\n'), b.join('\n')))?.map((l) => `${l.kind === 'removed' ? '-' : '+'}${l.line}`);

  it('compares a long common block with 50,000 appended blank lines without a giant table', () => {
    const before = 'x\n'.repeat(1900);
    expect(lostEdits(unit(before, before + '\n'.repeat(50_000) + 'end\n'))).toEqual([{ kind: 'added', line: 'end' }]);
  });

  it('returns an explicit fallback for a dense comparison or a very long list of edits', () => {
    expect(lostEdits(unit('x\n'.repeat(1900), 'y\n'.repeat(25000)))).toBeNull();
    expect(lostEdits(unit('original', 'new\n'.repeat(501)))).toBeNull();
  });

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

// Codex round 1 on PR #34, finding 7: PART C is compared as the server releases it, without its draft
// banner and the blank lines after it, and with its end cut to one line break.
describe('a displaced correction to PART C (finding 7)', () => {
  const banner = viewOf('fresh').units.part_c.banner as string;
  const body = 'Your discharge information\nYou came in with a cough.\n';
  const held = (text: string) => {
    const drafts = emptyDrafts();
    drafts.unsent.part_c = { text: 'SYNTHETIC-CORRECTION', needsReview: 'displaced' };
    drafts.documents.part_c = { text, opened: body, banner, base: { doc: '', s5a: '', s5b: '', decision: '' } } as never;
    return needsResolution(drafts, 'part_c');
  };
  it.each([['with the banner put back', `${banner}\n\n${body}`], ['with the banner and spaces', `${banner}\n${body}  \n`],
    ['with a line break added', `${body}\n`]])('the old leaflet %s still needs resolving', (_name, text) => {
    expect(held(text)).toBe(true);
  });
  it('a real change does not', () => {
    expect(held(body.replace('cough', 'chest infection'))).toBe(false);
  });
});

// Codex re-check 1 on PR #34, re-check 4 (finding 7's class). CLASS: text set aside is replaced by text that
// is no change, as the server would release it (a document) or clean it (the advice). setAside asks
// typedChanged, the one test of a change, so such text sets nothing aside and replaces nothing: not a
// displaced correction, not text set aside before. A real change still replaces.
describe('setAside never replaces set-aside text with text that is no change (re-check 4)', () => {
  const banner = viewOf('fresh').units.part_c.banner as string;
  const letter = 'Dear Doctor\nPlease review in 1 week.\n';
  const advice = 'Return to A&E if the cough gets worse.';
  const cases: [string, 'part_b' | 'part_c' | typeof UNIT_5B, string, string, string | undefined][] = [
    ['the letter with a space', 'part_b', letter, `${letter} `, undefined],
    ['the letter with a line break', 'part_b', letter, `${letter}\n`, undefined],
    ['the letter with spaces and line breaks', 'part_b', letter, `${letter}  \n\n`, undefined],
    ['the leaflet with its banner put back', 'part_c', letter, `${banner}\n\n${letter}`, banner],
    ['the advice with a space', UNIT_5B, advice, `${advice} `, undefined],
    ['the advice with a line break', UNIT_5B, advice, `${advice}\n`, undefined],
  ];
  it.each(cases)('%s replaces nothing, displaced or not', (_name, unit, opened, text, ban) => {
    for (const needsReview of ['displaced', undefined] as const) {
      const drafts = emptyDrafts();
      const before = needsReview ? { text: 'SYNTHETIC-CORRECTION 2 days', needsReview } : { text: 'SYNTHETIC-CORRECTION 2 days' };
      drafts.unsent[unit] = { ...before };
      setAside(drafts, unit, { text, opened, ...(ban ? { banner: ban } : {}) }, 'displaced');
      setAside(drafts, unit, { text, opened, ...(ban ? { banner: ban } : {}) });
      expect(drafts.unsent[unit]).toEqual(before);
    }
    const empty = emptyDrafts();
    setAside(empty, unit, { text, opened, ...(ban ? { banner: ban } : {}) });
    expect(empty.unsent[unit]).toBeUndefined();
  });
  it('a real change still replaces', () => {
    const drafts = emptyDrafts();
    drafts.unsent.part_b = { text: 'SYNTHETIC-CORRECTION 2 days', needsReview: 'displaced' };
    setAside(drafts, 'part_b', { text: letter.replace('1 week', '3 days'), opened: letter });
    expect(drafts.unsent.part_b?.text).toContain('3 days');
  });
});

// Codex re-check 1 on PR #34, re-check 5: the editor's duplicate check compares names exactly as 5a does,
// `d["drug"].strip().lower()` (pipeline/reconcile.py:241). Each pair's answer below is Python 3.13's own,
// computed on these strings and written in: Python's whitespace (U+3000, U+001C, U+0085 strip; U+200B and
// U+FEFF do not), and full lower case (dotted capital I, final sigma, title-case digraphs, Roman numerals; ß
// stays ß). A name empty once stripped is no one's name, as for the saved list (review_app._named_twice).
describe('the duplicate check while editing names a pair as 5a does (re-check 5)', () => {
  const PYTHON: [string, string, boolean][] = [
    ['Ramipril', ' ramipril\t', true], ['ramipril\u3000', 'RAMIPRIL', true], ['ramipril\u200b', 'ramipril', false],
    ['ramipril\u001c', 'ramipril', true], ['\u0130nsulin', 'i\u0307nsulin', true], ['\u03a3\u0391\u03a3', '\u03c3\u03b1\u03c2', true],
    ['\u01c5aspirin', '\u01c6aspirin', true], ['Stra\u00dfe', 'strasse', false], ['\u216b', '\u217b', true],
    ['ramipril\u0085', 'ramipril', true], ['ramipril\ufeff', 'ramipril', false], ['  ', '\t', false],
    // Codex re-check 2 on PR #34, finding 6: U+A7CB is unassigned in Python 3.13's Unicode (15.1); Unicode 16, and so
    // Node 22's toLowerCase, lower-cases it to U+0264. Two names to the review API, and so two here.
    ['QZ\ua7cb', 'QZ\u0264', false],
  ];
  const row = (key: string, drug: string, removed = false) => ({
    key, entry_id: null, drug, tag: 'new', dose: '', route: '', frequency: '', previous_dose: '', previous_frequency: '',
    confirmed: false, tickedFor: null, removed,
  });
  it.each(PYTHON)('%j and %j: the same name to 5a is %s', (a, b, same) => {
    expect(rowsNamedTwice([row('x', a), row('y', b)])).toEqual(new Set(same ? ['x', 'y'] : []));
  });
  // Python 3.13's own answers, written by tests/build_review_views.py (`name_pairs`, `lower_cases`).
  it.each(fixtures.name_pairs.map((p) => [p.a, p.b, p.same] as const))('%j and %j: Python 3.13 says the same name is %s', (a, b, same) => {
    expect(rowsNamedTwice([row('x', a), row('y', b)])).toEqual(new Set(same ? ['x', 'y'] : []));
  });
  it('every character Python 3.13 lower-cases, and each final-sigma context, is the same name as its lower case there', () => {
    for (const c of fixtures.lower_cases) expect(rowsNamedTwice([row('x', c.text), row('y', c.lower)])).toEqual(new Set(['x', 'y']));
  });
  it('a removed row is out, an added one is in', () => {
    expect(rowsNamedTwice([row('x', 'ramipril'), row('y', 'Ramipril', true)])).toEqual(new Set());
    expect(rowsNamedTwice([row('x', 'ramipril'), row('y', 'Ramipril', true), row('new:2', ' RAMIPRIL')])).toEqual(new Set(['x', 'new:2']));
  });
});
