import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { TITLES, fixtures, generate, openReview, openTab, startApp, viewOf } from '../test/harness';
import type { FakeApi, Reply, ViewName } from '../test/harness';
import { M, isRefusal, reviewMessage } from './text';
import { DOCS, UNIT_5A, UNIT_5B } from './types';
import type { DocKey, ReviewView, UnitKey } from './types';

/**
 * The version check, the screen's half (TI-W10-69, decisions 68 and 77; ADR-013, "The version check").
 *
 * The screen and the review function agree on one whole number for what the view, a request and a refusal hold and
 * mean. The screen sends its number in the query of every review request and in the body of every decision, and
 * compares the view's with it before any other field, so that the length of the medicines list no longer matters.
 * What closes a review at once is the function's refusal of the query, or a view read at another number: the one
 * sentence the screen had, with no "Try again". An answer to a decision that this screen cannot use does not,
 * because the decision may have been recorded. The function's half is tests/test_review_contract.py.
 */

const NUMBER = M.rules.contract;
const QUERY = `?contract=${NUMBER}`;
const VERSION = 'These drafts cannot be shown, because this screen and the server are at different versions. Reload the page and start a new generation, or write the documents by hand.';
const NOT_ACCEPTED = 'The app sent something the server did not accept. Nothing was saved. Reload the page.';
const REFUSED: Reply = { status: 400, body: { ok: false, error: 'contract_mismatch' } };

/** The two lists that decide nothing here: four medicines, and none. In both reviews the documents are open. */
const LISTS: [string, ViewName][] = [['a full list', 'steps_decided'], ['an empty list', 'part_c_blocked']];

type Loose = Record<string, unknown>;
const loose = (view: ReviewView) => view as unknown as Loose;
const panel = (doc: DocKey) => screen.getByRole('region', { name: TITLES[doc] });
const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const advice = () => screen.getByRole('region', { name: M.advice.heading });
const own = (doc: DocKey) => panel(doc).querySelector(':scope > .controls') as HTMLElement;
const press = (area: HTMLElement, name: string) => fireEvent.click(within(area).getByRole('button', { name }));
const tick = (area: HTMLElement, name: string) => fireEvent.click(within(area).getByRole('checkbox', { name }));
const settle = (ms = 30) => new Promise((r) => setTimeout(r, ms));
const alerts = () => screen.queryAllByRole('alert').map((a) => a.textContent ?? '');
const reviewCalls = (api: FakeApi) => api.calls.filter((c) => c.path.endsWith('/review'));

function bumped(view: ReviewView, change: (v: Loose) => void = () => undefined): ReviewView {
  const next = structuredClone(view);
  next.review_rev += 1;
  change(loose(next));
  return next;
}

/** What the page shows once the review is closed on the version: the sentence, alone and word for word; no control
 *  to try again; no review, and nothing of the drafts (the notes this generation was made from are invented). */
function onlyTheSentence(view: ReviewView) {
  expect(alerts()).toEqual([VERSION]);
  expect(screen.queryByRole('button', { name: M.buttons.try_again })).toBeNull();
  expect(screen.queryByRole('tablist')).toBeNull();
  const page = document.body.textContent ?? '';
  for (const text of ['Cough and fever', 'consolidation', ...view.units[UNIT_5A].entries.map((e) => e.drug)]) {
    expect(page).not.toContain(text);
  }
  for (const name of [M.buttons.copy, M.buttons.download, M.buttons.print]) expect(screen.queryByRole('button', { name })).toBeNull();
}

/** Start the app on a generation whose GET is answered with `reply`, and wait for the review to be closed. */
async function closedOnGet(view: ReviewView, reply: Reply): Promise<FakeApi> {
  const api = startApp();
  api.queue(view);
  api.onGetReview = () => reply;
  await generate('BED-4-ZZ');
  await waitFor(() => expect(alerts()).not.toEqual([]));
  await settle();
  return api;
}

/** Each decision there is, with what is typed for it: [name, unit, press]. */
const TYPED = 'TYPED-QQ';
const DECISIONS: [string, UnitKey, () => Promise<void>][] = [
  ['the medicines confirmed', UNIT_5A, async () => {
    tick(medicines(), M.screen.attest_medicines);
    press(medicines(), M.buttons.confirm_medicines);
  }],
  ['the medicines edited', UNIT_5A, async () => {
    press(medicines(), M.buttons.edit_medicines);
    press(medicines(), M.buttons.add_entry);
    const added = Array.from(medicines().querySelectorAll('.entry')).pop() as HTMLElement;
    fireEvent.change(within(added).getByLabelText(M.medicines.fields.drug), { target: { value: TYPED } });
    fireEvent.change(within(medicines()).getByLabelText('Discharge medicines:'), { target: { value: 'listed' } });
    tick(medicines(), M.screen.attest_medicines);
    press(medicines(), M.buttons.confirm_medicines);
  }],
  ['the advice rejected', UNIT_5B, async () => { press(advice(), M.buttons.reject); }],
  ['the advice edited', UNIT_5B, async () => {
    press(advice(), M.buttons.edit_advice);
    fireEvent.change(within(advice()).getByLabelText('Advice for this patient'), { target: { value: TYPED } });
    tick(advice(), M.screen.attest_advice);
    press(advice(), M.buttons.confirm_advice);
  }],
  ...(['part_a', 'part_b'] as const).map((doc): [string, UnitKey, () => Promise<void>] => [`${doc} confirmed`, doc, async () => {
    await openTab(TITLES[doc]);
    tick(own(doc), M.screen.attest_document);
    press(own(doc), M.buttons.confirm_document);
  }]),
  ['part_b edited', 'part_b', async () => {
    await openTab(TITLES.part_b);
    press(own('part_b'), M.buttons.edit_document);
    const box = within(panel('part_b')).getByRole('textbox', { name: TITLES.part_b }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: box.value.replace('Dear', `${TYPED} Dear`) } });
    expect(box.value).toContain(TYPED);
    tick(own('part_b'), M.screen.attest_document);
    press(own('part_b'), M.buttons.confirm_document);
  }],
  ['part_c rejected', 'part_c', async () => {
    await openTab(TITLES.part_c);
    press(own('part_c'), M.buttons.reject);
  }],
];

// --- what the screen sends -----------------------------------------------------------------------------------

describe('the screen sends its number with every review request and in every decision, and with nothing else', () => {
  it('is a whole number from 1', () => {
    expect(Number.isInteger(NUMBER) && NUMBER >= 1).toBe(true);
  });

  it.each(LISTS.flatMap(([list, name]) => DECISIONS.map(([decision, unit, act]) => [list, decision, name, unit, act] as const)))(
    '%s, %s: the query of the GET and of the POST is exactly the number, and the decision\'s body holds it too', async (_list, _decision, name, unit, act) => {
      const view = viewOf(name);
      const api = await openReview(view);
      api.onPostReview = () => ({ status: 201, body: bumped(view) });
      await act();
      await waitFor(() => expect(api.posts()).toHaveLength(1));
      expect(reviewCalls(api).map((c) => [c.method, c.query])).toEqual([['GET', QUERY], ['POST', QUERY]]);
      const sent = api.posts()[0].body as Loose;
      expect(sent.unit).toBe(unit);
      expect(Object.keys(sent).filter((k) => k !== 'edit').sort()).toEqual(['action', 'base_sha256', 'contract', 'review_rev', 'unit']);
      expect(sent.contract).toBe(NUMBER);
      // A generation is started, and its status asked, without it (ADR-013, "What still runs at mixed versions").
      const rest = api.calls.filter((c) => !c.path.endsWith('/review'));
      expect(new Set(rest.map((c) => c.path))).toEqual(new Set(['/generate', `/generations/${view.job_id}`]));
      expect(rest.every((c) => c.query === '')).toBe(true);
    });

  it('"Try again", and the one read after an answer that never came, carry it too', async () => {
    const view = viewOf('steps_decided');
    const api = startApp();
    api.queue(view);
    api.onGetReview = () => 'network';
    await generate('BED-4-ZZ');
    const again = await screen.findByRole('button', { name: M.buttons.try_again });
    api.onGetReview = () => ({ status: 200, body: view });
    fireEvent.click(again);
    await screen.findByRole('tablist');
    api.onPostReview = () => 'network';
    press(advice(), M.buttons.reject);
    await waitFor(() => expect(api.gets()).toHaveLength(3));
    expect(reviewCalls(api).map((c) => `${c.method} ${c.query}`)).toEqual([
      `GET ${QUERY}`, `GET ${QUERY}`, `POST ${QUERY}`, `GET ${QUERY}`]);
  });
});

// --- a view at another number ----------------------------------------------------------------------------------

/** Every view that is not at this screen's number. The function has sent no number since before the check. */
const OTHER_NUMBERS: [string, (v: Loose) => void][] = [
  ['no number', (v) => { delete v.contract; }],
  ['a lower number', (v) => { v.contract = NUMBER - 1; }],
  ['a higher number', (v) => { v.contract = NUMBER + 1; }],
  ['the number as text', (v) => { v.contract = String(NUMBER); }],
  ['null', (v) => { v.contract = null; }],
  ['true', (v) => { v.contract = true; }],
  ['part of a number', (v) => { v.contract = NUMBER + 0.5; }],
  ['the number below zero', (v) => { v.contract = -NUMBER; }],
  ['the number in a list', (v) => { v.contract = [NUMBER]; }],
];

describe('the screen refuses a view at another number, whatever its medicines list holds', () => {
  it.each(LISTS)('the fixture view of %s is at the screen\'s number, and opens', async (_list, name) => {
    expect(loose(viewOf(name)).contract).toBe(NUMBER);
    await openReview(viewOf(name));
    expect(alerts()).not.toContain(VERSION);
  });

  it.each(LISTS.flatMap(([list, name]) => OTHER_NUMBERS.map(([number, change]) => [list, number, name, change] as const)))(
    '%s, %s: the sentence, no "Try again", nothing of the drafts, one request', async (_list, _number, name, change) => {
      const view = viewOf(name);
      expect(view.units[UNIT_5A].entries.length === 0).toBe(name === 'part_c_blocked');
      change(loose(view));
      const api = await closedOnGet(view, { status: 200, body: view });
      onlyTheSentence(view);
      expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET']);
    });

  it.each(OTHER_NUMBERS)('%s, in a view of another generation: the version is said, not "the server failed"', async (_number, change) => {
    // The number is compared before the job id. The other way round, this view reads as an answer to another
    // request, and "Try again" is offered, which cannot mend it.
    const view = viewOf('steps_decided');
    const theirs = viewOf('finalised_all');
    change(loose(theirs));
    const api = await closedOnGet(view, { status: 200, body: theirs });
    onlyTheSentence(theirs);
    expect(reviewCalls(api)).toHaveLength(1);
  });

  it('the partner: at this screen\'s number, a view of another generation is still an answer to another request', async () => {
    await closedOnGet(viewOf('steps_decided'), { status: 200, body: viewOf('finalised_all') });
    expect(alerts()[0]).toContain(M.screen.load_server_failed);
    expect(screen.getByRole('button', { name: M.buttons.try_again })).toBeTruthy();
  });

  it('a later version\'s view, whose fields this screen does not know: the same sentence', async () => {
    const view = viewOf('steps_decided');
    const api = await closedOnGet(view, { status: 200, body: { ok: true, contract: NUMBER + 1, review: { of: view.job_id } } });
    onlyTheSentence(view);
    expect(reviewCalls(api)).toHaveLength(1);
  });
});

// --- the function's refusal ----------------------------------------------------------------------------------------

describe('the function refuses this screen\'s number', () => {
  it.each(LISTS)('on the GET, %s: the sentence, no "Try again", one request', async (_list, name) => {
    const view = viewOf(name);
    const api = await closedOnGet(view, REFUSED);
    onlyTheSentence(view);
    expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET']);
  });

  it.each(LISTS.flatMap(([list, name]) => DECISIONS.map(([decision, unit, act]) => [list, decision, name, unit, act] as const)))(
    '%s, %s: the review closes with the sentence, and nothing is sent or read again', async (_list, _decision, name, unit, act) => {
      const view = viewOf(name);
      const api = await openReview(view);
      api.onPostReview = () => REFUSED;
      await act();
      await waitFor(() => expect(screen.queryByRole('tablist')).toBeNull());
      await settle();
      onlyTheSentence(view);
      expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST']);
      expect((api.posts()[0].body as Loose).unit).toBe(unit);
    });

  it('leaving and coming back reads once more, and is told the same', async () => {
    const view = viewOf('steps_decided');
    const api = await closedOnGet(view, REFUSED);
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    expect(screen.queryByText(VERSION)).toBeNull();
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
    await waitFor(() => expect(alerts()).toEqual([VERSION]));
    await settle();
    onlyTheSentence(view);
    expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'GET']);
  });
});

// --- the number changes between the GET and the POST --------------------------------------------------------------

describe('the function changes while a review is open', () => {
  // A decision answered 201 by a view that this screen cannot use. It may have been recorded, so the review does not
  // close at once: nothing is sent again, and the view is read once. No version of the function answers this screen so:
  // one that has the check, at another number, refuses the query (the rows above), and one from before it takes no body
  // that holds the number (the rows below).
  it.each(LISTS.flatMap(([list, name]) => OTHER_NUMBERS.slice(0, 3).map(([number, change]) => [list, number, name, change] as const)))(
    '%s, a decision is answered 201 by a view with %s: one read, then the sentence; nothing sent again',
    async (_list, _number, name, change) => {
      const view = viewOf(name);
      const api = await openReview(view);
      const answer = bumped(view, change);
      api.onPostReview = () => ({ status: 201, body: answer });
      api.onGetReview = () => ({ status: 200, body: answer });
      press(advice(), M.buttons.reject);
      await waitFor(() => expect(screen.queryByRole('tablist')).toBeNull());
      await waitFor(() => expect(alerts()).toEqual([VERSION]));
      await settle();
      onlyTheSentence(view);
      expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST', 'GET']);
    });

  it('where that one read is at the screen\'s number again, it shows what is recorded and claims nothing', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { delete v.contract; }) });
    const recorded = bumped(view, (v) => { ((v.units as Loose)[UNIT_5B] as Loose).state = { action: 'rejected', seq: 2 }; });
    api.onGetReview = () => ({ status: 200, body: recorded });
    press(advice(), M.buttons.reject);
    await waitFor(() => expect(advice().textContent).toContain(M.screen.step_rejected));
    expect(document.body.textContent).not.toContain(VERSION);
    expect(advice().textContent).toContain(M.review.failed.unknown);
    expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST', 'GET']);
  });

  it('where that one read is refused for the number, the review closes with the sentence', async () => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { delete v.contract; }) });
    api.onGetReview = () => REFUSED;
    press(advice(), M.buttons.reject);
    await waitFor(() => expect(alerts()).toEqual([VERSION]));
    await settle();
    onlyTheSentence(view);
    expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST', 'GET']);
  });

  it.each<[string, Reply, string]>([
    ['no answer', 'network', M.screen.load_no_answer],
    ['a server failure', { status: 500, body: { ok: false, error: 'review_error' } }, M.screen.load_server_failed],
  ])('where that one read gets %s, "Try again" is offered, and it only reads', async (_what, reply, says) => {
    const view = viewOf('steps_decided');
    const api = await openReview(view);
    api.onPostReview = () => ({ status: 201, body: bumped(view, (v) => { delete v.contract; }) });
    api.onGetReview = () => reply;
    press(advice(), M.buttons.reject);
    // (While that read is on its way, the open review has a "Try again" of its own. This is the closed review's.)
    await waitFor(() => expect(screen.queryByRole('tablist')).toBeNull());
    expect(alerts()).toHaveLength(1);
    expect(alerts()[0]).toContain(says);
    api.onGetReview = () => ({ status: 200, body: bumped(view, (v) => { ((v.units as Loose)[UNIT_5B] as Loose).state = { action: 'rejected', seq: 2 }; }) });
    fireEvent.click(screen.getByRole('button', { name: M.buttons.try_again }));
    await waitFor(() => expect(advice().textContent).toContain(M.screen.step_rejected));
    expect(advice().textContent).toContain(M.review.failed.unknown);
    expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST', 'GET', 'GET']);
  });
});

// --- a function from before the check (Codex round 1, finding 1; decision 77) -----------------------------------------

describe('the function is put back to one from before the check while a review is open', () => {
  /** THE RULE OF EVERY SUCH FUNCTION, written out: what a decision's body could hold. It looks at no query. */
  const HELD_BEFORE = ['unit', 'action', 'review_rev', 'base_sha256', 'edit'];

  /** The function under `api` is now such a one. It records a decision whose body holds nothing else, and answers with
   *  the view it had, which has no number. Returns what it did with each decision. */
  function putBack(api: FakeApi, view: ReviewView): string[] {
    const did: string[] = [];
    const answer = bumped(view, (v) => { delete v.contract; });
    api.onGetReview = () => ({ status: 200, body: answer });
    api.onPostReview = (_job, body) => {
      const takes = Object.keys(body).every((key) => HELD_BEFORE.includes(key));
      did.push(takes ? 'recorded' : 'refused');
      return takes ? { status: 201, body: answer } : { status: 400, body: { ok: false, error: 'bad_request' } };
    };
    return did;
  }

  type Kind = [UnitKey, 'accept' | 'edit' | 'reject', () => Promise<void>];
  const above = (name: string) => (DECISIONS.find(([n]) => n === name) as (typeof DECISIONS)[number])[2];
  const onDocument = (doc: DocKey, action: Kind[1]): Kind => [doc, action, async () => {
    await openTab(TITLES[doc]);
    if (action === 'reject') {
      press(own(doc), M.buttons.reject);
      return;
    }
    if (action === 'edit') {
      press(own(doc), M.buttons.edit_document);
      const box = within(panel(doc)).getByRole('textbox', { name: TITLES[doc] }) as HTMLTextAreaElement;
      fireEvent.change(box, { target: { value: `${box.value}\n${TYPED}` } });
    }
    tick(own(doc), M.screen.attest_document);
    press(own(doc), M.buttons.confirm_document);
  }];
  /** Every kind of decision there is: each unit, each action. */
  const KINDS: Kind[] = [
    [UNIT_5A, 'accept', above('the medicines confirmed')],
    [UNIT_5A, 'edit', above('the medicines edited')],
    [UNIT_5A, 'reject', async () => { press(medicines(), M.buttons.reject); }],
    [UNIT_5B, 'accept', async () => {
      tick(advice(), M.screen.attest_advice);
      press(advice(), M.buttons.confirm_advice);
    }],
    [UNIT_5B, 'edit', above('the advice edited')],
    [UNIT_5B, 'reject', above('the advice rejected')],
    ...DOCS.flatMap((doc) => (['accept', 'edit', 'reject'] as const).map((action) => onDocument(doc, action))),
  ];
  const CASES: [string, UnitKey, string, ViewName, () => Promise<void>][] = [
    ...KINDS.map(([unit, action, act]): (typeof CASES)[number] => ['a decision', unit, action, 'steps_decided', act]),
    // The two others are decided, so this one would finish the review and let its documents out.
    ...KINDS.filter(([unit]) => unit === 'part_c')
      .map(([unit, action, act]): (typeof CASES)[number] => ['the last decision of a review', unit, action, 'two_documents_decided', act]),
  ];

  it('the rows below are every kind of decision, and the last of a review by each action', () => {
    const units = [UNIT_5A, UNIT_5B, ...DOCS];
    expect(KINDS.map(([unit, action]) => `${unit} ${action}`)).toEqual(units.flatMap((u) => ['accept', 'edit', 'reject'].map((a) => `${u} ${a}`)));
    expect(CASES).toHaveLength(18);
    const last = viewOf('two_documents_decided');
    expect(DOCS.filter((doc) => last.units[doc].state === null)).toEqual(['part_c']);
  });

  it.each(CASES)('%s, %s %s: it is refused; one message, nothing sent or read again, and no document can be released',
    async (_which, unit, action, name, act) => {
      const view = viewOf(name);
      const api = await openReview(view);
      const did = putBack(api, view);
      await act();
      await waitFor(() => expect(did).toHaveLength(1));
      await settle();
      expect(did).toEqual(['refused']);
      const sent = api.posts()[0].body as Loose;
      expect([sent.unit, sent.action, sent.contract]).toEqual([unit, action, NUMBER]);
      // One message, where the decision was made. The review stays open.
      expect(alerts()).toEqual([NOT_ACCEPTED]);
      for (const doc of DOCS) {
        await openTab(TITLES[doc]);
        for (const control of [M.buttons.copy, M.buttons.download, M.buttons.print]) expect(screen.queryByRole('button', { name: control })).toBeNull();
        // The server answered, so nothing says that the decision may have been recorded.
        for (const text of [M.screen.finish_unknown, M.screen.unanswered_unknown, M.review.failed.unknown, M.review.lost.unknown]) {
          expect(document.body.textContent).not.toContain(text);
        }
      }
      expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST']);
    });
});

// --- what was typed (decision 75, point 4) --------------------------------------------------------------------------

describe('what was typed and not saved, once a review has closed', () => {
  // As it is until the typed-text task is built (it is not in this change, and not before W11). ADR-013 and
  // ui-spa/README.md say the same. Every refusal that closes a review does this, not only the version's.
  const CLOSES: [string, Reply][] = [
    ['400 contract_mismatch', REFUSED],
    ['409 rerender_mismatch', { status: 409, body: fixtures.refusals.rerender_mismatch }],
    ['404 not_found', { status: 404, body: fixtures.refusals.not_found }],
  ];
  it.each(CLOSES.flatMap(([refusal, reply]) => DECISIONS.filter(([name]) => name.endsWith('edited'))
    .map(([decision, , act]) => [refusal, decision, reply, act] as const)))(
    '%s, %s: it is shown nowhere on the page, and is gone after a reload', async (_refusal, _decision, reply, act) => {
      const view = viewOf('steps_decided');
      const api = await openReview(view);
      api.onPostReview = () => reply;
      await act();
      await waitFor(() => expect(screen.queryByRole('tablist')).toBeNull());
      await settle();
      const held = () => [document.body.textContent, ...Array.from(document.querySelectorAll('input, textarea'), (e) => (e as HTMLInputElement).value)].join('\n');
      expect(JSON.stringify(api.posts()[0].body)).toContain(TYPED);           // it was typed, and it was sent
      expect(held()).not.toContain(TYPED);
      // A reload starts the app again with nothing of this tab's memory; the browser's stores never held it.
      const stores = JSON.stringify([{ ...localStorage }, { ...sessionStorage }]);
      expect(stores).not.toContain(TYPED);
      cleanup();
      startApp();
      expect(held()).not.toContain(TYPED);
      expect(screen.queryByRole('button', { name: /BED-4-ZZ/ })).toBeNull();
    });
});

// --- a 400 keeps the meaning it had ----------------------------------------------------------------------------------

describe('a 400 that does not say the versions differ is not read as saying so', () => {
  it('the table: with its code, with none, and with one this screen does not know', () => {
    expect(reviewMessage(400, 'contract_mismatch')).toEqual({ text: VERSION, after: 'closed' });
    expect(isRefusal(400, 'contract_mismatch')).toBe(true);
    for (const code of ['bad_request', null, 'brand_new_code', 'toString']) {
      expect([code, reviewMessage(400, code)]).toEqual([code, { text: NOT_ACCEPTED, after: 'stay' }]);
    }
    expect([isRefusal(400, 'bad_request'), isRefusal(400, null), isRefusal(400, 'brand_new_code')]).toEqual([true, true, false]);
    // The code at any other status is not this refusal.
    for (const status of [404, 409, 412, 422, 426, 500]) expect([status, reviewMessage(status, 'contract_mismatch').text]).not.toEqual([status, VERSION]);
  });

  it.each([['no code', {}], ['a code it does not know', { ok: false, error: 'brand_new_code' }], ['no body', undefined]] as const)(
    'a GET answered 400 with %s: the sentence it had, and no "Try again"', async (_name, body) => {
      await closedOnGet(viewOf('steps_decided'), { status: 400, body });
      expect(alerts()).toEqual([NOT_ACCEPTED]);
      expect(screen.queryByRole('button', { name: M.buttons.try_again })).toBeNull();
    });

  it.each(DOCS)('a decision on %s answered 400 with no code: the review stays open, with the sentence it had', async (doc) => {
    const api = await openReview(viewOf('steps_decided'));
    api.onPostReview = () => ({ status: 400 });
    await openTab(TITLES[doc]);
    press(own(doc), M.buttons.reject);
    await waitFor(() => expect(within(panel(doc)).getAllByRole('alert').map((a) => (a.querySelector('p') ?? a).textContent)).toContain(NOT_ACCEPTED));
    expect(screen.getByRole('tablist')).toBeTruthy();
    expect(reviewCalls(api).map((c) => c.method)).toEqual(['GET', 'POST']);
  });
});
