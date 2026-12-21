import { describe, expect, it } from 'vitest';

import { fixtures } from '../test/harness';
import { pyLower } from './pyLower';
import table from './pyLower.json';

/**
 * Codex re-check 2 on PR #34, finding 6. pyLower gives Python 3.13's own str.lower, to the letter, on what
 * tests/build_review_views.py wrote from Python: every character str.lower changes (one string), each final-sigma
 * context, and the Unicode 16 pair.
 */
describe('pyLower is Python 3.13\u2019s str.lower', () => {
  it.each(fixtures.lower_cases.map((c, i) => [i, c] as const))('case %i', (_i, c) => {
    expect(pyLower(c.text)).toBe(c.lower);
  });

  it('the table is the review function\u2019s Unicode, and U+A7CB is not in it', () => {
    expect([table.python, table.unicode]).toEqual(['3.13', '15.1.0']);
    expect(pyLower('QZ\ua7cb')).toBe('qz\ua7cb');
  });
});
