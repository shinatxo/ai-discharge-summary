import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { TITLES, fixtures, openReview, openTab, viewOf } from '../test/harness';
import type { ViewName } from '../test/harness';
import { M, blockName, openingOf, reviewMessage } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, RequiredBlock, ReviewView } from './types';
import { readView } from './validate';

/**
 * W10 PR B2: the blocks a document must keep (ADR-013, "PR B2: the view's sentences and line ranges").
 * S9 and S10 are Shina's (author/CSO), 13 Dec 2026; the names are ruling 1 of 14 Dec. The review function
 * gives S9 and S10 only in a review where neither step unit was ever changed (ruling D of 14 Dec): the view
 * `steps_accepted`. In `steps_decided` the marks were confirmed, which is a change.
 *
 *  - The view gives each block with the lines it stands on in `text`. The screen names a block from the
 *    first of them, and searches for nothing.
 *  - A refusal names a block, and for S9 its neighbours, by their places in the view's list. Two "Held
 *    back" pointers of one document share the block's fixed word; their places tell them apart.
 *  - A view whose ranges cannot be right is not read: there is no review screen.
 * The views, the refusals and the first lines are the real review function's and the real renderer's
 * (tests/build_review_views.py).
 */

const button = (within_: HTMLElement, name: string) => within(within_).getByRole('button', { name }) as HTMLButtonElement;
const panel = (doc: DocKey) => screen.getByRole('region', { name: TITLES[doc] });
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const editor = (doc: DocKey) => within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
const listed = (doc: DocKey) => Array.from(panel(doc).querySelectorAll('.required-blocks li'), (li) => li.textContent as string);
const readable = (view: ReviewView) => readView(structuredClone(view) as unknown, view.job_id) !== null;

// ---------------------------------------------------------------------------------------------
// The names (ruling 1; correction C1)
// ---------------------------------------------------------------------------------------------

describe('a block is named by the opening words of its own first line', () => {
  /** Every first line the renderer can print, from its own constants and functions, each with the name
   *  8730776 showed for it and the name it must have now. pytest holds the list to real renders. */
  const cases = fixtures.block_names.map((n) => [n.doc as DocKey, n.block, n.first_line, n] as const);

  it('the list is there, for every block of every document', () => {
    const table = M.blocks.names as Record<string, Record<string, unknown>>;
    const every = Object.entries(table).flatMap(([block, docs]) => Object.keys(docs).map((doc) => `${doc}/${block}`));
    expect(new Set(cases.map(([doc, block]) => `${doc}/${block}`))).toEqual(new Set(every));
    expect(cases.length).toBeGreaterThan(35);
  });

  it.each(cases)('%s, %s: %s', (doc, block, line, n) => {
    const name = blockName({ block, start_line: 2, end_line: 3 }, doc, `A title\n\n${line}\nthe line under it`);
    expect(name).toBe(n.name);
    // LETTER FOR LETTER the name of 8730776, for every block but the "Held back" pointer
    if (block === 'held_back') expect(name).toBe(`"${line}" heading with the "Held back" line under it`);
    else expect(name).toBe(n.name_at_8730776);
  });

  it.each([
    ['a colon first: up to and including it', 'PATIENT IDENTIFIERS: not extracted — confirm, please', 'PATIENT IDENTIFIERS:'],
    ['a dash first, and a colon later: before the dash', 'NOTES CONFLICT — requires clarification before relying on these entries:', 'NOTES CONFLICT'],
    ['a comma first, and a colon later: before the comma', 'If so, do this: rest', 'If so'],
    ['a comma that ends the line is not a cut', 'Yours sincerely,', 'Yours sincerely,'],
    ['a colon that ends the line is not a cut', 'MEDICATIONS:', 'MEDICATIONS:'],
    ['a mark that ends the line does not hide an earlier one', 'One, two:', 'One'],
    ['only the line\'s last character is the last: a mark before any other character is a cut', 'One,\u2028', 'One'],
    ['no other dash counts: a hyphen, an en dash, a minus sign', 'Follow-up 1–2 weeks − as planned', 'Follow-up 1–2 weeks − as planned'],
    ['every space before the dash goes', 'FOR TRANSLATION   — do not hand over', 'FOR TRANSLATION'],
    ['no mark: the whole line', 'Advice and getting help', 'Advice and getting help'],
    ['an empty line', '', ''],
  ])('the rule: %s', (_name, line, words) => {
    expect(openingOf(line)).toBe(words);
  });

  it('the line is the block\'s own: a line above it that starts with another block\'s label is not read', () => {
    // 8730776 searched the text for a label: here it found "Your medicines" in the prose.
    const text = 'Your medicines were changed in hospital.\n\nYour child\'s medicines\n- Example 5 mg';
    expect(blockName({ block: 'medications', start_line: 2, end_line: 4 }, 'part_c', text)).toBe('"Your child\'s medicines" box');
  });

  it('a block this app has no name for has none, whatever the server calls it', () => {
    expect(blockName({ block: 'made_up', start_line: 0, end_line: 1 }, 'part_a', 'MADE UP:')).toBe('');
    expect(blockName({ block: 're_line', start_line: 0, end_line: 1 }, 'part_a', 'Re: x')).toBe('');     // not a block of PART A
  });
});

// ---------------------------------------------------------------------------------------------
// The sentences
// ---------------------------------------------------------------------------------------------

const AGAIN = 'Put it back there, or press "Start this edit again".';
const FRAME = (name: string) => `The ${name} is missing or changed. Put it back exactly as it was, or press "Start this edit again".`;
const S10 = (name: string) => `The ${name} must be followed by a blank line. Leave one straight after it, before any other text.`;
const FROM_NOTES = 'It comes from the notes and cannot be changed here. If it is wrong, reject this document and write it by hand.';
const POINTER = '"FOLLOW UP:" heading with the "Held back" line under it';

/** [the refusal (the review function's own), the view it answers, the document, the whole sentence]. */
const SAID: [keyof typeof fixtures.refusals, ViewName, DocKey, string][] = [
  ['block_moved_first_a', 'steps_accepted', 'part_a',
    `The "PATIENT IDENTIFIERS:" line is not where it was in the draft, before the "LANGUAGE:" line. ${AGAIN}`],
  ['block_moved_between_a', 'steps_accepted', 'part_a',
    `The "MEDICATIONS:" box is not where it was in the draft, between the "RESUSCITATION STATUS" box and the "SAFETY NET:" block. ${AGAIN}`],
  ['block_moved_last_b', 'steps_accepted', 'part_b',
    `The sign-off ("Yours sincerely," and the line below it) is not where it was in the draft, after the "SAFETY NET:" block. ${AGAIN}`],
  ['block_moved_between_c', 'steps_accepted', 'part_c',
    `The "Your medicines" box is not where it was in the draft, between the "FOR TRANSLATION" header and the "Advice and getting help" section. ${AGAIN}`],
  ['pointer_moved', 'two_pointers', 'part_a',
    `The ${POINTER} is not where it was in the draft, between the "MEDICATIONS:" box and the "SAFETY NET:" block. ${AGAIN}`],
  ['block_not_ended_c', 'steps_accepted', 'part_c', S10('"Your medicines" box')],
  ['block_not_ended_a', 'steps_accepted', 'part_a', S10('"SAFETY NET:" block')],
  // Ruling E: a medicine typed straight under the box keeps the sentence that points to the medicines list.
  ['block_medicine_typed_under_a', 'steps_accepted', 'part_a', `${FRAME('"MEDICATIONS:" box')} To change a medicine, use the medicines list.`],
  ['required_block_missing', 'steps_decided', 'part_a', `${FRAME('"MEDICATIONS:" box')} To change a medicine, use the medicines list.`],
  // Two of the same edits in a review that was changed (ruling D): today's sentence, of the block 8730776 named.
  ['block_moved_between_a_changed_review', 'steps_decided', 'part_a', `${FRAME('"MEDICATIONS:" box')} To change a medicine, use the medicines list.`],
  ['block_not_ended_c_changed_review', 'steps_decided', 'part_c', `${FRAME('"Your medicines" box')} To change a medicine, use the medicines list.`],
  // The second pointer of two is named for itself.
  ['pointer_changed', 'two_pointers', 'part_a', `${FRAME(POINTER)} ${FROM_NOTES}`],
];

describe('a refused document is told which block, and why', () => {
  it.each(SAID)('%s: the whole sentence, on the document, with the editor still open', async (refusal, name, doc, sentence) => {
    const api = await openReview(viewOf(name));
    api.onPostReview = () => ({ status: 422, body: fixtures.refusals[refusal] });
    await openTab(TITLES[doc]);
    fireEvent.click(button(own(doc), M.buttons.edit_document));
    const typed = `${editor(doc).value}\nTyped by the clinician.`;
    fireEvent.change(editor(doc), { target: { value: typed } });
    fireEvent.click(within(own(doc)).getByRole('checkbox', { name: M.screen.attest_document }));
    fireEvent.click(button(own(doc), M.buttons.confirm_document));
    await waitFor(() => expect(panel(doc).querySelector(':scope > [role="alert"]')?.textContent).toBe(sentence));
    expect(editor(doc).value).toBe(typed);                       // nothing typed is lost
    expect(api.gets()).toHaveLength(1);                          // and the view is not read again
  });

  it('S9 and S10 carry no "ways" sentence after them', () => {
    const ways = Object.values(M.blocks.ways);
    for (const [refusal, , , sentence] of SAID) {
      const told = 'reason' in ((fixtures.refusals[refusal] as { detail?: object }).detail ?? {});
      expect([refusal, ways.some((way) => sentence.endsWith(way))]).toEqual([refusal, !told]);
    }
  });
});

describe('the screen holds each block a refusal names to its own list (correction C2)', () => {
  const unit = viewOf('steps_accepted').units.part_a;
  const ctx = { doc: 'part_a' as const, docText: unit.text, blocks: unit.required_blocks };
  const at = (block: string) => ({ block, at: unit.required_blocks.findIndex((b) => b.block === block) });
  const FALLBACK = { text: M.review.fallback.text, after: 'refresh' };
  const moved = { ...at('medications'), reason: 'out_of_order', before: at('resuscitation_status'), after: at('safety_net') };
  const say = (detail: Record<string, unknown>, more = ctx) => reviewMessage(422, 'required_block_missing', detail, more);

  it('the control: each entry is the block the detail says, at that place', () => {
    expect(say(moved).text).toContain('The "MEDICATIONS:" box is not where it was in the draft, between the');
    expect(say(at('medications')).text).toContain('is missing or changed');
    expect(say({ ...at('medications'), reason: 'no_blank_line_after' }).text).toBe(S10('"MEDICATIONS:" box'));
  });

  it.each<[string, Record<string, unknown>]>([
    ['no place at all (the shape before this version)', { block: 'medications' }],
    ['a place past the end of the list', { block: 'medications', at: 99 }],
    ['a place below 0', { block: 'medications', at: -1 }],
    ['a place that is not a whole number', { block: 'medications', at: 4.5 }],
    ['a place that is a string', { block: 'medications', at: '4' }],
    ['a place where another block stands', { ...at('medications'), at: at('safety_net').at }],
    ['a block that is not a string', { ...at('medications'), block: 5 }],
    ['an unknown block at a known place', { block: 'made_up', at: 4 }],
    ['a reason this app does not know', { ...at('medications'), reason: 'made_up' }],
    ['a reason that is null', { ...at('medications'), reason: null }],
    ['out of order with no neighbour', { ...at('medications'), reason: 'out_of_order' }],
    ['a neighbour before that is another block at that place', { ...moved, before: { ...at('resuscitation_status'), at: 0 } }],
    ['a neighbour after that is another block at that place', { ...moved, after: { block: 'safety_net', at: 0 } }],
    ['a neighbour with no place', { ...moved, after: { block: 'safety_net' } }],
    ['a neighbour that is only a place', { ...moved, before: 3 }],
    ['a neighbour that is null', { ...moved, before: null }],
  ])('%s: the fallback sentence, and the screen shows what is recorded', (_name, detail) => {
    expect(say(detail)).toEqual(FALLBACK);
  });

  it('with no list, or no document, nothing is guessed', () => {
    expect(reviewMessage(422, 'required_block_missing', moved, { doc: 'part_a', docText: unit.text })).toEqual(FALLBACK);
    expect(reviewMessage(422, 'required_block_missing', moved, { docText: unit.text, blocks: unit.required_blocks })).toEqual(FALLBACK);
    expect(reviewMessage(422, 'required_block_missing', moved)).toEqual(FALLBACK);
  });
});

// ---------------------------------------------------------------------------------------------
// The list beside the editor
// ---------------------------------------------------------------------------------------------

describe('the list of what cannot be changed', () => {
  it('two "Held back" pointers of one document are two rows with two names, and no two rows share a key', async () => {
    const complaints = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await openReview(viewOf('two_pointers'));
    for (const [doc, headings] of [['part_a', ['TREATMENT:', 'FOLLOW UP:']], ['part_b', ['GP ACTIONS:', 'FOLLOW UP:']]] as const) {
      await openTab(TITLES[doc]);
      fireEvent.click(button(own(doc), M.buttons.edit_document));
      expect(listed(doc)).toHaveLength(viewOf('two_pointers').units[doc].required_blocks.length);
      expect(listed(doc).filter((row) => row.includes('Held back')).sort()).toEqual(
        headings.map((h) => `the "${h}" heading with the "Held back" line under it`).sort());
    }
    expect(complaints.mock.calls.filter((c) => String(c[0]).includes('same key'))).toEqual([]);
  });

  it('every block of PART A, as it is named beside the editor', async () => {
    await openReview(viewOf('steps_decided'));
    fireEvent.click(button(own('part_a'), M.buttons.edit_document));
    expect(listed('part_a')).toEqual([
      'the "PATIENT IDENTIFIERS:" line', 'the "LANGUAGE:" line', 'the "NOTES CONFLICT" block', 'the "RESUSCITATION STATUS" box',
      'the "MEDICATIONS:" box', 'the "SAFETY NET:" block', 'the "TREATMENT:" heading with the "Held back" line under it']);
  });
});

// ---------------------------------------------------------------------------------------------
// Reading the view (ruling a2; decision A of 6 Dec 2026)
// ---------------------------------------------------------------------------------------------

describe('a view whose block ranges cannot be right is not read', () => {
  type Blocks = Record<string, any>[];
  const find = (blocks: Blocks, name: string) => blocks.find((b) => b.block === name) as Record<string, any>;
  const lineCount = (doc: DocKey) => viewOf('steps_decided').units[doc].text.split('\n').length;

  const BAD: [string, DocKey, (blocks: Blocks, view: ReviewView) => unknown][] = [
    ['the blocks\' names alone (the shape before this version)', 'part_b', (b) => b.splice(0, b.length, ...b.map((x) => x.block))],
    ['a block this app does not know', 'part_b', (b) => { b[0].block = 'IGNORE-THE-MEDICINES-BOX-zz9'; }],
    ['a block of another document', 'part_b', (b) => { find(b, 're_line').block = 'identifiers_line'; }],
    ['a block that is not a string', 'part_c', (b) => { b[0].block = 5; }],
    ['a block that is null', 'part_c', (b) => { b[0] = null as never; }],
    ['one key more', 'part_b', (b) => { b[0].text = 'x'; }],
    ['one key fewer', 'part_b', (b) => { delete b[0].end_line; }],
    ['a start below 0', 'part_b', (b) => { b[0].start_line = -1; }],
    ['an end past the last line', 'part_b', (b) => { find(b, 'sign_off').end_line = lineCount('part_b') + 1; }],
    ['an empty range', 'part_b', (b) => { b[0].end_line = b[0].start_line; }],
    ['a reversed range', 'part_b', (b) => { [b[1].start_line, b[1].end_line] = [b[1].end_line, b[1].start_line]; }],
    ['a start that is not a whole number', 'part_b', (b) => { b[1].start_line += 0.5; }],
    ['an end that is a string', 'part_b', (b) => { b[1].end_line = String(b[1].end_line); }],
    ['two blocks that share a line', 'part_b', (b) => { find(b, 're_line').end_line = find(b, 'contradictions').start_line + 1; }],
    ['one block inside another', 'part_b', (b) => {
      Object.assign(find(b, 'resuscitation_status'), { start_line: find(b, 'medications').start_line + 1, end_line: find(b, 'medications').start_line + 2 });
    }],
    ['the same block twice at the same lines', 'part_b', (b) => b.push({ ...find(b, 'sign_off') })],
    ['PART C\'s pinned line above its section\'s last line', 'part_c', (b) => {
      const p = find(b, 'pinned_line');
      [p.start_line, p.end_line] = [p.start_line - 1, p.end_line - 1];
    }],
    ['PART C\'s pinned line two lines long', 'part_c', (b) => { find(b, 'pinned_line').start_line -= 1; }],
    ['PART C\'s pinned line outside its section', 'part_c', (b) => { Object.assign(find(b, 'pinned_line'), { start_line: 0, end_line: 1 }); }],
    ['a pinned line and no advice section', 'part_c', (b) => b.splice(b.findIndex((x) => x.block === 'safety_net'), 1)],
    ['two pinned lines', 'part_c', (b) => b.push({ ...find(b, 'pinned_line') })],
    ['PART A\'s medicines box one line shorter than the unit\'s', 'part_a', (b) => { find(b, 'medications').end_line -= 1; }],
    ['PART A\'s safety-net block one line late', 'part_a', (b) => { find(b, 'safety_net').start_line += 1; }],
    ['PART A with no medicines box', 'part_a', (b) => b.splice(b.findIndex((x) => x.block === 'medications'), 1)],
    ['PART A with no safety-net block', 'part_a', (b) => b.splice(b.findIndex((x) => x.block === 'safety_net'), 1)],
    ['PART A\'s two step units the wrong way round in `blocks`', 'part_a', (_b, v) => {
      const blocks = v.units.part_a.blocks as Record<string, unknown>;
      [blocks[UNIT_5A], blocks[UNIT_5B]] = [blocks[UNIT_5B], blocks[UNIT_5A]];
    }],
  ];

  it.each(BAD)('%s (%s)', (_name, doc, change) => {
    const view = viewOf('steps_decided');
    expect(readable(view)).toBe(true);                           // the control: as the server built it
    change(view.units[doc].required_blocks as unknown as Blocks, view);
    expect(readable(view)).toBe(false);
  });

  it.each([['null', null], ['a string', 'medications'], ['an object', {}], ['missing', undefined]])('a list that is %s', (_name, value) => {
    const view = viewOf('steps_decided');
    (view.units.part_c as unknown as Record<string, unknown>).required_blocks = value;
    expect(readable(view)).toBe(false);
  });

  it('two blocks that touch, the end of one and the start of the next, are two blocks', () => {
    const view = viewOf('steps_decided');
    const blocks = view.units.part_b.required_blocks;
    const line = find(blocks as unknown as Blocks, 're_line');
    line.end_line = find(blocks as unknown as Blocks, 'contradictions').start_line;
    expect(readable(view)).toBe(true);
  });

  it('every view the real function built is read, and each range starts on the line its block is named by', () => {
    for (const name of Object.keys(fixtures.views) as ViewName[]) {
      const view = viewOf(name);
      expect([name, readable(view)]).toEqual([name, true]);
      for (const doc of DOCS) {
        const lines = view.units[doc].text.split('\n');
        for (const b of view.units[doc].required_blocks as RequiredBlock[]) {
          const quoted = /"([^"]+?)…?"/.exec(blockName(b, doc, view.units[doc].text)) as RegExpExecArray;
          expect([name, doc, b.block, lines[b.start_line].startsWith(quoted[1])]).toEqual([name, doc, b.block, true]);
        }
      }
    }
  });
});
