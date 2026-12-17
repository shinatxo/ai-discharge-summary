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
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "generate"))

from pipeline import orchestrate, protected  # noqa: E402
from pipeline.schemas import FIELD_NAMES  # noqa: E402

CHECK_SECONDS = 5
CONTROLS = ROOT / "evals" / "scenarios" / "adr014-controls.json"
MANIFEST = CONTROLS.with_name("adr014-manifest.json")
# Review this file and its digest together. The checker never updates either.
MANIFEST_SHA256 = "eee931b45cb33862ca5458952286ca23e12cfbeeea350aa2927c90e2642d8419"
# Independently expected number of clinician-only null tasks per accepted control.
POSITIVE = {
    "H1": 0, "H2": 0, "H3": 0, "H4": 0, "M1": 3, "M2": 2, "M3": 2, "M4": 2,
    "F1": 0, "F2": 2, "Mixed": 3, "Gaps": 2, "Unseen": 3,
    "Silent": 0, "Held": 0, "InpatientHold": 1, "TwoGaps": 4, "TwoRestarts": 6, "Listed": 0,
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
    "NegatedHistory": "unsupported_source", "PossibleHistory": "unsupported_source",
    "UncertainHistory": "unsupported_source", "UnrecordedHistory": "unsupported_source",
    "NegatedTask": "unsupported_source", "NegatedGap": "unsupported_source",
    "UncertainItem": "unsupported_source", "UnknownTask": "unsupported_source",
    "UnknownEvent": "unsupported_source", "InpatientAsList": "missing_role",
    "DispositionAsList": "unmapped", "UnsupportedStatus": "protected_mismatch",
    "OmittedInstruction": "missing_role",
}


def case_wire(case):
    """Fixture status is an independent assertion, never inferred from row count."""
    return wire(case["claims"], case["discharge_status"])


def wire(claims, discharge_status="not_documented"):
    """Supply the step-2 facts plus a separate offline-only instruction channel."""
    if any(type(row) is not list or len(row) not in (3, 4) for row in claims):
        raise ValueError("invalid_claim")
    sections = {c[0] for c in claims}
    facts, instructions = [], []
    for section, line, quote, *override in claims:
        row = {"value": (override or [quote])[0],
               "cites": [{"lines": [f"L{line:03d}"], "quote": quote}]}
        if section == "instructions":
            instructions.append(row)
        else:
            facts.append({"section": section, **row})
    return {
        "field_status": [{"field": n, "status": "documented" if n in sections else "not_documented"}
                         for n in FIELD_NAMES],
        "facts": facts,
        "discharge_status": discharge_status,
        **({"instructions": instructions} if instructions else {}),
        "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                  "changed": "not_documented", "cites": []},
        "age_group": "not_documented", "suspicious_text": [],
    }


class MemoryTrace:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class _CheckedTrace:
    """Count acknowledged writes even on the best-effort failure path."""

    def __init__(self):
        self.sink = MemoryTrace()
        self.acknowledged = 0

    @property
    def items(self):
        return self.sink.items

    def put(self, item):
        self.sink.put(item)
        self.acknowledged += 1


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_key")
    return obj


def _manifest_entry(name, case):
    """Bind the proposed extraction and the expectation before running the validator."""
    fields = {"notes", "input_sha256", "claims", "discharge_status"}
    if name in POSITIVE:
        fields.add("expected_plan_sha256")
        if not re.fullmatch("[0-9a-f]{64}", case.get("expected_plan_sha256", "")):
            raise ValueError("missing_plan_digest")
        expected = {"plan_sha256": case["expected_plan_sha256"], "slot_count": len(case["claims"]),
                    "confirmation_count": POSITIVE[name]}
    else:
        expected = {"error_code": REJECTIONS[name]}
    if case.keys() != fields or hashlib.sha256(case["notes"].encode()).hexdigest() != case["input_sha256"]:
        raise ValueError("invalid_control")
    # Retain the original row order and overrides as well as the exact step input.
    proposal = json.dumps({"claims": case["claims"], "wire": case_wire(case)},
                          sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return {"input_sha256": case["input_sha256"], "proposal_sha256": hashlib.sha256(proposal.encode()).hexdigest(),
            "expected": expected}


def read_controls():
    cases = json.loads(CONTROLS.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    if (type(cases) is not dict or POSITIVE.keys() & REJECTIONS.keys()
            or cases.keys() != POSITIVE.keys() | REJECTIONS.keys()):
        raise ValueError("control_set_changed")
    raw = MANIFEST.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("manifest_changed")
    frozen = json.loads(raw, object_pairs_hook=_unique)
    actual = {"schema": 1, "rules": protected.RULES,
              "controls": {name: _manifest_entry(name, case) for name, case in cases.items()}}
    if not _same(frozen, actual):
        raise ValueError("manifest_mismatch")
    return cases


def _same(left, right):
    """Compare metadata without treating false as a zero count."""
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True)


def _matches(name, case, result, failures, items, *, job_id, before, after):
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
                or result["plan_sha256"] != case["expected_plan_sha256"]
                or type(result["slot_count"]) is not int or result["slot_count"] != len(case["claims"])
                or type(result["confirmation_count"]) is not int
                or result["confirmation_count"] != POSITIVE[name]):
            return False
    else:
        failure = orchestrate.Failure(step, expected, 0, 0, 0, None)
        if result is not None or not _same([asdict(f) for f in failures], [asdict(failure)]):
            return False

    *steps, meta = items
    # An internally consistent trace can still belong to a previous invocation.
    job = "GEN#" + job_id
    digest = hashlib.sha256(case["notes"].encode()).hexdigest()
    if digest != case["input_sha256"] or not re.fullmatch("GEN#offline-[0-9a-f]{32}", job):
        return False

    # Independently bracket the run. Trace timestamps truncate to milliseconds.
    # The execution deadline is enforced separately on the monotonic clock.
    start = datetime.fromisoformat(meta["started_at"])
    end = datetime.fromisoformat(meta["completed_at"])
    earliest = datetime.fromtimestamp(before, UTC)
    latest = datetime.fromtimestamp(after, UTC)
    tolerance = timedelta(milliseconds=1)
    if (start.tzinfo != UTC or end.tzinfo != UTC or latest < earliest
            or not earliest - tolerance <= start <= end <= latest
            or (end - start).total_seconds() >= CHECK_SECONDS):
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
    # Serial steps cannot overlap beyond the timestamp precision.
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


def main(*, now=time.monotonic, wall=time.time):
    try:
        controls = read_controls()
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        print("invalid_manifest")
        return 1
    print("manifest_sha256", MANIFEST_SHA256)
    correct = True
    seen = set()
    for name, case in controls.items():
        failures, trace = [], _CheckedTrace()
        job_id = "offline-" + uuid.uuid4().hex
        deadline = now() + CHECK_SECONDS
        before = wall()
        result = orchestrate.check_source(
            case["notes"], input_sha256=case["input_sha256"], wire=case_wire(case),
            trace=trace, deadline=deadline, now=now, wall=wall, job_id=job_id,
            on_failure=failures.append)
        after = wall()
        expected = REJECTIONS.get(name)
        try:
            valid = (trace.acknowledged == 4 and job_id not in seen and now() < deadline
                     and _matches(name, case, result, failures, trace.items,
                                  job_id=job_id, before=before, after=after)
                     and now() < deadline)
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            valid = False
        seen.add(job_id)
        if not valid:
            correct = False
            print(name, "invalid_evidence")
            continue
        if expected:
            print(name, protected.STEP, expected)
        else:
            print(name, json.dumps(result, sort_keys=True))
    print("Offline source check only. No generation or acceptance credit.")
    return 0 if correct else 1


if __name__ == "__main__":
    raise SystemExit(main())
