"""Offline ADR-009 scheduling contract. Invented controls only, no pipeline imports.

Step 3 groups statements by section. For these ten fixtures only, independent
annotations supply the allowed roles. No authority comes from the extracted
value, positional ID, coverage count or a successful citation check alone.
"""
from dataclasses import dataclass

from . import haz06_staged as staged

CASES = ("H1", "H2", "H3", "H4", "M1", "M2", "M3", "M4", "F1", "F2")
FIELDS = (
    "age_sex", "specialty", "legal_status", "weight", "admission_date", "discharge_date",
    "presenting_complaint", "diagnosis_primary", "diagnosis_secondary", "diagnosis_background",
    "key_investigations", "treatment", "risk_assessment", "allergies", "follow_up", "gp_actions",
    "vte_assessment",
)
# Transport sections in the fixtures. A background statement may be negative.
# Only the bound slot, never its section name, determines its meaning.
SECTIONS = {
    "event.admission": "presenting_complaint",
    "background.history": "diagnosis_background",
    "background.undocumented": "diagnosis_background",
    "background.uncertain": "diagnosis_background",
    "background.excluded": "diagnosis_background",
    "task.gp_action": "gp_actions",
    "task.follow_up": "follow_up",
    "task.arrange": "follow_up",
    "task.review": "follow_up",
    "task.unknown_arranger": "follow_up",
    "task.unknown_reviewer": "follow_up",
    "item.prior": "medications.pre_admission",
    "item.hold": "medications.discharge",
    "item.conditional": "medications.discharge",
    "item.unspecified": "medications.discharge",
    "item.restart_dose": "medications.discharge",
    "item.resume_prior": "medications.discharge",
}


class Rejected(Exception):
    """Only fixed reason codes cross the simulation boundary."""


def _require(condition, code="invalid_shape"):
    if not condition:
        raise Rejected(code)


def _keys(obj, *names):
    _require(type(obj) is dict and obj.keys() == set(names))


def _source(case, guard):
    _require(case in CASES, "unregistered")
    profile = staged._read(staged.PROFILES)[case]
    notes = profile.get("synthetic_input")
    if notes is None:
        notes = staged._read(staged.SCENARIOS / "haz06-contrasts.json")[case]["notes"]
    facts = staged._facts(notes, profile)
    lines = {f"L{i:03d}": line for i, line in enumerate(notes.splitlines(), 1)}
    # Canonical JSON distinguishes True from 1. These controls have no flags.
    expected = {"notes_sha256": profile["sha256"], "lines": lines, "flags": [],
                "line_count": len(lines)}
    _require(staged._encode(guard) == staged._encode(expected), "source_mismatch")
    _require(all(f.quote in lines[f.line] for f in facts), "source_mismatch")
    return profile["sha256"], facts


def _groups(grouped):
    _keys(grouped, "fields", "medications", "resus", "age_group", "documented_advice",
          "contradictions", "suspicious_text")
    _keys(grouped["fields"], *FIELDS)
    for name, field in grouped["fields"].items():
        _keys(field, "status", "items", "field_check")
        status = "documented" if field["items"] else "not_documented"
        _require(field["field_check"] == "ok" and field["status"] == status, "field_status")
        yield name, field["items"]
    meds = grouped["medications"]
    _keys(meds, "pre_admission", "discharge", "discharge_status", "medications_check")
    status = "listed" if meds["discharge"] else "not_documented"
    _require(meds["medications_check"] == "ok" and meds["discharge_status"] == status,
             "medication_status")
    for name in ("pre_admission", "discharge"):
        yield "medications." + name, meds[name]
    # No side channel is populated in this corpus. Never silently drop one.
    empty = {"form_or_discussion_documented": False, "status_documented": "not_documented",
             "changed": "not_documented", "cites": [], "fact_id": "resus",
             "citation_status": "verified", "reason": None}
    _require(staged._encode(grouped["resus"]) == staged._encode(empty)
             and grouped["age_group"] == "not_documented"
             and all(grouped[k] == [] for k in ("documented_advice", "contradictions",
                                                "suspicious_text")), "unmapped")


def _bind(facts, validated):
    _keys(validated, "facts", "counts", "uncited_lines")
    remaining = {(SECTIONS[f.slot], f.line, f.quote): f for f in facts}
    _require(len(remaining) == len(facts), "ambiguous_anchor")
    for section, items in _groups(validated["facts"]):
        _require(type(items) is list)
        for i, item in enumerate(items):
            _keys(item, "value", "fact_id", "cites", "citation_status", "reason")
            _require(item["fact_id"] == f"{section}.{i}", "bad_id")
            _require(item["citation_status"] == "verified" and item["reason"] is None,
                     "unverified")
            cites = item["cites"]
            _require(type(cites) is list and len(cites) == 1, "citation")
            cite = cites[0]
            _keys(cite, "lines", "quote", "verified", "reason")
            ids = cite["lines"]
            _require(cite["verified"] is True and cite["reason"] is None
                     and type(ids) is list and len(ids) == 1, "citation")
            fact = remaining.pop((section, ids[0], cite["quote"]), None)
            _require(fact is not None, "unmapped")
            _require(item["value"] == fact.value, "unsupported_value")
    _require(not remaining, "missing_role")
    # Every fixture is one line with exactly one cite per role.
    counts = {"cites_total": len(facts), "cites_verified": len(facts), "items_unverified": 0,
              "fields_inconsistent": 0, "medications_inconsistent": 0}
    _require(validated["uncited_lines"] == [] and
             staged._encode(counts) == staged._encode(validated["counts"]), "coverage")


@dataclass(frozen=True)
class Request:
    source_sha256: str
    profile_sha256: str
    part: str
    blocks: tuple[staged.Block, ...]


def _requests(case, guard, validated):
    digest, facts = _source(case, guard)
    _bind(facts, validated)
    plan = staged._plan(facts)

    def request(part, blocks):
        return Request(digest, staged.PROFILE_SHA256, part, tuple(blocks))

    # Step 6 reserves references only. Values and raw citations stay out.
    # Step 7 would receive ordinary A prose only. There is none in these
    # protected-only fixtures, so its stand-in gets a scheduling token.
    meds = request("5a", (b for b in plan if b.slot.startswith("item.")))
    refs = request("6", (b if b.mode == "confirm" else staged.Block(b.slot, "ref", (b.slot,))
                         for b in plan
                         if not b.slot.startswith("item.")))
    return meds, refs, request("7", ())


def simulate(case, guard, validated, *, executor, worker):
    """Exercise submission order with test doubles that echo immutable requests.

    Only the real integration would run 3b/4/5b, render text or write traces.
    No draft, input, worker response or exception text is returned.
    """
    try:
        meds, refs, patient = _requests(case, guard, validated)
    except Rejected as exc:
        return str(exc)
    except Exception:
        return "validation_error"

    try:
        a = executor.submit(worker, "reconcile_medications", meds)
        b = executor.submit(worker, "compose_clinical", refs)
        joined = a.result(), b.result()
        if joined != (meds, refs):
            return "join_mismatch"
        if _requests(case, guard, validated) != (meds, refs, patient):
            return "stale_plan"
        c = executor.submit(worker, "compose_patient", patient)
        if c.result() != patient:
            return "patient_mismatch"
        if _requests(case, guard, validated) != (meds, refs, patient):
            return "stale_plan"
    except Rejected:
        return "stale_plan"
    except Exception:
        return "stage_error"
    return "review_required"
