import { screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { generate, openReview, startApp, viewOf } from '../test/harness';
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

// The wording ruled on 18 Dec 2026 (decision 44), to the letter.
const NOT_MATCHED = "Discharge medicines, notes line L005 (the draft's quote did not match, so it is not shown)";
const NONE_IN_NOTES = 'None of the lines the draft cited for this entry is in the notes. Check the entry against the notes.';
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
    expect(entryText(0)).not.toContain(NONE_IN_NOTES);
    expect(entryText(1)).toContain(NONE_IN_NOTES);
    expect(entryText(1)).not.toContain(NONE_CITED);
    expect(entryText(2)).toContain(NONE_CITED);
    expect(entryText(2)).not.toContain(NONE_IN_NOTES);
  });

  it('6.2 a citation this screen cannot place counts as left out, not as no citation', async () => {
    await openReview(withCites([[[{ role: 'discharge', lines: ['[withheld]'], quote: null, quote_state: 'not_kept' }], 0]]));
    expect(entryText(0)).toContain(NONE_IN_NOTES);
    expect(entryText(0)).not.toContain(NONE_CITED);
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
