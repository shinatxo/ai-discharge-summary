import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { fetchAuthSession } from 'aws-amplify/auth';
import { describe, expect, it, vi } from 'vitest';

import { generate, openReview, startApp, viewOf } from '../test/harness';
import { authSession, pendingSession } from '../test/session';
import { M } from './text';
import { UNIT_5A } from './types';
import type { ReviewView } from './types';

/**
 * Codex round 1 on PR #34 (at eaadfa1): the screen's side of findings 6 to 9. Each was first
 * reproduced here as a failing test. Finding 1 has its own file, unanswered.test.tsx.
 */

const medicines = () => screen.getByRole('region', { name: M.medicines.heading });
const entryText = (i: number) => medicines().querySelectorAll('.entry')[i].textContent ?? '';
type Loose = Record<string, unknown>;

// The wording ruled on 18 Dec 2026 (decision 44), to the letter. NOT_FOUND replaces decision 44's
// "None of the lines the draft cited for this entry is in the notes.", which was not true of a citation
// with one line of the notes and one id that is not (decision 45, 19 Dec 2026; TI-W10-29).
const NOT_MATCHED = "Discharge medicines, notes line L005 (the draft's quote did not match, so it is not shown)";
const NOT_FOUND = "The draft's citations for this entry could not be found in the notes, so none is shown. Check the entry against the notes.";
const OLD_F6B = 'None of the lines the draft cited for this entry is in the notes.';
const NONE_CITED = 'The draft cited no line of the notes for this entry.';

/** The view with every entry's citations given here, so nothing depends on the fixture's own. */
function withCites(cites: Array<[Loose[], number]>): ReviewView {
  const view = viewOf('fresh');
  const entries = view.units[UNIT_5A].entries as unknown as Loose[];
  entries.forEach((e, i) => {
    const [list, omitted] = cites[i] ?? [[], 0];
    e.cites = list;
    e.cites_omitted = omitted;
  });
  return view;
}

describe('finding 6: a quote is the draft\u2019s evidence only if its own citation verified', () => {
  it('6.1 a verified quote, a quote that did not match, every citation left out, and no citation: three sentences', async () => {
    await openReview(withCites([
      [[{ role: 'discharge', lines: ['L005'], quote: 'amoxicillin 500mg TDS 5/7', quote_state: 'shown' },
        { role: 'discharge', lines: ['L005'], quote: null, quote_state: 'did_not_match' },
        { role: 'dh', lines: ['L004'], quote: null, quote_state: 'not_kept' }], 1],
      [[], 2],
      [[], 0],
    ]));
    expect(entryText(0)).toContain('Discharge medicines, notes line L005: "amoxicillin 500mg TDS 5/7"');
    expect(entryText(0)).toContain(NOT_MATCHED);
    expect(entryText(0)).toContain('Drug history, notes line L004 (no quote kept)');
    expect(entryText(0)).not.toContain(NOT_FOUND);
    expect(entryText(1)).toContain(NOT_FOUND);
    expect(entryText(1)).not.toContain(NONE_CITED);
    expect(entryText(2)).toContain(NONE_CITED);
    expect(entryText(2)).not.toContain(NOT_FOUND);
    expect(document.body.textContent).not.toContain(OLD_F6B);
  });

  it('6.2 a citation this screen cannot place counts as left out, not as no citation', async () => {
    await openReview(withCites([[[{ role: 'discharge', lines: ['[withheld]'], quote: null, quote_state: 'not_kept' }], 0]]));
    expect(entryText(0)).toContain(NOT_FOUND);
    expect(entryText(0)).not.toContain(NONE_CITED);
  });

  // Decision 45 (TI-W10-29): a sole citation with one line of the notes and one id that is not is still
  // left out whole, and the sentence shown says only that its citations could not be found.
  it.each([['L005', '[withheld]'], ['L005', 'L5-EXAMPLE']])(
    '6.4 a sole mixed citation (%s, %s) is left out whole, with the sentence that is true of it', async (good, bad) => {
      await openReview(withCites([[[{ role: 'discharge', lines: [good, bad], quote: null, quote_state: 'not_kept' }], 0]]));
      expect(entryText(0)).toContain(NOT_FOUND);
      expect(entryText(0)).not.toContain(OLD_F6B);
      expect(entryText(0)).not.toContain(`notes line ${good}`);
    });

  it('6.3 a view that pairs a quote with a citation that did not match is not shown at all', async () => {
    const view = withCites([[[{ role: 'discharge', lines: ['L005'], quote: 'INVENTED-QUOTE-QQ', quote_state: 'did_not_match' }], 0]]);
    const api = startApp();
    api.queue(view);
    await generate('BED-4-ZZ');
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain(M.screen.view_version));
    expect(document.body.innerHTML).not.toContain('INVENTED-QUOTE-QQ');
  });
});

// Codex round 1 on PR #34, finding 9. CLASS: a request sent after the screen that asked for it has gone or
// been superseded. Each request checks, just before it is sent and after its authorisation, that the screen
// and the request are still the current ones. The review's read checked only the expiry.
describe('finding 9: a screen that has gone sends nothing', () => {
  /** Open a generation with the review's first read held in its authorisation: the status answer's own
   *  session check passes, and the next authorisation (the review's read) waits for `held`. */
  async function readHeld() {
    const view = viewOf('fresh');
    const api = startApp();
    api.queue(view);
    const held = pendingSession();
    let armed = 0;
    vi.mocked(fetchAuthSession).mockImplementation((() => {
      if (armed === 0) return Promise.resolve(authSession());
      armed += 1;
      return armed === 3 ? held.promise : Promise.resolve(authSession());
    }) as never);
    const status = api.onStatus;
    api.onStatus = (jobId) => {
      armed = 1;
      api.onStatus = status;
      return status(jobId);
    };
    await generate('BED-4-ZZ');
    await waitFor(() => expect(armed).toBe(3));
    expect(api.gets('/review')).toHaveLength(0);
    return { api, held };
  }

  it('9.0 control: the held authorisation is the review read\'s, which is sent once it ends', async () => {
    const { api, held } = await readHeld();
    await act(async () => held.resolve(authSession()));
    await screen.findByRole('tablist');
    expect(api.gets('/review')).toHaveLength(1);
  });

  it('9.1 a review read whose authorisation ends after the screen was left is never sent', async () => {
    const { api, held } = await readHeld();
    fireEvent.click(screen.getByRole('button', { name: M.buttons.another }));
    fireEvent.click(within(screen.getByRole('navigation')).getByRole('button', { name: /BED-4-ZZ/ }));
    await screen.findByRole('tablist');            // the screen returned to reads the review itself
    const sent = api.gets('/review').length;
    await act(async () => held.resolve(authSession()));
    await new Promise((r) => setTimeout(r, 30));
    expect(api.gets('/review')).toHaveLength(sent);  // the screen that was left sent nothing
  });
});
