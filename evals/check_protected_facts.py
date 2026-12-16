"""Offline ADR-014 controls. No notes argument, model client or generation."""
from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "generate"))

from pipeline import orchestrate, protected  # noqa: E402
from pipeline.schemas import FIELD_NAMES  # noqa: E402

CHECK_SECONDS = 5
CONTROLS = ROOT / "evals" / "scenarios" / "adr014-controls.json"
# Independently expected number of clinician-only null tasks per accepted control.
POSITIVE = {
    "H1": 0, "H2": 0, "H3": 0, "H4": 0, "M1": 3, "M2": 2, "M3": 2, "M4": 2,
    "F1": 0, "F2": 2, "Mixed": 3, "Gaps": 2, "Unseen": 3,
    "Silent": 0, "Held": 0, "InpatientHold": 1, "TwoGaps": 4, "TwoRestarts": 6,
}
REJECTIONS = {
    "Ambiguous": "ambiguous_source", "Conflict": "unsupported_source",
    "Unsupported": "unsupported_source", "Omitted": "missing_role",
    "Substitution": "unsupported_value",
    "UnknownArrange": "unsupported_source", "UnknownReview": "unsupported_source",
    "UnknownPrescriber": "unsupported_source", "TwoTasks": "ambiguous_source",
    "TwoTasksReversed": "ambiguous_source", "SplitRoles": "ambiguous_source",
    "TwoTasksMissing": "ambiguous_source", "ConflictingOwner": "unsupported_source",
    "TwoHolds": "ambiguous_source", "TwoConditions": "ambiguous_source",
    "UnscopedDetails": "ambiguous_source", "UnscopedPrescriber": "ambiguous_source",
    "OrphanDetail": "unsupported_source",
}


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
    if POSITIVE.keys() & REJECTIONS.keys() or cases.keys() != POSITIVE.keys() | REJECTIONS.keys():
        raise ValueError("control_set_changed")
    return cases


def _same(left, right):
    """Compare metadata without treating false as a zero count."""
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True)


def _matches(name, case, result, failures, items):
    """Require agreement of callback, return value and the complete offline trace.

    META alone is insufficient. It can still say complete when a late write
    has already failed the check, or be absent after an expected rejection.
    """
    step = protected.STEP
    expected = REJECTIONS.get(name)
    if expected is None:
        if (failures or not isinstance(result, dict)
                or set(result) != {"rules", "plan_sha256", "slot_count", "confirmation_count"}
                or result["rules"] != protected.RULES
                or not re.fullmatch("[0-9a-f]{64}", result["plan_sha256"])
                or type(result["slot_count"]) is not int or result["slot_count"] != len(case["claims"])
                or type(result["confirmation_count"]) is not int
                or result["confirmation_count"] != POSITIVE[name]):
            return False
    else:
        failure = orchestrate.Failure(step, expected, 0, 0, 0, None)
        if result is not None or not _same([asdict(f) for f in failures], [asdict(failure)]):
            return False

    *steps, meta = items
    job = meta["PK"]
    digest = hashlib.sha256(case["notes"].encode()).hexdigest()
    if digest != case["input_sha256"] or not re.fullmatch("GEN#offline-[0-9a-f]{32}", job):
        return False

    # Use the monotonic clock for the deadline. Wall times must also be coherent.
    start = datetime.fromisoformat(meta["started_at"])
    end = datetime.fromisoformat(meta["completed_at"])
    if start.tzinfo != UTC or end.tzinfo != UTC or not 0 <= (end - start).total_seconds() <= CHECK_SECONDS:
        return False
    ttl = orchestrate.trace_ttl(start.timestamp())
    if not _same(meta, {
        "PK": job, "SK": "META", "outcome_of": "source_check", "trace_schema_version": 2,
        "pipeline_version": orchestrate.pipeline_version(), "model_id": "offline",
        "generated_on": "offline", "started_at": start.isoformat(timespec="milliseconds"),
        "completed_at": end.isoformat(timespec="milliseconds"), "ttl": ttl,
        "status": "failed" if expected else "complete", "failed_step": step if expected else None,
        "error_code": expected, "notes_sha256": digest, "line_count": len(case["notes"].splitlines()),
        "model_calls": 0, "input_tokens": 0, "output_tokens": 0, "requests": [],
    }):
        return False

    previous = earliest_end = start
    # Serial steps cannot overlap. Allow 1 ms for truncation and clock sampling.
    tolerance = timedelta(milliseconds=1)
    prefix = (("01", "guard_input"), ("03", "validate_facts"), ("03a", step))
    for item, (seq, step_name) in zip(steps, prefix, strict=True):
        when = datetime.fromisoformat(item["started_at"])
        latency = item["latency_ms"]
        if (when.tzinfo != UTC or not previous <= when <= end
                or type(latency) is not int or not 0 <= latency <= CHECK_SECONDS * 1000):
            return False
        if when + tolerance < earliest_end:
            return False
        previous = when
        earliest_end = when + timedelta(milliseconds=latency)
        error = expected if step_name == step else None
        if not _same(item, {
            "PK": job, "SK": f"STEP#{seq}#{step_name}#A1", "seq": seq, "step_name": step_name,
            "kind": "code", "attempt": 1, "started_at": when.isoformat(timespec="milliseconds"),
            "latency_ms": latency, "ttl": ttl, "input": {"notes_sha256": digest, "rules": protected.RULES},
            "status": "failed" if error else "ok", "error_code": error,
            "output": result if step_name == step else None,
        }):
            return False
    return earliest_end <= end + tolerance


def main(*, now=time.monotonic):
    controls = read_controls()
    correct = True
    seen = set()
    for name, case in controls.items():
        failures, trace = [], MemoryTrace()
        deadline = now() + CHECK_SECONDS
        result = orchestrate.check_source(
            case["notes"], input_sha256=case["input_sha256"], wire=wire(case["claims"]),
            trace=trace, deadline=deadline, now=now, on_failure=failures.append)
        expected = REJECTIONS.get(name)
        try:
            valid = (now() < deadline and _matches(name, case, result, failures, trace.items)
                     and trace.items[-1]["PK"] not in seen)
        except (KeyError, TypeError, ValueError, OverflowError):
            valid = False
        if not valid:
            correct = False
            print(name, "invalid_evidence")
            continue
        seen.add(trace.items[-1]["PK"])
        if expected:
            print(name, protected.STEP, expected)
        else:
            print(name, json.dumps(result, sort_keys=True))
    print("Offline source check only. No generation or acceptance credit.")
    return 0 if correct else 1


if __name__ == "__main__":
    raise SystemExit(main())
