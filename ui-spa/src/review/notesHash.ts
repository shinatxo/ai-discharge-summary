/**
 * The notes-hash check (HAZ-15; ADR-013 decision 13, correction E).
 *
 * The browser hashes the notes it sent and refuses to show a generation whose
 * `input_sha256` differs. It must hash EXACTLY what the dispatcher hashes:
 *
 *     notes = (body.get("notes") or "").strip()      # src/dispatcher/app.py
 *     hashlib.sha256(notes.encode("utf-8"))
 *
 * Python's `str.strip()` is NOT JavaScript's `trim()`. Python removes the 29 characters
 * below. It removes U+001C to U+001F and U+0085, which `trim()` keeps; `trim()` removes
 * U+FEFF, which Python keeps. The list is pinned to Python's own by the fixture builder
 * (tests/build_review_views.py writes `strip_code_points`; notesHash.test.ts compares).
 */
export const PY_STRIP_CODE_POINTS: readonly number[] = [
  0x0009, 0x000a, 0x000b, 0x000c, 0x000d, 0x001c, 0x001d, 0x001e, 0x001f, 0x0020, 0x0085, 0x00a0,
  0x1680, 0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008, 0x2009, 0x200a,
  0x2028, 0x2029, 0x202f, 0x205f, 0x3000,
];

const STRIPPED = new Set(PY_STRIP_CODE_POINTS);

/** Python's `str.strip()` with no argument. Every stripped character is in the BMP, so
 *  working in UTF-16 code units is exact. */
export function pyStrip(text: string): string {
  let start = 0;
  let end = text.length;
  while (start < end && STRIPPED.has(text.charCodeAt(start))) start += 1;
  while (end > start && STRIPPED.has(text.charCodeAt(end - 1))) end -= 1;
  return text.slice(start, end);
}

/** Python's `str.rstrip()` with no argument (the review function ends a final text with it). */
export function pyRstrip(text: string): string {
  let end = text.length;
  while (end > 0 && STRIPPED.has(text.charCodeAt(end - 1))) end -= 1;
  return text.slice(0, end);
}

/** False when the text holds a lone surrogate. Such notes cannot be sent: JSON carries
 *  the surrogate as an escape, Python decodes it, and its UTF-8 encoding then fails; and
 *  TextEncoder would hash U+FFFD in its place, so the check could never agree. */
export function isWellFormed(text: string): boolean {
  for (let i = 0; i < text.length; i += 1) {
    const unit = text.charCodeAt(i);
    if (unit >= 0xd800 && unit <= 0xdbff) {
      const next = i + 1 < text.length ? text.charCodeAt(i + 1) : 0;
      if (next < 0xdc00 || next > 0xdfff) return false;
      i += 1;
    } else if (unit >= 0xdc00 && unit <= 0xdfff) {
      return false;
    }
  }
  return true;
}

/** The hash the dispatcher will record for these notes, as lowercase hex; or null when
 *  it cannot be computed here (no Web Crypto, notes that are not well formed, or notes
 *  that are empty after the strip). Null never passes the check. */
export async function notesSha256(notes: string): Promise<string | null> {
  const stripped = pyStrip(notes);
  if (!stripped || !isWellFormed(stripped)) return null;
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) return null;
  try {
    const digest = await subtle.digest('SHA-256', new TextEncoder().encode(stripped));
    return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('');
  } catch {
    return null;
  }
}

export type HashCheck = 'match' | 'mismatch' | 'unchecked';

/** The one decision on whether a generation's drafts may be shown. `expected` is the
 *  hash this browser computed when it sent the notes; `recorded` is the generation's
 *  `input_sha256`. Anything that is not two equal 64-hex strings is not a match. */
export function checkNotesHash(expected: string | null | undefined, recorded: unknown): HashCheck {
  const hex = /^[0-9a-f]{64}$/;
  if (typeof expected !== 'string' || !hex.test(expected)) return 'unchecked';
  if (typeof recorded !== 'string' || !hex.test(recorded)) return 'unchecked';
  return expected === recorded ? 'match' : 'mismatch';
}
