"""Offline ADR-014 controls. No notes argument, model client or generation."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "generate"))

from pipeline import orchestrate  # noqa: E402
from pipeline.schemas import FIELD_NAMES  # noqa: E402

CONTROLS = ROOT / "evals" / "scenarios" / "adr014-controls.json"
POSITIVE = {"H1", "H2", "H3", "H4", "M1", "M2", "M3", "M4", "F1", "F2", "Mixed", "Gaps", "Unseen"}
REJECTIONS = {"Ambiguous": "ambiguous_source", "Conflict": "unsupported_source",
              "Unsupported": "unsupported_source", "Omitted": "missing_role",
              "Substitution": "unsupported_value"}


def wire(claims):
    """Construct the proposed step-2 wire solely from a fixture's claims."""
    if any(type(row) is not list or len(row) not in (3, 4) for row in claims):
        raise ValueError("invalid_claim")
    sections = {c[0] for c in claims}
    return {
        "field_status": [{"field": n, "status": "documented" if n in sections else "not_documented"}
                         for n in FIELD_NAMES],
        "facts": [{"section": section, "value": (override or [quote])[0],
                   "cites": [{"lines": [f"L{line:03d}"], "quote": quote}]}
                  for section, line, quote, *override in claims],
        "discharge_status": "listed" if "discharge" in sections else "not_documented",
        "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                  "changed": "not_documented", "cites": []},
        "age_group": "not_documented", "suspicious_text": [],
    }


class MemoryTrace:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_key")
    return obj


def read_controls():
    cases = json.loads(CONTROLS.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if cases.keys() != POSITIVE | REJECTIONS.keys():
        raise ValueError("control_set_changed")
    return cases


def main():
    controls = read_controls()
    correct = True
    for name, case in controls.items():
        failures, trace = [], MemoryTrace()
        result = orchestrate.check_source(
            case["notes"], input_sha256=case["input_sha256"], wire=wire(case["claims"]),
            trace=trace, deadline=time.monotonic() + 5, on_failure=failures.append)
        expected = REJECTIONS.get(name)
        if failures:
            failure, = failures
            correct &= (result is None and failure.step == "validate_protected_facts"
                        and failure.code == expected)
            print(name, failure.step, failure.code)
        else:
            correct &= result is not None and expected is None
            print(name, json.dumps(result, sort_keys=True))
    print("Offline source check only. No generation or acceptance credit.")
    return 0 if correct else 1


if __name__ == "__main__":
    raise SystemExit(main())
