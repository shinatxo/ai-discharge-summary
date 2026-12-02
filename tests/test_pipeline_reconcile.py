"""Step 5a — reconcile_medications (ADR-009 row 5a): the record_reconciliation
schema and tool, the m0.2 prompt, and the step through run_step with a fake
Bedrock. No AWS.

The notes below are invented for these tests (four drugs, one conflict) — not
a canary scenario. Steps 1, 3 and 3b run for real on them, so 5a gets exactly
the input shape it gets in the pipeline.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src" / "generate"))

from pipeline import STEPS, StepContext, StepError, run_step  # noqa: E402
from pipeline import reconcile as R  # noqa: E402
from pipeline.schemas import (FIELD_NAMES, RECON_TAGS, record_reconciliation_schema,  # noqa: E402
                              shape_errors)
from test_pipeline_schema import limit_violations  # noqa: E402

NOTES = "\n".join([
    "Day 1 70F admitted with fast AF.",
    "DH: bisoprolol 2.5mg OD, ramipril 5mg OD",
    "Warfarin 3mg OD",
    "Plan: bisoprolol up to 5mg OD. Start digoxin 125mcg OD.",
    "TTO: warfarin 5mg OD",
    "Pharmacy reconciliation: warfarin 4mg OD",
    "",
])


def _cite(lines, quote):
    return {"lines": lines, "quote": quote}


def _wire_facts(discharge_status="listed", extra_pre=()):
    facts = [
        {"section": "pre_admission", "value": "bisoprolol 2.5mg OD", "cites": [_cite(["L002"], "bisoprolol 2.5mg OD")]},
        {"section": "pre_admission", "value": "ramipril 5mg OD", "cites": [_cite(["L002"], "ramipril 5mg OD")]},
        {"section": "pre_admission", "value": "warfarin 3mg OD", "cites": [_cite(["L003"], "Warfarin 3mg OD")]},
        *extra_pre,
        {"section": "discharge", "value": "bisoprolol 5mg OD", "cites": [_cite(["L004"], "bisoprolol up to 5mg OD")]},
        {"section": "discharge", "value": "digoxin 125mcg OD", "cites": [_cite(["L004"], "digoxin 125mcg OD")]},
        {"section": "contradictions", "value": "warfarin dose differs between TTO and pharmacy",
         "cites": [_cite(["L005"], "warfarin 5mg OD"), _cite(["L006"], "warfarin 4mg OD")]},
    ]
    return {
        "field_status": [{"field": n, "status": "not_documented"} for n in FIELD_NAMES],
        "facts": facts, "discharge_status": discharge_status,
        "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                  "changed": "not_documented", "cites": []},
        "age_group": "adult", "suspicious_text": [],
    }


def _inputs(**kw):
    g = run_step("guard_input", {"notes": NOTES})
    v = run_step("validate_facts", {"facts": _wire_facts(**kw), "lines": g["lines"]})
    ev = run_step("retrieve_evidence", {"facts": v["facts"], "lines": g["lines"], "flags": g["flags"]})
    return {"lines": g["lines"], "facts": v["facts"], "evidence": ev}


def _drug(drug, tag, cites, basis="documented", dose="", route="", frequency="OD",
          previous_dose="", previous_frequency="", conflict=False):
    return {"drug": drug, "cites": cites, "tag": tag, "basis": basis, "dose": dose, "route": route,
            "frequency": frequency, "previous_dose": previous_dose,
            "previous_frequency": previous_frequency, "conflict": conflict}


def _c(role, lines, quote):
    return {"role": role, "lines": lines, "quote": quote}


def _good():
    return {"drugs": [
        _drug("bisoprolol", "increased", [_c("dh", ["L002"], "bisoprolol 2.5mg OD"),
                                          _c("discharge", ["L004"], "bisoprolol up to 5mg OD")],
              dose="5mg", previous_dose="2.5mg", previous_frequency="OD"),
        _drug("ramipril", "continued", [_c("dh", ["L002"], "ramipril 5mg OD")],
              basis="inferred_from_dh", dose="5mg"),
        _drug("warfarin", "increased", [_c("dh", ["L003"], "Warfarin 3mg OD"),
                                        _c("discharge", ["L005"], "warfarin 5mg OD"),
                                        _c("discharge", ["L006"], "warfarin 4mg OD")],
              previous_dose="3mg", conflict=True),
        _drug("digoxin", "new", [_c("discharge", ["L004"], "digoxin 125mcg OD")], dose="125mcg"),
    ]}


def _response(payload=None, stop="tool_use", name="record_reconciliation"):
    return {"output": {"message": {"role": "assistant", "content": [
                {"toolUse": {"toolUseId": "t1", "name": name,
                             "input": payload if payload is not None else _good()}}]}},
            "stopReason": stop,
            "usage": {"inputTokens": 5200, "outputTokens": 700,
                      "cacheReadInputTokens": 1700, "cacheWriteInputTokens": 0},
            "metrics": {"latencyMs": 8100}}


class FakeBedrock:
    def __init__(self, *script):
        self.script = list(script)
        self.requests = []

    def converse(self, **kw):
        self.requests.append(copy.deepcopy(kw))
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _ctx(fake, **kw):
    sleeps = kw.pop("sleeps", [])
    return StepContext(bedrock=fake, model_id="anthropic.claude-sonnet-4-6",
                       sleep=sleeps.append, jitter=lambda a, b: (a + b) / 2, **kw)


def _run(payload=None, inp=None, **kw):
    return run_step("reconcile_medications", inp or _inputs(), ctx=_ctx(FakeBedrock(_response(payload)), **kw))


def _by_drug(out):
    return {e["drug"]: e for e in out["reconciliation"]}


# --- schema ----------------------------------------------------------------------

def test_schema_is_inside_bedrocks_limits_and_annex_c2():
    assert limit_violations(record_reconciliation_schema()) == []


def test_schema_is_small_and_has_the_cite_shape_once():
    # W2 part 2: the grammar grows with the number of places a shape occurs.
    dumped = json.dumps(record_reconciliation_schema())
    assert len(dumped) <= 1500
    assert dumped.count('"role": {') == 1 and dumped.count('"quote": {') == 1


def test_evidence_comes_before_the_values():
    # The model fills the schema in order: cites first, then what is read from them.
    props = list(record_reconciliation_schema()["properties"]["drugs"]["items"]["properties"])
    assert props == ["drug", "cites", "tag", "basis", "dose", "route", "frequency",
                     "previous_dose", "previous_frequency", "conflict"]


def test_tags_cover_every_gold_tag():
    gold_tags = {d["tag"] for p in (ROOT / "evals" / "gold").glob("*.json")
                 for d in json.loads(p.read_text())["medications"]["drugs"]}
    assert gold_tags <= set(RECON_TAGS)


def test_tool_is_strict_forced_and_uses_the_schema():
    cfg = R.tool_config()
    spec = cfg["tools"][0]["toolSpec"]
    assert len(cfg["tools"]) == 1 and spec["name"] == R.TOOL_NAME == "record_reconciliation"
    assert spec["strict"] is True and cfg["toolChoice"] == {"tool": {"name": R.TOOL_NAME}}
    assert spec["inputSchema"] == {"json": record_reconciliation_schema()}
    assert set(spec) == {"name", "description", "inputSchema", "strict"}
    assert not re.search(r"\bL\d{3}\b|\d", R.TOOL_DESCRIPTION)


# --- prompt ----------------------------------------------------------------------

def test_prompt_is_cacheable_and_carries_no_composing():
    text, _ = R.system_prompt()
    assert len(text) > 4096 and "## SYSTEM PROMPT" not in text
    for gone in ("PART A", "PART B", "PART C", "GP LETTER"):
        assert gone not in text


def test_every_schema_name_and_value_is_explained_in_the_prompt():
    text = R.system_prompt()[0]
    names = ["record_reconciliation", "drug", "cites", "tag", "basis", "dose", "route", "frequency",
             "previous_dose", "previous_frequency", "conflict", "role", "dh", "discharge", "lines",
             "quote", "documented", "inferred_from_dh", *RECON_TAGS]
    assert [n for n in names if f"`{n}`" not in text] == []


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()                         # rules and notes wrap across lines


SCENARIO_FILES = [ROOT / "src" / "canary" / "scenarios.json", *sorted((ROOT / "evals" / "scenarios").glob("*.md"))]

# m0.2 (2 Dec 2026): the new rules' own phrases, fixes 1 (S17), 3 (B6) and 4 (S15). The
# wording has no example (CSO decision D2), so these phrases are pinned instead: each must
# be in the prompt and in none of the scenario files. "regimen" alone is not on the list:
# it is a rule word, and S9's notes use it.
M02_PHRASES = (
    # fix 1
    "one entry per drug also when the notes write several drugs together as one",
    "each of those drugs that belongs on the list",
    "one quote that names them all may be the `discharge` cite of each",
    "a product the notes name as one item stays one entry",
    "never split it into ingredients the notes do not name",
    # fix 3
    "different values for the drug's dose, or for its frequency",
    "leave only the field whose values differ",
    "record the other fields as the notes write them",
    # fix 4
    "a drug, a pack of medicines or the rest of a course",
    "the patient is given to use after discharge is a discharge drug",
    "even when only the narrative mentions it and no tto list includes it",
    "the pack is the entry",
    "and name no drug in it",
)
# The scenarios' own words for the three cases, and the wording CSO decisions D1 (fix 2, a
# regimen's class term) and D2 (fix 3's example) took out.
M02_ABSENT = ("rescue", "supplied", "clarithromycin", "amoxicillin", "pylori", "eradication", "warfarin",
              "dapt", "ticagrelor", "aspirin", "antiplatelet", "dual", "at home",
              "class term", "same frequency", "two different doses")


def test_m02_phrases_are_in_the_prompt_and_clear_of_the_scenarios():
    text = _flat(R.system_prompt()[0])
    scenarios = "\n".join(_flat(p.read_text(encoding="utf-8")) for p in SCENARIO_FILES)
    assert len(SCENARIO_FILES) == 4
    assert [p for p in M02_PHRASES if p not in text] == []
    assert [p for p in M02_PHRASES if p in scenarios] == []


def test_m02_carries_no_scenario_wording_and_no_dropped_rule():
    text = _flat(R.system_prompt()[0])
    assert [w for w in M02_ABSENT if w in text] == []


# --- the step ---------------------------------------------------------------------

def test_registered_as_05a_model_step():
    s = STEPS["reconcile_medications"]
    assert (s.seq, s.kind) == ("05a", "model")
    seqs = [st.seq for st in STEPS.values()]
    assert seqs == sorted(seqs)


def test_without_ctx_fails_closed():
    with pytest.raises(StepError) as e:
        run_step("reconcile_medications", _inputs())
    assert e.value.code == "no_client"


def test_happy_path_groups_verifies_and_copies_status():
    out = _run()
    d = _by_drug(out)
    assert list(d) == ["bisoprolol", "ramipril", "warfarin", "digoxin"]
    b = d["bisoprolol"]
    assert (b["tag"], b["dose"], b["route"], b["frequency"]) == ("increased", "5mg", None, "OD")
    assert b["previous"] == {"dose": "2.5mg", "frequency": "OD"}
    assert [c["lines"] for c in b["dh_cites"]] == [["L002"]] and [c["lines"] for c in b["discharge_cites"]] == [["L004"]]
    assert d["ramipril"]["basis"] == "inferred_from_dh" and d["ramipril"]["discharge_cites"] == []
    w = d["warfarin"]
    assert w["conflict"] is True and w["dose"] is None and len(w["discharge_cites"]) == 2
    assert all(e["citation_status"] == "verified" and e["checks"] == [] for e in out["reconciliation"])
    assert out["discharge_status"] == "listed" and out["reconciliation_check"] == "ok"
    assert out["dh_lines_unreconciled"] == []
    assert out["counts"] == {"entries": 4, "cites_total": 7, "cites_verified": 7, "entries_unverified": 0,
                             "entries_flagged": 0, "dh_lines_unreconciled": 0}
    c = out["call"]
    assert (c["input_tokens"], c["output_tokens"], c["cache_read_tokens"], c["latency_ms"]) == (5200, 700, 1700, 8100)
    assert c["prompt_sha256"] == R.system_prompt()[1] and c["attempts"] == 1
    assert [e["entry_id"] for e in out["reconciliation"]] == [f"reconciliation.{i}" for i in range(4)]


def test_unverified_citation_is_flagged_kept_and_never_repaired():
    p = _good()
    p["drugs"][3]["cites"][0]["quote"] = "digoxin 250mcg OD"          # not what L004 says
    d = _by_drug(_run(p))["digoxin"]
    assert d["citation_status"] == "citation_unverified" and d["reason"] == "quote_not_found"
    assert d["discharge_cites"][0]["quote"] == "digoxin 250mcg OD"     # kept as written
    assert d["dose"] == "125mcg"                                       # the entry stays


def test_wrong_neighbouring_line_is_caught():
    p = _good()
    p["drugs"][3]["cites"][0]["lines"] = ["L005"]                       # the quote is on L004
    assert _by_drug(_run(p))["digoxin"]["reason"] == "quote_not_found"


def test_over_long_quote_is_dropped_not_truncated():
    p = _good()
    p["drugs"][3]["cites"][0]["quote"] = "x" * 201
    c = _by_drug(_run(p))["digoxin"]["discharge_cites"][0]
    assert (c["quote"], c["reason"]) == ("", "quote_too_long")


@pytest.mark.parametrize("change, drug, check", [
    (lambda p: p["drugs"][3].update(cites=[]), "digoxin", "missing_discharge_cite"),
    (lambda p: p["drugs"][0].update(cites=[p["drugs"][0]["cites"][1]]), "bisoprolol", "missing_dh_cite"),
    (lambda p: p["drugs"][1].update(tag="stopped"), "ramipril", "inferred_not_continued"),
    (lambda p: p["drugs"][2].update(cites=p["drugs"][2]["cites"][:2]), "warfarin", "conflict_one_side"),
    (lambda p: p["drugs"][0].update(previous_dose=""), "bisoprolol", "previous_missing"),
    (lambda p: p["drugs"][3].update(previous_dose="62.5mcg"), "digoxin", "previous_on_unchanged_tag"),
])
def test_checks_flag_and_never_fix(change, drug, check):
    p = _good()
    change(p)
    out = _run(p)
    e = _by_drug(out)[drug]
    assert check in e["checks"] and out["counts"]["entries_flagged"] >= 1
    assert len(out["reconciliation"]) == 4                              # nothing dropped


def test_duplicate_drug_is_flagged():
    p = _good()
    p["drugs"].append(copy.deepcopy(p["drugs"][3]))
    assert _run(p)["reconciliation"][4]["checks"] == ["duplicate_drug"]


def test_a_dropped_drug_history_line_is_reported_by_id():
    p = _good()
    del p["drugs"][2]                                                   # warfarin (L003) left out
    out = _run(p)
    assert out["dh_lines_unreconciled"] == ["L003"] and out["counts"]["dh_lines_unreconciled"] == 1


def test_a_drug_dropped_from_a_shared_line_is_not_detected_line_level_limit():
    # Honest limit, pinned: coverage is by LINE. Ramipril shares L002 with
    # bisoprolol, so leaving ramipril out is invisible here — D4 catches it.
    p = _good()
    del p["drugs"][1]
    assert _run(p)["dh_lines_unreconciled"] == []


# --- m0.2 fix 5: a pre-admission fact that states no drug ("DH: nil") ---------------------
#
# The class: dh_lines_unreconciled reported a line when the only pre-admission fact citing it
# names no drug — 20/90 on 27 Oct (S2, S3, S10, S18). The fix must stay fail safe: a fact
# qualifies only if it is verified (N1), its value (N2) and every quote (N3) are WHOLE no-drug
# statements, and no other pre-admission, discharge or contradiction fact cites the line,
# verified or not (N4). Each condition has a test below that fails without it.
#
# Invented notes (not a canary scenario), built to the e0.9 schema and prompt: step 2 has no
# status for the drug history (only for discharge), so it records "DH: nil" as an ordinary
# pre_admission fact whose value says no medication is taken, citing the nil line. Steps 1, 3
# and 3b run for real on them.

NIL_NOTES = "\n".join([
    "Day 1 41F admitted with left renal colic. PMH: asthma.",
    "DH: nil regular. NKDA.",
    "Own salbutamol inhaler PRN.",
    "Meds: nil regular, salbutamol PRN.",
    "TTO: tamsulosin 400mcg OD, paracetamol 1g QDS PRN.",
    "",
])
NIL_L002 = {"section": "pre_admission", "value": "No regular medications",
            "cites": [_cite(["L002"], "DH: nil regular")]}
NIL_L004 = {"section": "pre_admission", "value": "No regular medications",
            "cites": [_cite(["L004"], "Meds: nil regular")]}
SALBUTAMOL_L003 = {"section": "pre_admission", "value": "salbutamol inhaler PRN",
                   "cites": [_cite(["L003"], "salbutamol inhaler PRN")]}


def _nil_inputs(*facts):
    wire = {
        "field_status": [{"field": n, "status": "not_documented"} for n in FIELD_NAMES],
        "facts": [*facts,
                  {"section": "discharge", "value": "tamsulosin 400mcg OD",
                   "cites": [_cite(["L005"], "tamsulosin 400mcg OD")]},
                  {"section": "discharge", "value": "paracetamol 1g QDS PRN",
                   "cites": [_cite(["L005"], "paracetamol 1g QDS PRN")]}],
        "discharge_status": "listed",
        "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                  "changed": "not_documented", "cites": []},
        "age_group": "adult", "suspicious_text": [],
    }
    g = run_step("guard_input", {"notes": NIL_NOTES})
    v = run_step("validate_facts", {"facts": wire, "lines": g["lines"]})
    ev = run_step("retrieve_evidence", {"facts": v["facts"], "lines": g["lines"], "flags": g["flags"]})
    return {"lines": g["lines"], "facts": v["facts"], "evidence": ev}


def _nil_5a(salbutamol=True):
    drugs = [_drug("tamsulosin", "new", [_c("discharge", ["L005"], "tamsulosin 400mcg OD")], dose="400mcg"),
             _drug("paracetamol", "new", [_c("discharge", ["L005"], "paracetamol 1g QDS PRN")],
                   dose="1g", frequency="QDS PRN")]
    if salbutamol:
        drugs.append(_drug("salbutamol", "continued", [_c("dh", ["L003"], "salbutamol inhaler PRN")],
                           basis="inferred_from_dh", frequency="PRN"))
    return {"drugs": drugs}


def _unreconciled(*facts, salbutamol=True):
    return _run(_nil_5a(salbutamol), inp=_nil_inputs(*facts))["dh_lines_unreconciled"]


def test_no_drug_fact_line_is_not_reported():
    # m0.1 reported L002 here: the "DH: nil" false alarm
    assert _unreconciled(NIL_L002, SALBUTAMOL_L003) == []
    assert _unreconciled(NIL_L004, SALBUTAMOL_L003) == []


def test_dropped_dh_drug_beside_a_no_drug_fact_is_still_reported():
    # positive control: 5a leaves salbutamol (L003) out — still reported; L002 is not
    assert _unreconciled(NIL_L002, SALBUTAMOL_L003, salbutamol=False) == ["L003"]


def _fact(value, quote, verified=True):
    return {"value": value, "cites": [{"lines": ["L002"], "quote": quote, "verified": verified,
                                       "reason": None if verified else "quote_not_found"}],
            "citation_status": "verified" if verified else "citation_unverified", "reason": None}


NO_DRUG_YES = ("DH: nil", "DH: nil regular", "DH: nil.", "Drug history: none", "Medication history: nil",
               "Regular medications: none", "No regular medications", "No medications", "Nil", "None",
               "Nil regular medications", "No regular medications (DH: nil)", "Takes no regular medications",
               "No regular medication", "No current medications", "No medications before admission",
               "No pre-admission medications")
NO_DRUG_NO = ("", "No regular medications other than salbutamol", "nil else", "DH: nil regular, salbutamol PRN",
              "No known drug allergies", "DH: not known", "Medications not documented",
              "Regular medications as before", "Continue regular medications", "regular medications",
              "No new medications", "No longer takes ramipril", "PMH: nil", "PMH: nil. DH: nil.",
              "DH: nil. NKDA.", "Nil by mouth", "salbutamol PRN", "aspirin 75mg OD", "Nil regular; PRN inhaler")


@pytest.mark.parametrize("text", NO_DRUG_YES)
def test_states_no_drug_accepts_a_whole_no_drug_statement(text):
    assert R.states_no_drug(_fact(text, text)) is True


@pytest.mark.parametrize("text", NO_DRUG_NO)
def test_states_no_drug_rejects_anything_more_or_else(text):
    # never a substring match: a statement that also names a drug, or says anything else, fails
    assert R.states_no_drug(_fact(text, text)) is False


def test_states_no_drug_needs_value_quote_and_verification_each():
    assert R.states_no_drug(_fact("No regular medications", "DH: nil regular")) is True
    assert R.states_no_drug(_fact("No regular medications", "DH: nil regular", verified=False)) is False
    assert R.states_no_drug(_fact("salbutamol PRN", "DH: nil regular")) is False
    assert R.states_no_drug(_fact("No regular medications", "salbutamol PRN")) is False


def test_value_naming_a_drug_keeps_the_line_reported():
    # N2: the quote is a no-drug statement, the value is not
    fact = dict(NIL_L002, value="No regular medications other than salbutamol")
    assert _unreconciled(fact, SALBUTAMOL_L003) == ["L002"]


def test_quote_beyond_the_no_drug_statement_keeps_the_line_reported():
    # N3: step 2 quoted all of L004 and recorded no salbutamol fact; the quote names a drug
    fact = {"section": "pre_admission", "value": "No regular medications",
            "cites": [_cite(["L004"], "Meds: nil regular, salbutamol PRN")]}
    assert _unreconciled(fact, SALBUTAMOL_L003) == ["L004"]


def test_unverified_no_drug_fact_is_not_trusted():
    # N1: a no-drug fact step 3 could not verify (its quote is not on L002) is not certain,
    # so the line it cites stays reported, even beside a verified one
    unverified = {"section": "pre_admission", "value": "No medications",
                  "cites": [_cite(["L002"], "Drug history: nil")]}
    inp = _nil_inputs(NIL_L002, unverified, SALBUTAMOL_L003)
    assert [i["citation_status"] for i in inp["facts"]["medications"]["pre_admission"]] == [
        "verified", "citation_unverified", "verified"]
    assert _run(_nil_5a(), inp=inp)["dh_lines_unreconciled"] == ["L002"]


OTHER_FACT_ON_L004 = {
    # not on L004 as quoted, so step 3 marks it unverified: it still counts
    "pre_admission_unverified": {"section": "pre_admission", "value": "salbutamol PRN",
                                 "cites": [_cite(["L004"], "salbutamol inhaler PRN")]},
    "discharge": {"section": "discharge", "value": "salbutamol PRN", "cites": [_cite(["L004"], "salbutamol PRN")]},
    "contradictions": {"section": "contradictions", "value": "drug history given as nil regular and as salbutamol PRN",
                       "cites": [_cite(["L004"], "Meds: nil regular"), _cite(["L003"], "salbutamol inhaler PRN")]},
}


@pytest.mark.parametrize("kind", sorted(OTHER_FACT_ON_L004))
def test_line_another_fact_cites_stays_reported(kind):
    # N4: a line that any other medication or contradiction fact cites is still reported
    other = OTHER_FACT_ON_L004[kind]
    inp = _nil_inputs(NIL_L004, SALBUTAMOL_L003, other)
    group = (inp["facts"]["contradictions"] if kind == "contradictions"
             else inp["facts"]["medications"][other["section"]])
    status = next(i["citation_status"] for i in group if i["value"] == other["value"])
    assert status == ("citation_unverified" if kind == "pre_admission_unverified" else "verified")
    assert _run(_nil_5a(), inp=inp)["dh_lines_unreconciled"] == ["L004"]


@pytest.mark.parametrize("status", ["not_documented", "none_required"])
def test_active_drugs_where_step_3_recorded_none_are_flagged(status):
    out = _run(inp=_inputs(discharge_status=status))
    assert out["discharge_status"] == status and out["reconciliation_check"] == "drugs_where_none_documented"


def test_only_stopped_or_withheld_where_none_documented_is_ok():
    p = {"drugs": [_drug("warfarin", "withheld", [_c("dh", ["L003"], "Warfarin 3mg OD"),
                                                  _c("discharge", ["L005"], "warfarin 5mg OD")], dose="3mg")]}
    assert _run(p, inp=_inputs(discharge_status="not_documented"))["reconciliation_check"] == "ok"


# --- the request --------------------------------------------------------------------

def test_request_shape_and_cache_point():
    fake = FakeBedrock(_response())
    inp = _inputs()
    run_step("reconcile_medications", inp, ctx=_ctx(fake, prompt_caching=True))
    req = fake.requests[0]
    assert req["toolConfig"] == R.tool_config()
    assert req["inferenceConfig"] == {"maxTokens": R.MAX_TOKENS, "temperature": 0}
    assert req["system"] == [{"text": R.system_prompt()[0]}, {"cachePoint": {"type": "default"}}]
    assert req["messages"] == [{"role": "user", "content": [
        {"text": R.user_text(inp["lines"], inp["facts"], inp["evidence"]["medication"])}]}]


def test_user_text_has_three_parts_and_only_verified_facts():
    bad = {"section": "pre_admission", "value": "aspirin 75mg OD", "cites": [_cite(["L003"], "aspirin 75mg OD")]}
    inp = _inputs(extra_pre=(bad,))
    text = R.user_text(inp["lines"], inp["facts"], inp["evidence"]["medication"])
    assert text.index("NOTES") < text.index("MEDICATION LINES") < text.index("EXTRACTED FACTS")
    assert all(f"{lid}: {inp['lines'][lid]}" in text for lid in inp["lines"])   # every line, in the notes part
    assert "aspirin" not in text                                         # its citation failed step 3
    assert "- warfarin dose differs between TTO and pharmacy [L005, L006]" in text
    assert "discharge_status: listed" in text


def test_contradiction_on_no_medication_line_is_left_out():
    inp = _inputs()
    inp["facts"]["contradictions"][0]["cites"] = [
        {"lines": ["L001"], "quote": "Day 1", "verified": True, "reason": None},
        {"lines": ["L007"], "quote": "", "verified": True, "reason": None}]
    text = R.user_text(inp["lines"], inp["facts"], inp["evidence"]["medication"])
    assert "differs" not in text


# --- failures -----------------------------------------------------------------------

def _missing_key():
    p = _good()
    del p["drugs"][0]["conflict"]
    return p


@pytest.mark.parametrize("resp, code", [
    (_response(stop="max_tokens"), "max_tokens"),
    ({"output": {"message": {"content": [{"text": "Here is the list"}]}}, "stopReason": "end_turn"}, "no_tool_call"),
    (_response(name="record_facts"), "no_tool_call"),
    (_response(stop="end_turn"), "unexpected_stop_reason"),
    (_response(payload=["not", "an", "object"]), "reconciliation_not_object"),
    (_response(payload=_missing_key()), "reconciliation_shape_invalid"),
    (_response(payload={"drugs": [dict(_good()["drugs"][0], tag="paused")]}), "reconciliation_shape_invalid"),
])
def test_response_failures_fail_closed(resp, code):
    with pytest.raises(StepError) as e:
        run_step("reconcile_medications", _inputs(), ctx=_ctx(FakeBedrock(resp)))
    assert e.value.code == code


def _bad_inputs():
    good = _inputs()
    out = [{}, dict(good, lines={}), dict(good, facts={}), dict(good, evidence={}),
           dict(good, evidence={"medication": [{"line": "L099"}]})]
    f = copy.deepcopy(good)
    del f["facts"]["contradictions"]
    return out + [f]


@pytest.mark.parametrize("inp", _bad_inputs())
def test_bad_input_fails_before_any_call(inp):
    fake = FakeBedrock()
    with pytest.raises(StepError) as e:
        run_step("reconcile_medications", inp, ctx=_ctx(fake))
    assert e.value.code == "bad_input" and fake.requests == []


def test_throttle_retried_twice_then_succeeds():
    sleeps = []
    t = ClientError({"Error": {"Code": "ThrottlingException", "Message": "m"}}, "Converse")
    fake = FakeBedrock(t, t, _response())
    out = run_step("reconcile_medications", _inputs(), ctx=_ctx(fake, sleeps=sleeps))
    assert out["call"]["attempts"] == 3 and sleeps == [25.0, 25.0]


def test_read_timeout_is_not_retried():
    fake = FakeBedrock(ReadTimeoutError(endpoint_url="https://bedrock-runtime"), _response())
    with pytest.raises(StepError) as e:
        run_step("reconcile_medications", _inputs(), ctx=_ctx(fake))
    assert e.value.code == "read_timeout" and len(fake.requests) == 1


def test_output_never_carries_the_line_index_or_uncited_note_text():
    out = _run()
    dumped = json.dumps(out)
    assert "lines" not in out
    assert "fast AF" not in dumped and "Pharmacy reconciliation" not in dumped
    assert shape_errors({"drugs": []}, record_reconciliation_schema()) == []
