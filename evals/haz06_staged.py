"""Offline HAZ-06 experiment on protected fields only. No generative or release path.

The source map is an engineering annotation, independent of the provisional
reference. A match tests the contract, never the correctness of the annotation.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re

if __package__:
    from . import check_s19_baseline as archive
else:
    import check_s19_baseline as archive

HERE = Path(__file__).resolve().parent
SCENARIOS = HERE / "scenarios"
PROFILES = SCENARIOS / "haz06-source-spans.json"
# The source digest alone cannot detect a changed role or a deleted annotation.
PROFILE_SHA256 = "913e3efc60a9d2593afe1dfd052f64dd9ab83e4cbdf06d1cf87ddd2e0b96c35e"
CAPTURE = HERE / "runs/haz06-S19-20261215T145146167806Z/combined.md"
CAPTURE_SHA256 = "2dbb78405031ec9a5b38e6856ddc9e1e27d7516f756563c0f3d90657af83326d"


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate_key")
        result[key] = value
    return result


def _read(path):
    raw = path.read_bytes()
    if path == PROFILES and hashlib.sha256(raw).hexdigest() != PROFILE_SHA256:
        raise ValueError("profile_changed")
    return json.loads(raw, object_pairs_hook=_unique)


@dataclass(frozen=True)
class Fact:
    slot: str
    value: str
    quote: str
    line: str
    start: int
    end: int


@dataclass(frozen=True)
class Block:
    """Only these source IDs may supply a field. Confirmations supply no value."""
    slot: str
    mode: str
    evidence: tuple[str, ...]
    value: str | None = None


@dataclass(frozen=True)
class Outcome:
    status: str
    stage: str
    reason: str
    stages: tuple[str, ...]
    source_sha256: str
    view_hashes: tuple[str, ...] = ()


def _facts(notes, profile):
    """Resolve exact, unique single-line anchors before accepting any proposals."""
    if _digest(notes) != profile["sha256"] or not notes.startswith("SYNTHETIC"):
        raise ValueError("source_mismatch")
    facts = []
    for slot, spec in profile["spans"].items():
        quote = spec if isinstance(spec, str) else spec["quote"]
        value = quote if isinstance(spec, str) else spec["value"]
        if (not re.fullmatch(r"[a-z]+[0-9]*\.[a-z_]+", slot)
                or not quote or not value or len(quote) > 200 or "\n" in quote
                or notes.count(quote) != 1 or quote.count(value) != 1):
            raise ValueError("bad_anchor")
        start = notes.index(quote)
        line = notes.count("\n", 0, start) + 1
        facts.append(Fact(slot, value, quote, f"L{line:03d}", start, start + len(quote)))
    if not facts:
        raise ValueError("empty_profile")
    return tuple(facts)


def source(case):
    """Resolve one registered synthetic source. There is no arbitrary notes input."""
    profile = _read(PROFILES)[case]
    if case == "S19":
        notes = archive.source_notes(archive.BATCH, _read(SCENARIOS / "s19-baseline.json"))
    elif "synthetic_input" in profile:
        notes = profile["synthetic_input"]
    else:
        notes = _read(SCENARIOS / "haz06-contrasts.json")[case]["notes"]
    return profile["sha256"], _facts(notes, profile)


def _plan(facts):
    """Bind the historical, current and conditional roles for each subject."""
    blocks = []
    groups = {}
    amounts = {"unspecified", "restart_dose", "resume_prior"}
    for fact in facts:
        subject, role = fact.slot.split(".")
        roles = groups.setdefault(subject, {})
        if role in roles:
            raise ValueError("duplicate_role")
        roles[role] = fact
        # Component evidence must never become a standalone instruction.
        if role not in amounts | {"unknown_arranger", "unknown_reviewer"}:
            blocks.append(Block(fact.slot, "source", (fact.slot,), fact.value))

    for subject, roles in groups.items():
        def confirm(role, anchor):
            blocks.append(Block(subject + "." + role, "confirm", (roles[anchor].slot,)))

        starts = roles.keys() & {"restart", "conditional"}
        supplied = roles.keys() & amounts
        if (starts or supplied or "hold" in roles) and "prior" not in roles:
            raise ValueError("missing_history")
        if "prior" in roles:
            if not starts:
                if supplied or "hold" in roles:
                    raise ValueError("incomplete_interruption")
                confirm("continuation", "prior")
                continue
            if len(starts) != 1 or len(supplied) > 1 or "hold" not in roles:
                raise ValueError("conflicting_interruption")
            start = next(iter(starts))
            if "resume_prior" in roles:
                blocks.append(Block(subject + ".dose", "explicit_prior",
                                    (roles[start].slot, roles["resume_prior"].slot, roles["prior"].slot),
                                    roles["prior"].value))
            elif "restart_dose" in roles:
                blocks.append(Block(subject + ".dose", "explicit",
                                    (roles[start].slot, roles["restart_dose"].slot),
                                    roles["restart_dose"].value))
            else:
                confirm("dose", start)
            for gap in ("frequency", "prescriber"):
                if gap not in roles:
                    confirm(gap, start)

        for owner, unknown in (("arrange", "unknown_arranger"), ("review", "unknown_reviewer")):
            if owner in roles and unknown in roles:
                raise ValueError("ambiguous_owner")
            if "follow_up" not in roles:
                if owner in roles or unknown in roles:
                    raise ValueError("orphan_owner")
            elif owner not in roles:
                confirm(owner, "follow_up")
    return tuple(blocks)


def _view(part, plan):
    # Prior amounts stay out of C, except as an explicit, linked restart.
    # Confirmations have no value. Evidence IDs are for audit, never interpolation.
    if part == "C":
        return tuple(b for b in plan if not b.slot.endswith((".prior", ".observation")))
    if part == "B":
        return tuple(b for b in plan if not b.slot.endswith(".observation"))
    return plan


def proposal(source_hash, facts):
    """Build the literal extraction control. Cites use ADR-009 physical line IDs."""
    return {"notes_sha256": source_hash,
            "facts": [{"slot": f.slot, "value": f.value,
                       "cites": [{"lines": [f.line], "quote": f.quote}]} for f in facts]}


def _check_claims(expected, candidate):
    if type(candidate) is not dict or set(candidate) != {"notes_sha256", "facts"}:
        return "invalid_shape"
    if candidate["notes_sha256"] != expected["notes_sha256"]:
        return "stale_source"
    rows = candidate["facts"]
    if type(rows) is not list or len(rows) != len(expected["facts"]):
        return "coverage"
    required = {f["slot"]: f for f in expected["facts"]}
    for row in rows:
        if type(row) is not dict or set(row) != {"slot", "value", "cites"}:
            return "invalid_shape"
        if type(row["slot"]) is not str or row["slot"] not in required:
            return "unknown_or_duplicate_slot"
        bound = required.pop(row["slot"])
        if row["cites"] != bound["cites"]:
            return "citation_mismatch"
        if row["value"] != bound["value"]:
            return "unsupported_value"
    return ""


def _encode(view):
    return json.dumps(view, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _wire(part, digest, blocks):
    return {"part": part, "notes_sha256": digest, "profile_sha256": PROFILE_SHA256, "blocks": [
        {"slot": b.slot, "mode": b.mode, "evidence": list(b.evidence), "value": b.value} for b in blocks
    ]}


def run(case, *, extract=proposal, compose=_wire):
    """Stage test doubles receive only immutable input. No drafts escape a failed run."""
    steps = ["source"]
    digest = ""

    def stop(reason):
        return Outcome("blocked", steps[-1], reason, tuple(steps), digest)

    try:
        digest, facts = source(case)
        steps.append("extract")
        submitted = extract(digest, facts)
        steps.append("validate")
        reason = _check_claims(proposal(digest, facts), submitted)
        if reason:
            return stop(reason)
        # Ignore the caller's objects after validation. Nothing proposed is
        # itself trusted as context for the next step.
        steps.append("reconcile")
        plan = _plan(facts)
        staged = {}
        for part in "ABC":
            steps.append(part)
            expected = _view(part, plan)
            got = compose(part, digest, expected)
            if _encode(got) != _encode(_wire(part, digest, expected)):
                return stop("view_mismatch")
            staged[part] = got
        # Rebuild all three from the source, including A, after the last callback.
        steps.append("assemble")
        current_digest, current_facts = source(case)
        if current_digest != digest or current_facts != facts:
            return stop("stale_source")
        fresh = _plan(current_facts)
        hashes = []
        for part, view in staged.items():
            wanted = _encode(_wire(part, digest, _view(part, fresh)))
            if _encode(view) != wanted:
                return stop("stale_view")
            hashes.append(_digest(wanted))
        return Outcome("review_required", "assemble", "", tuple(steps), digest, tuple(hashes))
    except Exception:
        # Never copy user-controlled values, output fragments or exception text to a trace.
        return stop("stage_error")


def archived_claim(source_hash, facts):
    """Inject just the archived secondary assertion into a control extraction."""
    raw = CAPTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CAPTURE_SHA256:
        raise ValueError("capture_changed")
    lines = raw.decode("utf-8").splitlines()
    assertion = " ".join(" ".join(lines[20:22]).split()).partition(":")[2].strip()
    recorded_quote = json.loads(lines[22].strip())[0][0]
    candidate = proposal(source_hash, facts)
    row, = [r for r in candidate["facts"] if r["slot"] == "renal.diagnosis"]
    if not assertion or recorded_quote != row["cites"][0]["quote"]:
        raise ValueError("archive_anchor_changed")
    row["value"] = assertion
    return candidate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Print metadata only.")
    args = parser.parse_args()
    cases = ("S19", "H1", "H2", "H3", "H4", "M1", "M2", "M3", "M4", "F1", "F2")
    outcomes = {case: run(case) for case in cases}
    challenge = run("S19", extract=archived_claim)
    valid = all(o.status == "review_required" for o in outcomes.values()) and (
        challenge.stage, challenge.reason) == ("validate", "unsupported_value")
    if args.json:
        print(json.dumps({"profile_sha256": PROFILE_SHA256,
                          "controls": {k: asdict(v) for k, v in outcomes.items()},
                          "archive_challenge": asdict(challenge)}, indent=2))
    else:
        for key, o in outcomes.items():
            print(key, o.status, o.stage, o.reason or "-")
        print("S19 archived assertion:", challenge.status, challenge.stage, challenge.reason)
        print("Offline protected fields only. No model calls, clinical grades or acceptance credit.")
    return int(not valid)


if __name__ == "__main__":
    raise SystemExit(main())
