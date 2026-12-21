"""Python's str.lower as data the SPA can compare with (Codex re-check 2 on PR #34, finding 6; decision 52, and the
plan approved in decision 58).

The review function compares medicine names as 5a does, `d["drug"].strip().lower()` (review_app._named_twice,
pipeline/reconcile.py:241), and the SPA's duplicate check while editing must give the same answer. JavaScript's
toLowerCase uses the runtime's own Unicode (Node 22.13: 16.0), and Python 3.13 its own (15.1.0): with the pair
QZ\\uA7CB and QZ\\u0264, Node calls them one name and Python two. So the SPA lower-cases from this table
(ui-spa/src/review/pyLower.ts), as notesHash.ts strips with Python's whitespace.

The table holds three things, each read from this Python's own str.lower, never from a Unicode data file:
  lower           every code point that str.lower changes, and what it becomes (one character or more);
  case_ignorable  the code points its final-sigma rule skips;
  cased           the code points that rule counts as cased, among the rest.
str.lower changes U+03A3 to the final sigma U+03C2 when a cased character precedes it and none follows it, case-
ignorable characters skipped either way (CPython, Objects/unicodeobject.c, handle_capital_sigma). The last two
sets are found by asking str.lower that question of each code point:
  X + U+03A3 ends in U+03C2        X is cased and not case-ignorable;
  "A" + X + U+03A3 ends in U+03C2  X is case-ignorable, or cased.

tests/test_py_lower_table.py builds the table again and fails if the file differs, so another Python's Unicode, or a
hand edit, cannot pass unseen. Write it with: python tests/build_py_lower.py --write
"""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "ui-spa" / "src" / "review" / "pyLower.json"
SIGMA, FINAL_SIGMA = "\u03a3", "\u03c2"


def _ranges(points: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for p in points:
        if out and out[-1][1] == p - 1:
            out[-1][1] = p
        else:
            out.append([p, p])
    return out


def table() -> dict:
    lower, ignorable, cased = [], [], []
    for cp in range(0x110000):
        ch = chr(cp)
        if ch.lower() != ch:
            lower.append([cp, ch.lower()])
        if (ch + SIGMA).lower().endswith(FINAL_SIGMA):
            cased.append(cp)
        elif ("A" + ch + SIGMA).lower().endswith(FINAL_SIGMA):
            ignorable.append(cp)
    return {
        "about": "Built by tests/build_py_lower.py from Python's own str.lower. Do not edit by hand.",
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "unicode": unicodedata.unidata_version,
        "lower": lower,
        "case_ignorable": _ranges(ignorable),
        "cased": _ranges(cased),
    }


def dumps(data: dict) -> str:
    """One entry a line, so that a change shows in a diff as the code points it changes."""
    def items(key: str) -> str:
        rows = [json.dumps(row, ensure_ascii=True, separators=(",", ":")) for row in data[key]]
        return f' "{key}": [\n' + ",\n".join(f"  {r}" for r in rows) + "\n ]"
    head = [f' "{k}": {json.dumps(data[k], ensure_ascii=True)}' for k in ("about", "python", "unicode")]
    return "{\n" + ",\n".join([*head, items("lower"), items("case_ignorable"), items("cased")]) + "\n}\n"


def py_lower(text: str, data: dict) -> str:
    """The SPA's pyLower, in Python, from the table alone: what tests/test_py_lower_table.py holds to str.lower."""
    mapped = {cp: low for cp, low in data["lower"]}

    def within(ranges: list[list[int]], cp: int) -> bool:
        return any(a <= cp <= b for a, b in ranges)

    def final(i: int) -> bool:
        j = i - 1
        while j >= 0 and within(data["case_ignorable"], ord(text[j])):
            j -= 1
        if j < 0 or not within(data["cased"], ord(text[j])):
            return False
        j = i + 1
        while j < len(text) and within(data["case_ignorable"], ord(text[j])):
            j += 1
        return j == len(text) or not within(data["cased"], ord(text[j]))

    return "".join((FINAL_SIGMA if final(i) else "\u03c3") if ch == SIGMA else mapped.get(ord(ch), ch)
                   for i, ch in enumerate(text))


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: python tests/build_py_lower.py --write")
    OUT.write_text(dumps(table()), encoding="utf-8")
