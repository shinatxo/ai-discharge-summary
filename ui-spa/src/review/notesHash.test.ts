// @vitest-environment node
import { describe, expect, it, vi } from 'vitest';

import fixtures from '../test/fixtures/review-views.json';
import { PY_STRIP_CODE_POINTS, checkNotesHash, isWellFormed, notesSha256, pyStrip } from './notesHash';

/**
 * The notes-hash check (HAZ-15; ADR-013 decision 13, correction E). Every expected hash
 * here was computed by PYTHON (tests/build_review_views.py: `notes.strip()` and hashlib),
 * the same two calls the dispatcher makes, so this test compares the browser's hash with
 * the server's, not with itself.
 */
describe('the notes hash is the dispatcher\'s hash', () => {
  it('strips exactly the characters Python strips', () => {
    expect([...PY_STRIP_CODE_POINTS]).toEqual(fixtures.strip_code_points);
    expect(PY_STRIP_CODE_POINTS).toHaveLength(29);
  });

  it('differs from trim() exactly where recorded', () => {
    const differs = (cp: number) => {
      const s = String.fromCharCode(cp) + 'a' + String.fromCharCode(cp);
      return (pyStrip(s) === 'a') !== (s.trim() === 'a');
    };
    const all: number[] = [];
    for (let cp = 0; cp < 0xd800; cp += 1) if (differs(cp)) all.push(cp);
    for (let cp = 0xe000; cp <= 0xffff; cp += 1) if (differs(cp)) all.push(cp);
    expect(all).toEqual([0x1c, 0x1d, 0x1e, 0x1f, 0x85, 0xfeff]);
  });

  it.each(fixtures.notes_hash_cases.map((c) => [c.name, c] as const))('%s', async (_name, c) => {
    expect(await notesSha256(c.notes)).toBe(c.sha256);
  });

  it('covers every stripped character, both kept characters and the empty case', () => {
    const names = fixtures.notes_hash_cases.map((c) => c.name);
    expect(names.filter((n) => n.endsWith('is removed'))).toHaveLength(29);
    expect(fixtures.notes_hash_cases.filter((c) => c.sha256 === null).map((c) => c.name)).toEqual(['empty after strip']);
    expect(names.some((n) => n.startsWith('U+FEFF'))).toBe(true);
  });

  it('refuses notes with a lone surrogate, at either end or inside', async () => {
    for (const bad of ['\ud800', 'abc\udc00def', 'x\ud83d', '\udc00\ud800']) {
      expect(isWellFormed(bad)).toBe(false);
      expect(await notesSha256(`notes ${bad} notes`)).toBeNull();
    }
    expect(isWellFormed('Temp \u{1F321} ok')).toBe(true);
  });

  it('gives no hash where there is no Web Crypto, and no hash is never a match', async () => {
    vi.stubGlobal('crypto', {});
    expect(await notesSha256('some notes')).toBeNull();
    vi.unstubAllGlobals();
    expect(await notesSha256('some notes')).toMatch(/^[0-9a-f]{64}$/);
  });
});

describe('the one decision on whether drafts may be shown', () => {
  const a = 'a'.repeat(64);
  const b = 'b'.repeat(64);
  it.each([
    ['equal hashes', a, a, 'match'],
    ['different hashes', a, b, 'mismatch'],
    ['no recorded hash', a, null, 'unchecked'],
    ['recorded hash undefined', a, undefined, 'unchecked'],
    ['recorded hash empty', a, '', 'unchecked'],
    ['recorded hash not hex', a, 'z'.repeat(64), 'unchecked'],
    ['recorded hash uppercase', a, 'A'.repeat(64), 'unchecked'],
    ['recorded hash a number', a, 12, 'unchecked'],
    ['no expected hash', null, a, 'unchecked'],
    ['neither', null, null, 'unchecked'],
    ['both empty', '', '', 'unchecked'],
  ] as const)('%s -> %s', (_name, expected, recorded, result) => {
    expect(checkNotesHash(expected, recorded)).toBe(result);
  });
});
