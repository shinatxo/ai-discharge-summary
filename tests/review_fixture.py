"""An invented generation for the review-gate tests (W10). Nothing here comes from a
scenario, a saved batch or any real record: the notes, the drugs ("zyxoprine" does not
exist) and every value were made up for these tests.

`released(...)` runs the REAL orchestrator with canned outputs for the steps before 8a
(the four model steps and the code steps that read the notes) and the real 5b, 8a and 8b.
So the documents, the hashes and the `stored` block are exactly what the worker would
put in ResultsTable — scrubbed by `orchestrate.scrub` as in production.

`seed(...)` writes the GEN# row with the dispatcher's own item builder and the RES# item
and the audit flip with the worker's own functions.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src" / "generate"))

from pipeline import run_step  # noqa: E402
from pipeline import orchestrate as O  # noqa: E402
from pipeline.reconcile import reconciliation_check  # noqa: E402
from pipeline.schemas import FIELD_NAMES  # noqa: E402

USER = "1682f284-bf41-7032-aa6b-cognito00sub"
OTHER_USER = "9999f284-bf41-7032-aa6b-cognito00sub"
JOB = "01HZZZAAAAAAAAAAAAAAAAAAAA"
AUDIT = "discharge-audit-audit"
RESULTS = "discharge-audit-results"

# Sentinel words that must never reach the audit table or a log line.
SENTINEL_DRUG = "zyxoprine"
SENTINEL_EDIT = "quvalimab"
SENTINEL_LABEL = "BED-7-QQ"

LINES = {
    "L001": "58F admitted with cough and fever.",
    "L002": "CXR: right lower lobe consolidation.",
    "L003": "Treated with oral amoxicillin.",
    "L004": "DH: ramipril 5mg OD, zyxoprine 10mg ON, paracetamol 1g QDS.",
    "L005": "TTO: amoxicillin 500mg TDS 5/7, ramipril 2.5mg OD.",
    "L006": "Plan: home today. GP to recheck U&E in 1 week.",
}
ADVICE_LINE = "Advised: return to A&E if breathing gets worse."
LANGUAGE_LINE = "Needs a Polish interpreter for all discussions."


def notes_of(lines: dict) -> str:
    return "\n".join(lines[k] for k in sorted(lines))


def _field(name, status="not_documented", *values):
    return {"status": status, "items": [{"fact_id": f"{name}.{i}", "value": v, "citation_status": "verified"}
                                        for i, v in enumerate(values)]}


def _cite(line, quote):
    return {"lines": [line], "quote": quote, "verified": True, "reason": None}


def advice_quotes(advice) -> list[str]:
    """`advice` as `released` takes it: False (none documented), True (the one invented line),
    or the quote(s) the notes are to hold: a string, or a list of them (one note line each)."""
    if advice is True:
        return ["return to A&E if breathing gets worse"]
    if isinstance(advice, str):
        return [advice]
    return list(advice or [])


def facts(*, contradiction=None, advice=False) -> dict:
    fields = {n: _field(n) for n in FIELD_NAMES}
    fields.update({
        "age_sex": _field("age_sex", "documented", "58-year-old woman"),
        "presenting_complaint": _field("presenting_complaint", "documented", "Cough and fever"),
        "diagnosis_primary": _field("diagnosis_primary", "documented", "Right lower lobe pneumonia"),
        "key_investigations": _field("key_investigations", "documented", "CXR: right lower lobe consolidation"),
        "treatment": _field("treatment", "documented", "Oral amoxicillin"),
        "follow_up": _field("follow_up", "documented", "GP to recheck U&E in 1 week"),
        "gp_actions": _field("gp_actions", "documented", "Recheck U&E in 1 week"),
    })
    contradictions = []
    if contradiction is not None:
        contradictions.append({"fact_id": "contradictions.0", "value": "Ramipril dose differs between lines",
                               "citation_status": "verified", "cites": contradiction})
    advice_items = [{"fact_id": f"documented_advice.{i}", "value": "Return if breathing worsens",
                     "citation_status": "verified", "cites": [_cite(f"L{7 + i:03d}", quote)]}
                    for i, quote in enumerate(advice_quotes(advice))]
    return {"fields": fields, "contradictions": contradictions, "documented_advice": advice_items,
            "age_group": "adult",
            "medications": {"pre_admission": [], "discharge": [], "discharge_status": "listed"},
            "resus": {"status_documented": "not_documented"}}


def reconciliation(status="listed") -> dict:
    def entry(i, drug, tag, basis, dose, freq, *, previous=None, conflict=False, verified=True,
              failsafe=None, dh=None, dis=None):
        return {"entry_id": f"reconciliation.{i}", "drug": drug, "tag": tag, "basis": basis, "dose": dose,
                "route": None, "frequency": freq, "previous": previous, "conflict": conflict,
                "dh_cites": dh or [], "discharge_cites": dis or [],
                "citation_status": "verified" if verified else "citation_unverified",
                "reason": None if verified else "failsafe_unsupported", "checks": [], "failsafe": failsafe}
    entries = [
        entry(0, "amoxicillin", "new", "documented", "500mg", "TDS",
              dis=[_cite("L005", "amoxicillin 500mg TDS 5/7")]),
        entry(1, "ramipril", "decreased", "documented", "2.5mg", "OD", previous={"dose": "5mg", "frequency": None},
              conflict=True, dh=[_cite("L004", "ramipril 5mg OD")], dis=[_cite("L005", "ramipril 2.5mg OD")]),
        entry(2, SENTINEL_DRUG, "continued", "inferred_from_dh", "10mg", "ON",
              dh=[_cite("L004", "zyxoprine 10mg ON")]),
        entry(3, "paracetamol", "continued", "documented", "1g", "QDS", verified=False,
              failsafe={"action": "marked_unverified", "reasons": ["documented_cite_not_naming_drug"],
                        "model": {}},
              dh=[_cite("L004", "paracetamol 1g QDS")]),
    ]
    # What 5a itself would return for this status and these entries (its own function).
    return {"reconciliation": entries, "discharge_status": status,
            "reconciliation_check": reconciliation_check(status, entries),
            "dh_lines_unreconciled": [], "counts": {"entries": len(entries)}, "call": {"attempts": 1}}


def _sec(i, part, heading, text, ids=(), unverified=()):
    return {"section_id": f"sections.{i}", "part": part, "heading": heading, "fact_ids": list(ids),
            "text": text, "unverified_fact_ids": list(unverified)}


def composition(*, unverified_treatment=False, held=False) -> dict:
    a = [("presenting_complaint", "Cough and fever.", ["presenting_complaint.0"]),
         ("diagnosis", "Primary: right lower lobe pneumonia.", ["diagnosis_primary.0"]),
         ("key_investigations", "CXR showed right lower lobe consolidation.", ["key_investigations.0"]),
         ("treatment", "Treated with an oral antibiotic.", ["treatment.0"]),
         ("resuscitation_status", "{{RESUS}}", []), ("medications", "{{MEDICATIONS}}", []),
         ("allergies", "Not documented", []), ("follow_up", "GP to recheck U&E in 1 week.", ["follow_up.0"]),
         ("gp_actions", "- Recheck U&E in 1 week.", ["gp_actions.0"]), ("safety_net", "{{SAFETY_NET}}", []),
         ("vte_assessment", "Not documented", [])]
    b = [("opening", "A 58-year-old woman was admitted with cough and fever.", ["age_sex.0"]),
         ("admission_summary", "CXR showed consolidation; an oral antibiotic was given.", ["treatment.0"]),
         ("diagnosis", "Right lower lobe pneumonia.", ["diagnosis_primary.0"]),
         ("resuscitation_status", "{{RESUS}}", []), ("medications", "{{MEDICATIONS}}", []),
         ("gp_actions", "- Recheck U&E in 1 week.", ["gp_actions.0"]),
         ("follow_up", "GP to recheck U&E in 1 week.", ["follow_up.0"]), ("safety_net", "{{SAFETY_NET}}", [])]
    secs = [_sec(i, "part_a", h, t, ids) for i, (h, t, ids) in enumerate(a)]
    secs += [_sec(len(a) + i, "part_b", h, t, ids) for i, (h, t, ids) in enumerate(b)]
    if unverified_treatment:
        secs[3]["unverified_fact_ids"] = ["treatment.0"]
    checks, held_back = [], []
    if held:
        # 8a prints the "Held back" pointer where a section is missing and step 6 says it
        # was held: PART A's treatment, and PART B's GP actions (which also shows the box in B).
        secs = [s for s in secs if (s["part"], s["heading"]) not in
                (("part_a", "treatment"), ("part_b", "gp_actions"))]
        checks = [{"check": "section_held_back", "part": "part_a", "heading": "treatment"},
                  {"check": "section_held_back", "part": "part_b", "heading": "gp_actions"}]
        held_back = [{"fact_id": "gp_actions.0", "field": "gp_actions"}]
    return {"sections": secs, "held_back": held_back, "checks": checks, "counts": {}, "age_group": "adult"}


def patient_version() -> dict:
    return {"audience": "adult", "checks": [], "counts": {}, "sections": [
        {"section_id": "c_sections.0", "heading": "why_in_hospital", "source_ids": ["sections.0", "sections.1"],
         "text": "You came in with a cough and a fever. You had a chest infection."},
        {"section_id": "c_sections.1", "heading": "what_we_did", "source_ids": ["sections.3"],
         "text": "We gave you antibiotic tablets."},
        {"section_id": "c_sections.2", "heading": "medicines", "source_ids": [], "text": "{{MEDICATIONS}}"},
        {"section_id": "c_sections.3", "heading": "next_steps", "source_ids": ["sections.7"],
         "text": "Your GP will check your blood test in 1 week."},
        {"section_id": "c_sections.4", "heading": "safety_net", "source_ids": [], "text": "{{SAFETY_NET}}"}]}


RESUS = {"route": "absent", "forced": "no", "status": "not_documented", "changed": "not_documented",
         "cited_lines": [], "rendered": "RESUSCITATION STATUS\nNot documented."}
RESUS_DOCUMENTED = dict(RESUS, route="documented", status="for_resuscitation",
                        rendered="RESUSCITATION STATUS\nFor resuscitation (documented).")


class TraceList:
    def __init__(self):
        self.items = []

    def put(self, item):
        json.dumps(item)
        self.items.append(item)


def wire_of(f: dict) -> dict:
    """Step 2's output for the canned step 3 output `f`: the record_facts wire form whose
    contradictions are the ones `f` checked, as step 2 wrote them. The orchestrator decides each
    contradiction's kind on step 2's output (Codex re-check 1 on PR #34, re-check 3), so the two
    must agree, as they always do when step 3 runs. Only the contradictions are read from it."""
    return {"field_status": [{"field": n, "status": "not_documented"} for n in FIELD_NAMES],
            "facts": [{"section": "contradictions", "value": c["value"],
                       "cites": [{"lines": ci["lines"], "quote": ci["quote"]} for ci in c["cites"]]}
                      for c in f["contradictions"]],
            "discharge_status": "listed", "age_group": "adult", "suspicious_text": [],
            "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                      "changed": "not_documented", "cites": []}}


def released(*, contradiction=None, advice=False, unverified_treatment=False, status="listed",
             recon=None, language=False, held=False, resus_documented=False,
             generated_on="2026-12-04", composition_=None, patient=None):
    """Run the orchestrator on the invented generation. Returns (outcome, notes, trace).

    `advice`: see `advice_quotes`. `composition_` and `patient` replace step 6's and step 7's
    canned output (model prose a test wrote), where a test needs prose of its own."""
    lines = dict(LINES)
    if advice is True:
        lines["L007"] = ADVICE_LINE
    elif advice:
        assert not language or len(advice_quotes(advice)) == 1, "L008 is the language line"
        lines.update({f"L{7 + i:03d}": "Advised: " + quote for i, quote in enumerate(advice_quotes(advice))})
    if language:
        lines["L008"] = LANGUAGE_LINE
    f = facts(contradiction=contradiction, advice=advice)
    canned = {
        "guard_input": {"line_count": len(lines), "lines": lines, "flags": []},
        "extract_facts": {"facts": wire_of(f)},
        "validate_facts": {"facts": f},
        "retrieve_evidence": {"language": [{"line": "L008"}] if language else [],
                              "medication": [{"line": "L004"}, {"line": "L005"}]},
        "route_resus": dict(RESUS_DOCUMENTED if resus_documented else RESUS),
        "reconcile_medications": recon if recon is not None else reconciliation(status),
        "compose_clinical": (composition_ if composition_ is not None
                             else composition(unverified_treatment=unverified_treatment, held=held)),
        "compose_patient": patient if patient is not None else patient_version(),
    }

    def runner(name, inp, *, ctx=None):
        if name in canned:
            return copy.deepcopy(canned[name])
        return run_step(name, inp, ctx=ctx)       # the real 5b, 8a and 8b

    notes = notes_of(lines)
    fails, trace = [], TraceList()
    outcome = O.run(notes, generation_id=JOB, clients={90: None, 60: None}, model_id="invented-model",
                    trace=trace, deadline=time.monotonic() + 200, generated_on=generated_on,
                    on_failure=fails.append, step_runner=runner)
    assert outcome.ok, fails
    return outcome, notes, trace


def seed(fake_ddb, dispatcher_app, worker_app, outcome, notes, *, user=USER, job=JOB) -> None:
    """GEN# (pending, by the dispatcher's builder), then the worker's claim, RES# write and
    audit flip — the rows a completed generation really has."""
    item = dispatcher_app._pending_job_item(
        user_sub=user, job_id=job, now="2026-12-04T10:00:00+00:00",
        input_hash=hashlib.sha256(notes.encode("utf-8")).hexdigest(),
        output_type="summary,gp_letter,patient", idempotency_key="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    fake_ddb.items[(AUDIT, item["PK"]["S"], item["SK"]["S"])] = item
    assert worker_app._claim(user, job, outcome.pipeline_version) == "claimed"
    assert worker_app._write_results(user, job, outcome) == "written"
    assert worker_app._flip_complete(user, job, outcome) == "complete"


def contract_query(review_app) -> dict:
    """The one query the review function takes, as API Gateway gives it (payload 2.0): what the screen of the
    function's own version sends with every review request (ADR-013, "The version check")."""
    number = str(review_app.CONTRACT)
    return {"rawQueryString": f"contract={number}", "queryStringParameters": {"contract": number}}


def with_number(review_app, body):
    """A decision's body with the number in it too, as that screen sends it. A body that says what its number is,
    and one that is not an object, is left as it is."""
    return {"contract": review_app.CONTRACT, **body} if isinstance(body, dict) else body


def gen_row(fake_ddb, *, user=USER, job=JOB):
    return fake_ddb.items[(AUDIT, f"USER#{user}", f"GEN#{job}")]


def res_row(fake_ddb, *, user=USER, job=JOB):
    return fake_ddb.items[(RESULTS, f"USER#{user}", f"RES#{job}")]


def rev_rows(fake_ddb, *, user=USER, job=JOB) -> dict:
    return {k[2]: v for k, v in fake_ddb.items.items()
            if k[0] == AUDIT and k[1] == f"USER#{user}" and k[2].startswith(f"REV#{job}#")}
