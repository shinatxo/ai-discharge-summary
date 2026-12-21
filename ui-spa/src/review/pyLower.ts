import raw from './pyLower.json';

/**
 * Python 3.13's `str.lower()`, from a table built from Python itself (Codex re-check 2 on PR #34, finding 6; decision 52,
 * and the plan approved in decision 58).
 *
 * The review function compares medicine names as 5a does, `d["drug"].strip().lower()` (review_app._named_twice), and
 * the editor's duplicate check must give the same answer. JavaScript's toLowerCase uses the runtime's own Unicode
 * (Node 22.13: 16.0), Python 3.13 its own (15.1.0), so with QZ\uA7CB and QZ\u0264 the two disagreed. So this file
 * lower-cases as Python does, as notesHash.ts strips as Python does:
 *  - `lower`: each code point str.lower changes, and what it becomes (U+0130 becomes two characters);
 *  - U+03A3 becomes the final sigma U+03C2 when a cased character precedes it and none follows it, case-ignorable
 *    characters skipped either way (CPython's handle_capital_sigma); otherwise U+03C3. `cased` and `case_ignorable`
 *    are the two sets that rule reads, as Python answers it.
 * tests/build_py_lower.py writes pyLower.json and tests/test_py_lower_table.py fails if it is not this Python's own.
 */

const LOWER = new Map<number, string>((raw.lower as [number, string][]).map(([cp, low]) => [cp, low]));
const CASED = raw.cased as [number, number][];
const IGNORABLE = raw.case_ignorable as [number, number][];
const SIGMA = 0x3a3;

function within(ranges: [number, number][], cp: number): boolean {
  let lo = 0;
  let hi = ranges.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (cp < ranges[mid][0]) hi = mid - 1;
    else if (cp > ranges[mid][1]) lo = mid + 1;
    else return true;
  }
  return false;
}

function finalSigma(cps: number[], i: number): boolean {
  let j = i - 1;
  while (j >= 0 && within(IGNORABLE, cps[j])) j -= 1;
  if (j < 0 || !within(CASED, cps[j])) return false;
  j = i + 1;
  while (j < cps.length && within(IGNORABLE, cps[j])) j += 1;
  return j === cps.length || !within(CASED, cps[j]);
}

/** `text.lower()` as Python 3.13 gives it. Worked in code points, as Python's str is. */
export function pyLower(text: string): string {
  const cps = Array.from(text, (c) => c.codePointAt(0) as number);
  let out = '';
  for (let i = 0; i < cps.length; i += 1) {
    const cp = cps[i];
    if (cp === SIGMA) out += finalSigma(cps, i) ? '\u03c2' : '\u03c3';
    else out += LOWER.get(cp) ?? String.fromCodePoint(cp);
  }
  return out;
}
