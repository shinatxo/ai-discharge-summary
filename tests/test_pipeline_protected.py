"""Offline ADR-014 prefix using the actual guard, step 3, registry and coordinator."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from itertools import permutations
import json
from pathlib import Path
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "evals"))
sys.path.insert(0, str(ROOT / "src" / "generate"))

import check_protected_facts as controls  # noqa: E402
from pipeline import StepError, orchestrate, protected, registry, run_step, trace_view  # noqa: E402

CASES = controls.read_controls()
STEP = "validate_protected_facts"


def payload(name, *, case=None):
    case = case or CASES[name]
    guard = run_step("guard_input", {"notes": case["notes"]})
    wire = controls.case_wire(case)
    instructions = wire.pop("instructions", [])
    v = run_step("validate_facts", {"facts": wire, "lines": guard["lines"]})
    return {"notes": case["notes"], "input_sha256": case["input_sha256"], "guard": guard,
            "validated": v, "instructions": instructions}


def rejected(inp, code):
    with pytest.raises(StepError) as exc:
        run_step(STEP, inp)
    assert exc.value.code == code


@pytest.mark.parametrize("name", sorted(CASES.keys() - controls.REJECTIONS.keys()))
def test_derive_roles_from_source_and_return_new_plan(name):
    inp = payload(name)
    before = deepcopy(inp)
    plan = run_step(STEP, inp)
    assert inp == before
    assert plan["facts"] == inp["validated"]["facts"]
    assert plan["facts"] is not inp["validated"]["facts"]
    assert len(plan["slots"]) == len(CASES[name]["claims"])
    for s in plan["slots"]:
        assert inp["guard"]["lines"][s["line"]][s["start"]:s["end"]] == s["quote"]
    assert all(c["value"] is None for c in plan["confirmations"])
    assert plan["notes_sha256"] == inp["input_sha256"]
    assert trace_view(plan) == protected.summary(plan)
    assert run_step(STEP, inp) == plan


@pytest.mark.parametrize("name,role", [("H1", "history"), ("H2", "undocumented"),
                                      ("H3", "uncertain"), ("H4", "excluded")])
def test_distinguish_background_state(name, role):
    assert [s["role"] for s in run_step(STEP, payload(name))["slots"]] == [
        "admission", role, "gp_action"]


def test_two_interruptions_keep_separate_subjects_and_confirmation_tasks():
    plan = run_step(STEP, payload("Mixed"))
    by_subject = {}
    for s in plan["slots"]:
        by_subject.setdefault(s["subject"], {})[s["role"]] = s["details"]
    first, second = [s for s in by_subject if s.startswith("item:")]
    assert by_subject[first]["prior"]["amount"] == 8
    assert by_subject[first]["conditional"]["comparator"] == ">"
    assert "restart_dose" not in by_subject[first]
    assert by_subject[second]["restart_dose"]["amount"] == 5
    assert by_subject[second]["frequency"]["hours"] == 6
    assert "restart" in by_subject[second]
    assert {(t["subject"], t["role"]) for t in plan["confirmations"]} == {
        (first, "dose"), (first, "frequency"), (first, "prescriber")}


@pytest.mark.parametrize("name", sorted(controls.POSITIVE))
def test_only_an_explicit_list_supplies_discharge_entries(name):
    inp = payload(name)
    plan = run_step(STEP, inp)
    assert plan["plan_sha256"] == CASES[name]["expected_plan_sha256"]
    meds = plan["facts"]["medications"]
    if name == "Listed":
        assert meds["discharge_status"] == "listed"
        assert [s["role"] for s in plan["slots"]] == ["listed_item", "listed_item"]
        assert [r["value"] for r in meds["discharge"]] == [s["quote"] for s in plan["slots"]]
        assert not plan["confirmations"]
    else:
        assert meds["discharge_status"] == "not_documented"
        assert not meds["discharge"]
    for s in plan["slots"]:
        if s["role"] == "hold":
            assert s["section"] == ("treatment" if s["details"]["timing"] == "during admission"
                                    else "instructions")
        elif s["role"] in {"restart", "conditional", "restart_dose", "resume_prior",
                            "unspecified", "frequency", "prescriber"}:
            assert s["section"] == "instructions"
    # All non-marker lines have evidence even when step 3 sees only ordinary facts.
    assert set(inp["validated"]["uncited_lines"]) <= {
        "L001", *(s["line"] for s in plan["slots"] if s["section"] == "instructions")}


def list_case(group, entries, *, list_first=False):
    """Recombine the synthetic fixtures on fresh lines with exact citations."""
    rows = entries + group if list_first else group + entries
    claims = [[section, i, text] for i, (section, _, text) in enumerate(rows, 1)]
    notes = "SYNTHETIC. " + "\n".join(row[2] for row in claims)
    return {"notes": notes, "input_sha256": hashlib.sha256(notes.encode()).hexdigest(),
            "claims": claims, "discharge_status": "listed"}


def immediate():
    # Complete second interruption in Mixed, with a different historical amount.
    return CASES["Mixed"]["claims"][7:13]


@pytest.mark.parametrize("list_first", [True, False])
@pytest.mark.parametrize("item", ["Lyric", "Vega", "Vireo", "Lumina"])
@pytest.mark.parametrize("listed", ["Lyric", "Vega", "Vireo", "Lumina"])
def test_list_corroboration_is_item_specific(item, listed, list_first, monkeypatch):
    def rename(rows, code):
        return [[s, line, text.replace("Lyric", code)] for s, line, text in rows]

    entries = rename(CASES["Listed"]["claims"][:1], listed)
    case = list_case(rename(immediate(), item), entries, list_first=list_first)
    result, failures, trace = check(None, monkeypatch, case=case)
    assert trace[-1]["model_calls"] == 0
    if item != listed:
        failure, = failures
        assert (result, failure.step, failure.code) == (None, STEP, "ambiguous_source")
        assert trace[-2]["output"] is None and trace[-1]["status"] == "failed"
        return
    plan = run_step(STEP, payload(None, case=case))
    assert not failures and result == protected.summary(plan)
    assert not plan["confirmations"]
    assert {slot["subject"] for slot in plan["slots"]} == {"item:" + item}
    assert [s["role"] for s in plan["slots"] if s["role"] != "listed_item"] == [
        "prior", "hold", "restart", "restart_dose", "frequency", "prescriber"]
    meds = plan["facts"]["medications"]
    assert meds["discharge_status"] == "listed"
    assert [r["value"] for r in meds["discharge"]] == [entries[0][2]]


@pytest.mark.parametrize("list_first", [True, False])
@pytest.mark.parametrize("fault", [
    "history_amount", "conflicting_amount", "duplicate", "conflicting_entry",
    "no_dose", "unspecified", "no_frequency", "no_prescriber", "no_authority",
    "prior_only", "conditional", "held", "duplicate_prior",
])
def test_mixed_list_cannot_supply_or_override_authority(fault, list_first):
    group = immediate()
    entries = deepcopy(CASES["Listed"]["claims"][:1])
    if fault in {"history_amount", "conflicting_amount"}:
        entries[0][2] = entries[0][2].replace("5", "13" if fault == "history_amount" else "9")
    elif fault in {"duplicate", "conflicting_entry"}:
        entries.append(entries[0].copy())
        if fault == "conflicting_entry":
            entries[1][2] = entries[1][2].replace("5", "9")
    elif fault in {"no_dose", "no_frequency", "no_prescriber"}:
        group.pop({"no_dose": 3, "no_frequency": 4, "no_prescriber": 5}[fault])
    elif fault == "unspecified":
        group[3] = CASES["M1"]["claims"][3]
    elif fault == "no_authority":
        group = CASES["InpatientHold"]["claims"]
    elif fault == "prior_only":
        group = group[:1]
    elif fault == "duplicate_prior":
        group = group[:1] + group
    else:
        group = CASES["M2" if fault == "conditional" else "Held"]["claims"]
        entries = CASES["Listed"]["claims"][1:]
    case = list_case(group, entries, list_first=list_first)
    rejected(payload(None, case=case), "ambiguous_source")


@pytest.mark.parametrize("list_first", [True, False])
def test_explicit_prior_link_only_matches_its_own_amount(list_first):
    group = immediate()
    group[3] = CASES["M4"]["claims"][3]
    entries = deepcopy(CASES["Listed"]["claims"])
    conflict = list_case(group, entries, list_first=list_first)
    rejected(payload(None, case=conflict), "ambiguous_source")
    entries[0][2] = entries[0][2].replace("5", "13")
    case = list_case(group, entries, list_first=list_first)
    plan = run_step(STEP, payload(None, case=case))
    link, = [s for s in plan["slots"] if s["role"] == "resume_prior"]
    assert link["subject"] == "item:Lyric"
    assert link["details"] == {"amount": 13, "linked_role": "prior"}
    assert len(plan["facts"]["medications"]["discharge"]) == 2
    assert not plan["confirmations"]


@pytest.mark.parametrize("list_first", [True, False])
@pytest.mark.parametrize("name,gaps", [
    ("InpatientHold", ["continuation"]), ("Held", []),
    ("M1", ["dose", "frequency", "prescriber"]),
])
def test_separate_item_does_not_change_disposition_or_tasks(name, gaps, list_first):
    entries = CASES["Listed"]["claims"]
    separate = entries[1:] if name == "InpatientHold" else entries[:1]
    case = list_case(CASES[name]["claims"], separate, list_first=list_first)
    plan = run_step(STEP, payload(None, case=case))
    prior, = [s for s in plan["slots"] if s["role"] == "prior"]
    listed, = [s for s in plan["slots"] if s["role"] == "listed_item"]
    assert listed["subject"] != prior["subject"]
    assert all(s["role"] != "restart" for s in plan["slots"])
    assert plan["confirmations"] == [
        {"subject": prior["subject"], "role": role, "value": None} for role in gaps]


@pytest.mark.parametrize("name", ["immediate", "conditional"])
@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_any_competing_hold_blocks_a_bare_restart_in_either_order(name, order):
    if name == "immediate":
        group, other = immediate(), CASES["InpatientHold"]["claims"]
    else:
        group, other = CASES["M2"]["claims"], CASES["Held"]["claims"]
    second = [[s, line, text.replace("Lyric", "Lumina").replace("Vega", "Lumina")]
              for s, line, text in other]
    blocks = [group, second, CASES["Listed"]["claims"][:1]]
    rows = [row for index in order for row in blocks[index]]
    rejected(payload(None, case=list_case(rows, [])), "ambiguous_source")


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_independent_timings_and_list_keep_their_own_evidence(order):
    conditional = CASES["M2"]["claims"] + immediate()[-2:]
    blocks = [immediate(), conditional, CASES["Listed"]["claims"][:1]]
    rows = [row for index in order for row in blocks[index]]
    plan = run_step(STEP, payload(None, case=list_case(rows, [])))
    assert not plan["confirmations"]
    assert {s["role"]: s["subject"] for s in plan["slots"]
            if s["role"] in {"restart", "conditional", "listed_item"}} == {
                "restart": "item:Lyric", "conditional": "item:Vega", "listed_item": "item:Lyric"}
    assert {s["subject"]: s["details"]["amount"] for s in plan["slots"]
            if s["role"] == "restart_dose"} == {"item:Lyric": 5, "item:Vega": 8}


def unlisted(rows):
    return {**list_case(rows, []), "discharge_status": "not_documented"}


@pytest.mark.parametrize("list_first", [True, False])
def test_prior_without_a_hold_stops_a_list_entry_of_equal_amount(list_first):
    """03A-X1 class 1. Each statement passes alone. Together they stop."""
    prior, entry = CASES["M2"]["claims"][:1], CASES["Listed"]["claims"][1:]
    assert prior[0][2].split(": ")[1] == entry[0][2].split(": ")[1]  # same item and amount
    alone = run_step(STEP, payload(None, case=unlisted(prior)))
    assert [c["role"] for c in alone["confirmations"]] == ["continuation"]
    assert not run_step(STEP, payload(None, case=list_case([], entry)))["confirmations"]
    rejected(payload(None, case=list_case(prior, entry, list_first=list_first)), "ambiguous_source")


@pytest.mark.parametrize("indirect_first", [True, False])
@pytest.mark.parametrize("name", ["immediate", "conditional"])
def test_indirect_amount_beside_a_second_detail_block_stops(name, indirect_first):
    """03A-X1 class 3. Only the indirect amount separates the stop from a pass."""
    blocks = {"immediate": immediate(), "conditional": CASES["M2"]["claims"] + immediate()[-2:]}
    direct = blocks.pop(name)
    other, = blocks.values()
    indirect = direct[:3] + CASES["M4"]["claims"][3:] + direct[4:]

    def ordered(group):
        return unlisted(group + other if indirect_first else other + group)

    assert not run_step(STEP, payload(None, case=ordered(direct)))["confirmations"]
    alone = run_step(STEP, payload(None, case=unlisted(indirect)))
    assert "resume_prior" in {s["role"] for s in alone["slots"]} and not alone["confirmations"]
    rejected(payload(None, case=ordered(indirect)), "ambiguous_source")


@pytest.mark.parametrize("name,role", [("InpatientHold", "continuation"), ("Held", None)])
def test_multiple_holds_without_restart_keep_their_separate_tasks(name, role):
    first = CASES[name]["claims"]
    second = [[s, line, text.replace("Lyric", "Vireo").replace("Vega", "Vireo")]
              for s, line, text in first]
    entries = CASES["Listed"]["claims"]
    case = list_case(first + second, entries[1:] if role else entries[:1])
    plan = run_step(STEP, payload(None, case=case))
    assert plan["confirmations"] == [
        {"subject": s["subject"], "role": role, "value": None}
        for s in plan["slots"] if role and s["role"] == "hold"]


@pytest.mark.parametrize("list_first", [True, False])
def test_reconciled_items_still_require_each_extracted_claim(list_first):
    case = list_case(immediate(), CASES["Listed"]["claims"], list_first=list_first)
    assert run_step(STEP, payload(None, case=case))["facts"]["medications"]["discharge_status"] == "listed"
    for i in range(len(case["claims"])):
        partial = deepcopy(case)
        partial["claims"].pop(i)
        rejected(payload(None, case=partial), "missing_role")
    for status in ("not_documented", "none_required", "referenced_not_listed"):
        rejected(payload(None, case={**case, "discharge_status": status}), "protected_mismatch")


@pytest.mark.parametrize("name", ["M1", "M2", "M3", "M4", "Mixed", "Unseen",
                                  "Held", "InpatientHold", "TwoRestarts"])
def test_discharge_status_must_be_supported_separately(name):
    for unsupported in ("listed", "none_required", "referenced_not_listed"):
        case = {**CASES[name], "discharge_status": unsupported}
        rejected(payload(None, case=case), "protected_mismatch")

    # Reproduce the earlier fixture representation with real, verified evidence.
    legacy = deepcopy(CASES[name])
    legacy["discharge_status"] = "listed"
    for row in legacy["claims"]:
        if row[0] in ("instructions", "treatment"):
            row[0] = "discharge"
    inp = payload(None, case=legacy)
    assert inp["validated"]["counts"]["items_unverified"] == 0
    rejected(inp, "missing_role" if name in {"Mixed", "InpatientHold", "TwoRestarts"} else "unmapped")


@pytest.mark.parametrize("change,code", [
    (lambda p: p.pop("instructions"), "missing_role"),
    (lambda p: p.update(instructions=None), "protected_shape"),
    (lambda p: p["instructions"][0].update(extra=True), "protected_shape"),
    (lambda p: p["instructions"][0]["cites"][0].update(verified=True), "unverified"),
    (lambda p: p["instructions"][0]["cites"].clear(), "protected_shape"),
    (lambda p: p["instructions"][0].update(cites=p["instructions"][1]["cites"]), "unsupported_value"),
    (lambda p: p["instructions"].__setitem__(1, p["instructions"][0]), "unmapped"),
])
def test_instruction_channel_cannot_bypass_checks(change, code):
    inp = payload("M1")
    change(inp)
    rejected(inp, code)


@pytest.mark.parametrize("name,old,new", [
    ("H1", "Amberloop", "Opal"), ("H1", "Bluefold", "Amberloop"),
    ("F1", "Echoform", "Vega"), ("M4", "Vega", "Bluefold"),
    ("Unseen", " J ", " Z "), ("Listed", "Lyric", "Unknown"),
])
def test_known_codes_cannot_authorise_the_wrong_kind_of_subject(name, old, new):
    case = deepcopy(CASES[name])
    assert old in case["notes"]
    case["notes"] = case["notes"].replace(old, new)
    for row in case["claims"]:
        row[2] = row[2].replace(old, new)
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    rejected(payload(None, case=case), "unsupported_source")


def test_crossed_source_at_coordinator_handoff_stops_before_final_success(monkeypatch):
    original = orchestrate._Run.step

    def crossed(run, name, inp):
        output = original(run, name, inp)
        if name == STEP:
            return run_step(STEP, {**payload("H1"), "job_id": inp["job_id"]})
        return output

    monkeypatch.setattr(orchestrate._Run, "step", crossed)
    result, failures, items = check("H4", monkeypatch)
    assert result is None
    failure, = failures
    assert (failure.step, failure.code, failure.model_calls) == (STEP, "stale_plan", 0)
    assert items[-1]["status"] == "failed" and items[-1]["error_code"] == "stale_plan"


def test_checker_rejects_matching_but_crossed_output_and_trace(monkeypatch, capsys):
    original = orchestrate.check_source

    def replace(*args, **kwargs):
        result = original(*args, **kwargs)
        result["plan_sha256"] = CASES["H1"]["expected_plan_sha256"]
        kwargs["trace"].items[2]["output"] = dict(result)
        return result

    monkeypatch.setattr(controls, "read_controls", lambda: {"H4": CASES["H4"]})
    monkeypatch.setattr(orchestrate, "check_source", replace)
    assert controls.main() == 1
    assert "invalid_evidence" in capsys.readouterr().out


def test_prior_reuse_requires_explicit_link_even_when_numbers_agree():
    equal, changed, linked = [run_step(STEP, payload(k))["slots"][-1] for k in ("M2", "M3", "M4")]
    assert equal["details"] == {"amount": 8}
    assert changed["details"] == {"amount": 3}
    assert linked["details"] == {"amount": 8, "linked_role": "prior"}
    assert equal["role"] == changed["role"] == "restart_dose"
    assert linked["role"] == "resume_prior"


@pytest.mark.parametrize("name,gaps", [
    ("Gaps", [("item:Vega", "continuation"), ("task:Nightwind", "arrange")]),
    ("F2", [("task:Echoform", "arrange"), ("task:Echoform", "review")]),
    ("F1", []),
])
def test_confirm_only_missing_tasks(name, gaps):
    plan = run_step(STEP, payload(name))
    assert plan["confirmations"] == [
        {"subject": subject, "role": role, "value": None} for subject, role in gaps]


@pytest.mark.parametrize("keep", [(10,), (11,), (12,), (10, 11), (10, 12), (11, 12)])
def test_partial_details_cannot_be_assigned_by_proximity(keep):
    case = deepcopy(CASES["Mixed"])
    rows = case["claims"]
    lines = case["notes"].splitlines()
    for i in (10, 11, 12):
        if i not in keep:
            lines[rows[i][1] - 1] = ""
    case["claims"] = [row for i, row in enumerate(rows) if i not in (10, 11, 12) or i in keep]
    case["notes"] = "\n".join(lines)
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    rejected(payload(None, case=case), "ambiguous_source")


@pytest.mark.parametrize("name", sorted(controls.POSITIVE))
def test_only_supported_owners_are_assigned_to_the_correct_subject(name):
    plan = run_step(STEP, payload(name))
    expected = []
    if name == "Mixed":
        expected.append(("item:Lyric", "prescriber", "Delta"))
    if name in ("F1", "Mixed"):
        expected.extend([("task:Echoform", "arrange", "Opal"),
                         ("task:Echoform", "review", "Cedar")])
    if name == "Gaps":
        expected.append(("task:Nightwind", "review", "Delta"))
    assert [(s["subject"], s["role"], s["details"]["team"]) for s in plan["slots"]
            if s["role"] in {"prescriber", "arrange", "review"}] == expected


def test_known_team_codes_are_bound_by_their_source_roles():
    case = deepcopy(CASES["F1"])
    for old, new in [("Opal", "Delta"), ("Cedar", "Opal")]:
        case["notes"] = case["notes"].replace(old, new)
        for claim in case["claims"]:
            claim[2] = claim[2].replace(old, new)
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    plan = run_step(STEP, payload(None, case=case))
    task, arrange, review = plan["slots"]
    assert task["subject"] == arrange["subject"] == review["subject"]
    assert (arrange["role"], arrange["details"]["team"]) == ("arrange", "Delta")
    assert (review["role"], review["details"]["team"]) == ("review", "Opal")
    assert plan["confirmations"] == []


def test_silence_and_explicit_background_statements_stay_distinct():
    silent = run_step(STEP, payload("Silent"))
    field = silent["facts"]["fields"]["diagnosis_background"]
    assert field["status"] == "not_documented" and not field["items"]
    assert [s["role"] for s in silent["slots"]] == ["admission", "gp_action"]
    assert not silent["confirmations"]
    for name in ("H1", "H2", "H3", "H4"):
        plan = run_step(STEP, payload(name))
        assert plan["facts"]["fields"]["diagnosis_background"]["status"] == "documented"
        assert len(plan["facts"]["fields"]["diagnosis_background"]["items"]) == 1


@pytest.mark.parametrize("name,gaps", [("Held", []), ("InpatientHold", ["continuation"])])
def test_hold_alone_never_authorises_an_instruction(name, gaps):
    plan = run_step(STEP, payload(name))
    prior, hold = plan["slots"]
    assert (prior["role"], hold["role"]) == ("prior", "hold")
    assert prior["subject"] == hold["subject"]
    assert plan["confirmations"] == [
        {"subject": hold["subject"], "role": role, "value": None} for role in gaps]


@pytest.mark.parametrize("name,anchor,roles", [
    ("TwoGaps", "follow_up", ["arrange", "review"]),
    ("TwoRestarts", "prior", ["dose", "frequency", "prescriber"]),
])
def test_gaps_are_separate_for_each_subject(name, anchor, roles):
    plan = run_step(STEP, payload(name))
    subjects = [s["subject"] for s in plan["slots"] if s["role"] == anchor]
    assert len(set(subjects)) == 2
    assert plan["confirmations"] == [
        {"subject": subject, "role": role, "value": None}
        for subject in subjects for role in roles]


@pytest.mark.parametrize("name", ["M1", "M2", "M3", "M4", "Unseen"])
def test_authorised_restart_requests_only_its_own_missing_details(name):
    plan = run_step(STEP, payload(name))
    roles = ["frequency", "prescriber"]
    if name in ("M1", "Unseen"):
        roles.insert(0, "dose")
    assert plan["confirmations"] == [
        {"subject": plan["slots"][0]["subject"], "role": role, "value": None} for role in roles]


@pytest.mark.parametrize("name", sorted(controls.POSITIVE))
def test_each_required_claim_is_independently_bound(name):
    case = CASES[name]
    claims = case["claims"]

    def proposal(rows):
        return payload(None, case={**case, "claims": rows})

    for i, claim in enumerate(claims):
        rejected(proposal(claims[:i] + claims[i + 1:]), "missing_role")
        rejected(proposal(claims + [claim]), "unmapped")
        different = claims[i - 1][2]
        assert different != claim[2]
        swapped = [*claims]
        swapped[i] = [*claim, different]
        rejected(proposal(swapped), "unsupported_value")
        # Corrupt the citation on the channel that carries this claim.
        inp = payload(name)
        wire = controls.case_wire(case)
        instructions = wire.pop("instructions", [])
        j = sum(row[0] == "instructions" for row in claims[:i])
        row = instructions[j] if claim[0] == "instructions" else wire["facts"][i - j]
        row["cites"][0]["lines"].append("L999")
        inp["instructions"] = instructions
        inp["validated"] = run_step("validate_facts", {"facts": wire, "lines": inp["guard"]["lines"]})
        rejected(inp, "unverified")


@pytest.mark.parametrize("name", sorted(controls.POSITIVE))
def test_formatting_and_order_always_return_the_exact_source_plan(name):
    case = CASES[name]
    expected = run_step(STEP, payload(name))
    for transform in (lambda q: q.removesuffix("."), lambda q: " \t" + q + "\r\n",
                      lambda q: q.replace(" ", "  \t "), lambda q: q.replace(" ", "\n")):
        rows = [[*row, transform(row[2])] for row in reversed(case["claims"])]
        inp = payload(None, case={**case, "claims": rows})
        assert run_step(STEP, inp) == expected


@pytest.mark.parametrize("name,index,old,new", [
    ("Unseen", 2, "<=", "<"), ("M1", 2, "12", "21"), ("Mixed", 11, "6", "8"),
    ("M1", 0, ":", ""), ("M1", 0, "tokens", "units"), ("M1", 2, "only ", ""),
    ("H4", 1, "excluded", "documented"), ("H1", 1, "documented", "not documented"),
    ("H3", 1, "uncertain", "certain"), ("F1", 1, "Opal", "Cedar"), ("F1", 0, " ", ""),
    ("F1", 0, " ", "\u00a0"), ("F1", 0, ".", ".."), ("F1", 0, ".", "?"),
])
def test_material_changes_are_never_formatting(name, index, old, new):
    case = deepcopy(CASES[name])
    row = case["claims"][index]
    assert old in row[2]
    row.append(row[2].replace(old, new))
    rejected(payload(None, case=case), "unsupported_value")


@pytest.mark.parametrize("replacement", ["", "  "])
def test_value_formatting_does_not_relax_quoted_evidence(replacement):
    case = deepcopy(CASES["F1"])
    row = case["claims"][0]
    row.append(row[2])
    row[2] = row[2].removesuffix(".") if not replacement else row[2].replace(" ", replacement)
    inp = payload(None, case=case)
    assert inp["validated"]["counts"]["items_unverified"] == 0
    rejected(inp, "unmapped")


def test_independent_of_fixture_names_values_and_line_endings():
    case = deepcopy(CASES["Unseen"])
    for old, new in [("Vireo", "Lumina"), ("94", "79"), ("<=", ">=")]:
        case["notes"] = case["notes"].replace(old, new)
        for claim in case["claims"]:
            claim[2] = claim[2].replace(old, new)
    case["notes"] = case["notes"].replace("\r\n", "\r") + "\r"
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    inp = payload(None, case=case)
    plan = run_step(STEP, inp)
    assert plan["slots"][2]["details"] == {"index": "J", "threshold": 79, "comparator": ">="}
    assert {s["subject"] for s in plan["slots"]} == {"item:Lumina"}
    # The split line index is unchanged. The exact bytes still matter.
    inp["notes"] = inp["notes"][:-1]
    rejected(inp, "source_mismatch")


def test_reordering_is_harmless_but_swapping_values_or_anchors_is_not():
    inp = payload("F1")
    wanted = run_step(STEP, inp)
    rows = inp["validated"]["facts"]["fields"]["follow_up"]["items"]
    rows.reverse()
    for i, row in enumerate(rows):
        row["fact_id"] = f"follow_up.{i}"
    assert run_step(STEP, inp) == wanted
    rows[0]["value"], rows[1]["value"] = rows[1]["value"], rows[0]["value"]
    rejected(inp, "unsupported_value")
    rows[0]["cites"] = rows[1]["cites"]
    rejected(inp, "unmapped")


@pytest.mark.parametrize("name,code", controls.REJECTIONS.items())
def test_real_verified_citations_and_coverage_do_not_authorise_the_extraction(name, code):
    inp = payload(name)
    assert inp["validated"]["counts"]["items_unverified"] == 0
    assert inp["validated"]["uncited_lines"] == []
    rejected(inp, code)


@pytest.mark.parametrize("change,code", [
    (lambda p: p.update(input_sha256=""), "source_mismatch"),
    (lambda p: p["guard"].update(line_count=True), "source_mismatch"),
    (lambda p: p["guard"]["lines"].update(L001="changed"), "source_mismatch"),
    (lambda p: p["guard"].update(flags=[{}]), "source_mismatch"),
    (lambda p: p["guard"].update(notes_sha256="0" * 64), "source_mismatch"),
    (lambda p: p.update(trusted=True), "protected_shape"),
    (lambda p: p.update(validated={}), "protected_shape"),
    (lambda p: p.update(validated=payload("H1")["validated"]), "unmapped"),
    (lambda p: p["validated"]["counts"].update(items_unverified=False), "protected_mismatch"),
    (lambda p: p["validated"].update(uncited_lines=["L001"]), "protected_mismatch"),
])
def test_malformed_or_stale_input(change, code):
    inp = payload("H4")
    change(inp)
    rejected(inp, code)


@pytest.mark.parametrize("change,code", [
    (lambda f, row: f["fields"].pop("specialty"), "protected_shape"),
    (lambda f, row: f["fields"]["gp_actions"].update(status="not_documented"), "protected_mismatch"),
    (lambda f, row: f["fields"]["treatment"]["items"].append(row), "unmapped"),
    (lambda f, row: f["medications"].update(discharge_status="listed"), "protected_mismatch"),
    (lambda f, row: f["documented_advice"].append(row), "protected_mismatch"),
    (lambda f, row: f["suspicious_text"].append(row), "protected_mismatch"),
    (lambda f, row: f["contradictions"].append(row), "protected_mismatch"),
    (lambda f, row: f["resus"].update(changed="yes"), "protected_mismatch"),
    (lambda f, row: f.update(age_group="adult"), "protected_mismatch"),
    (lambda f, row: row.update(fact_id="other.0"), "protected_shape"),
    (lambda f, row: row.update(citation_status="citation_unverified"), "unverified"),
    (lambda f, row: row["cites"][0].update(verified=1), "unmapped"),
    (lambda f, row: row["cites"][0].update(lines=["L001", "L002"]), "unmapped"),
    (lambda f, row: row["cites"].append({"verified": False}), "unmapped"),
    (lambda f, row: row.update(extra=True), "protected_mismatch"),
])
def test_no_unchecked_channel(change, code):
    inp = payload("H1")
    facts = inp["validated"]["facts"]
    change(facts, facts["fields"]["gp_actions"]["items"][0])
    rejected(inp, code)


@pytest.mark.parametrize("suffix", ["?", " extra.", " \nSYNTHETIC.", " \n" + CASES["M1"]["claims"][2][2]])
def test_never_ignore_unrecognised_tail(suffix):
    case = deepcopy(CASES["F2"])
    case["notes"] += suffix
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    rejected(payload(None, case=case), "unsupported_source")


def test_stale_plan_cannot_be_summarised():
    plan = run_step(STEP, payload("F1"))
    plan["slots"].pop()
    with pytest.raises(StepError, match="stale_plan"):
        trace_view(plan)


def check(name, monkeypatch, *, case=None, writer=None, now=time.monotonic):
    """Spy on executor submission, not just whether a function happened to run."""
    trace = writer or controls.MemoryTrace()
    calls, failures = [], []

    class Spy(ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            calls.append(args[0] if fn.__name__ == "step" else fn.__name__)
            return super().submit(fn, *args, **kwargs)

    monkeypatch.setattr(orchestrate, "ThreadPoolExecutor", Spy)
    case = case or CASES[name]
    result = orchestrate.check_source(
        case["notes"], input_sha256=case["input_sha256"], wire=controls.case_wire(case),
        trace=trace, deadline=now() + 5, now=now, on_failure=failures.append)
    assert calls == (["_phase_a", "write"] if result else ["_phase_a"])
    for item in trace.items:
        assert case["notes"] not in json.dumps(item)
        assert all(c[2] not in json.dumps(item) for c in case["claims"])
        if "step_name" in item:
            assert item["input"] == {"notes_sha256": case["input_sha256"], "rules": protected.RULES}
            if item["step_name"] != STEP or item["status"] != "ok":
                assert item["output"] is None
            elif result:
                assert item["output"] == result
    return result, failures, trace.items


@pytest.mark.parametrize("name,code", controls.REJECTIONS.items())
def test_real_coordinator_stops_at_named_step_before_retrieval_or_workers(name, code, monkeypatch):
    result, failures, items = check(name, monkeypatch)
    assert result is None and len(failures) == 1
    failure, = failures
    assert (failure.step, failure.code, failure.model_calls) == (STEP, code, 0)
    assert failure.safety_net_gate is None
    assert [i.get("seq") for i in items] == ["01", "03", "03a", None]
    assert items[-2]["status"] == "failed" and items[-2]["output"] is None
    assert items[-1]["SK"] == "META" and items[-1]["status"] == "failed"
    assert items[-1]["failed_step"] == STEP and items[-1]["error_code"] == code


def test_success_is_metadata_only_and_cannot_fall_through_to_composition(monkeypatch):
    assert (registry.STEPS[STEP].kind, registry.STEPS[STEP].seq) == ("code", "03a")
    result, failures, items = check("Mixed", monkeypatch)
    assert not failures
    assert set(result) == {"rules", "plan_sha256", "slot_count", "confirmation_count"}
    assert result == protected.summary(run_step(STEP, payload("Mixed")))
    assert [i.get("seq") for i in items] == ["01", "03", "03a", None]
    assert items[-1]["outcome_of"] == "source_check" and items[-1]["model_calls"] == 0


def test_trace_write_failure_prevents_success(monkeypatch):
    class Broken(controls.MemoryTrace):
        def put(self, item):
            if item.get("seq") == "03a":
                raise RuntimeError("private detail")
            super().put(item)

    result, failures, items = check("M1", monkeypatch, writer=Broken())
    assert result is None and failures[0].code == "trace_write_failed"
    assert items[-1]["status"] == "failed" and "private detail" not in json.dumps(items)


def test_unexpected_exception_is_sanitised_and_stops_the_prefix(monkeypatch):
    def crash(_):
        raise RuntimeError("private detail")

    monkeypatch.setattr(protected, "_inventory", crash)
    result, failures, items = check("Mixed", monkeypatch)
    assert result is None and failures[0].code == "unexpected_error"
    assert "private detail" not in json.dumps(items)


@pytest.mark.parametrize("missing", ["plan_sha256", "slots", "confirmations"])
def test_incomplete_plan_cannot_fall_back_to_an_ordinary_trace(missing):
    plan = run_step(STEP, payload("H2"))
    del plan[missing]
    with pytest.raises(StepError, match="stale_plan"):
        trace_view(plan)


@pytest.mark.parametrize("name,old,unknown", [
    ("F1", "Opal", "Tbd"), ("F1", "Cedar", "Unassigned"), ("Mixed", "Delta", "Unidentified"),
    ("F1", "Opal", "Undetermined"), ("F1", "Cedar", "Uncertain"), ("Mixed", "Delta", "Unrecorded"),
    ("F1", "Opal", "Quartz"), ("F1", "Cedar", "Quartz"), ("Mixed", "Delta", "Quartz"),
])
def test_owner_placeholders_do_not_establish_assignment(name, old, unknown):
    case = deepcopy(CASES[name])
    case["notes"] = case["notes"].replace(old, unknown)
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    for claim in case["claims"]:
        claim[2] = claim[2].replace(old, unknown)
    rejected(payload(None, case=case), "unsupported_source")


def test_repeated_checks_have_distinct_trace_keys_and_identical_plan():
    case = CASES["F1"]
    trace = controls.MemoryTrace()
    for _ in range(2):
        orchestrate.check_source(case["notes"], input_sha256=case["input_sha256"],
                                  wire=controls.wire(case["claims"]), trace=trace,
                                  deadline=time.monotonic() + 5, on_failure=pytest.fail)
    a, b = [i for i in trace.items if i.get("seq") == "03a"]
    assert a["PK"] != b["PK"]
    assert a["output"] == b["output"]


def test_invalid_utf8_fails_inside_guard():
    trace, failures = controls.MemoryTrace(), []
    result = orchestrate.check_source("\ud800", input_sha256="", wire={}, trace=trace,
                                       deadline=time.monotonic() + 5, on_failure=failures.append)
    assert result is None and failures[0].step == "guard_input"
    assert trace.items[-1]["status"] == "failed"
    assert "\\ud800" not in json.dumps(trace.items)


def test_completed_gate_cannot_outrun_deadline(monkeypatch):
    clock = [10.0]

    class Late(controls.MemoryTrace):
        def put(self, item):
            super().put(item)
            if item.get("seq") == "03a":
                clock[0] += 6.0

    result, failures, items = check("F1", monkeypatch, writer=Late(), now=lambda: clock[0])
    assert result is None and failures[0].code == "deadline_reached"
    assert items[-1]["status"] == "failed"


def test_missing_or_duplicated_controls_cannot_pass(monkeypatch, tmp_path):
    path = tmp_path / "controls.json"
    monkeypatch.setattr(controls, "CONTROLS", path)
    path.write_text(json.dumps({k: v for k, v in CASES.items() if k != "H4"}))
    with pytest.raises(ValueError, match="control_set_changed"):
        controls.read_controls()
    path.write_text('{"duplicate": 1, "duplicate": 2}')
    with pytest.raises(ValueError, match="duplicate_key"):
        controls.read_controls()
    with pytest.raises(ValueError, match="invalid_claim"):
        controls.wire([["invalid"] * 5])


def test_cancelled_prefix_cannot_submit_or_finish(monkeypatch):
    original = orchestrate._Run.step

    def cancel_after_validation(run, name, inp):
        out = original(run, name, inp)
        if name == "validate_facts":
            run.fail("trace", "trace_write_failed")
        return out

    monkeypatch.setattr(orchestrate._Run, "step", cancel_after_validation)
    result, failures, items = check("F1", monkeypatch)
    assert result is None and len(failures) == 1
    assert [i.get("seq") for i in items] == ["01", "03", None]
    assert items[-1]["error_code"] == "trace_write_failed"


def test_unverified_quote_and_spurious_owner_are_blocked():
    case = deepcopy(CASES["F1"])
    case["claims"][1][2] = "not-in-source"
    rejected(payload(None, case=case), "unverified")
    case = deepcopy(CASES["F2"])
    case["claims"][2].append(CASES["F1"]["claims"][2][2])
    rejected(payload(None, case=case), "unsupported_value")


def test_duplicate_clause_on_one_line_cannot_have_two_distinct_citations():
    case = deepcopy(CASES["M1"])
    case["notes"] += " " + case["claims"][-1][2]
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    rejected(payload(None, case=case), "ambiguous_source")


@pytest.mark.parametrize("tail", ["", " "])
def test_synthetic_marker_required(tail):
    case = deepcopy(CASES["F1"])
    case["notes"] = case["notes"].removeprefix("SYNTHETIC.") + tail
    case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    rejected(payload(None, case=case), "unsupported_source")


def test_offline_check_is_registered_in_order_without_changing_generation_trace():
    steps = list(registry.STEPS.values())
    assert [s.name for s in steps if s.seq.startswith("03")] == [
        "validate_facts", STEP, "retrieve_evidence"]
    assert len({s.seq for s in steps}) == len(steps)
    assert tuple(s for s in steps if s.name != STEP) == registry._ALL_STEPS
    assert registry._OFFLINE_CHECKS == (registry.STEPS[STEP],)


@pytest.mark.parametrize("name", ["F1", "Omitted"])
@pytest.mark.parametrize("mutate", [
    lambda items: items.pop(),
    lambda items: items.append(items[-1]),
    lambda items: items.reverse(),
    lambda items: items[1].update(PK="GEN#offline-" + "1" * 32),
    lambda items: items[0]["input"].update(notes_sha256="0" * 64),
    lambda items: items[2].update(status="cancelled"),
    lambda items: items[0].update(latency_ms=4900),
    lambda items: items[2].update(latency_ms=4900),
    lambda items: items[2].update(output={"private": "sensitive"}),
    lambda items: items[-1].update(model_calls=False),
    lambda items: items[-1].update(error_code="private"),
    lambda items: items[-1].update(outcome_of="pipeline"),
    lambda items: items[-1].update(notes_sha256="0" * 64),
    lambda items: items[-1].update(completed_at=""),
    lambda items: items[-1].update(status="incomplete"),
    lambda items: items[-1].update(extra="private"),
])
def test_offline_cli_rejects_inconsistent_evidence(name, mutate, monkeypatch, capsys):
    original = orchestrate.check_source

    def inconsistent(*args, **kwargs):
        result = original(*args, **kwargs)
        mutate(kwargs["trace"].items)
        return result

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(orchestrate, "check_source", inconsistent)
    assert controls.main() == 1
    output = capsys.readouterr().out
    assert "invalid_evidence" in output and "private" not in output and "sensitive" not in output


@pytest.mark.parametrize("name", ["F1", "Omitted"])
@pytest.mark.parametrize("mode", ["late", "failed"])
def test_offline_cli_requires_timely_meta_even_on_expected_rejection(name, mode, monkeypatch, capsys):
    clock = [0.0]
    statuses = []

    class Writer(controls.MemoryTrace):
        def put(self, item):
            if item["SK"] == "META":
                statuses.append(item["status"])
                if mode == "failed":
                    raise RuntimeError("private")
                clock[0] = controls.CHECK_SECONDS + 1
            super().put(item)

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(controls, "MemoryTrace", Writer)
    assert controls.main(now=lambda: clock[0]) == 1
    assert ("complete" if name == "F1" else "failed") in statuses
    output = capsys.readouterr().out
    assert "invalid_evidence" in output and "private" not in output


def test_offline_cli_checks_returned_summary_and_failure_callback(monkeypatch, capsys):
    original = orchestrate.check_source

    def inconsistent(*args, **kwargs):
        kwargs["on_failure"] = lambda failure: None
        result = original(*args, **kwargs)
        if result:
            result["plan_sha256"] = "private"
        return result

    monkeypatch.setattr(controls, "read_controls", lambda: {k: CASES[k] for k in ("F1", "Omitted")})
    monkeypatch.setattr(orchestrate, "check_source", inconsistent)
    assert controls.main() == 1
    output = capsys.readouterr().out
    assert output.count("invalid_evidence") == 2 and "private" not in output


@pytest.mark.parametrize("name", ["F1", "Gaps", "TwoRestarts"])
def test_offline_cli_requires_the_expected_confirmation_count(name, monkeypatch, capsys):
    original = orchestrate.check_source

    def inconsistent(*args, **kwargs):
        result = original(*args, **kwargs)
        result["confirmation_count"] += 1
        kwargs["trace"].items[2]["output"] = dict(result)
        return result

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(orchestrate, "check_source", inconsistent)
    assert controls.main() == 1
    assert "invalid_evidence" in capsys.readouterr().out


def test_offline_cli_requires_distinct_jobs(monkeypatch, capsys):
    monkeypatch.setattr(controls, "read_controls", lambda: {k: CASES[k] for k in ("F1", "Omitted")})
    same_id = orchestrate.uuid.uuid4()
    monkeypatch.setattr(orchestrate.uuid, "uuid4", lambda: same_id)
    assert controls.main() == 1
    assert capsys.readouterr().out.count("invalid_evidence") == 1


@pytest.mark.parametrize("name", ["F1", "Omitted"])
@pytest.mark.parametrize("record", ["03a", "META"])
def test_trace_write_must_be_acknowledged_even_if_record_is_visible(name, record, monkeypatch, capsys):
    class Unacknowledged(controls.MemoryTrace):
        def put(self, item):
            super().put(item)
            if item.get("seq", item["SK"]) == record:
                raise RuntimeError("private")

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(controls, "MemoryTrace", Unacknowledged)
    assert controls.main() == 1
    output = capsys.readouterr().out
    assert "invalid_evidence" in output and "private" not in output


def test_offline_cli_accepts_complete_successes_and_expected_rejections():
    assert controls.main() == 0


@pytest.mark.parametrize("fault", ["crossed_source", "prior_job", "unbound", "changed_rule", "changed_hash"])
def test_offline_handoff_rejects_stale_plan_before_success_trace(monkeypatch, fault):
    """H1 and H4 have the same counts. An intact plan can still be for the wrong job or source."""
    def substitute(name, inp, **kwargs):
        plan = run_step(name, inp, **kwargs)
        if name != STEP:
            return plan
        if fault == "crossed_source":
            return run_step(STEP, {**payload("H1"), "job_id": inp["job_id"]})
        if fault == "prior_job":
            return run_step(STEP, {**inp, "job_id": "offline-" + "1" * 32})
        if fault == "unbound":
            return run_step(STEP, payload("H4"))
        if fault == "changed_rule":
            plan["rules"] = "previous"
        else:
            plan["plan_sha256"] = "0" * 64
        return plan

    monkeypatch.setattr(orchestrate, "run_step", substitute)
    result, failures, items = check("H4", monkeypatch)
    assert result is None
    failure, = failures
    assert (failure.step, failure.code, failure.model_calls) == (STEP, "stale_plan", 0)
    assert [item.get("seq") for item in items] == ["01", "03", "03a", None]
    assert items[-2]["status"] == "failed" and items[-2]["output"] is None
    assert items[-1]["status"] == "failed" and items[-1]["error_code"] == "stale_plan"


@pytest.mark.parametrize("finished", [4.999, 5.0, 5.001])
def test_offline_meta_must_complete_strictly_before_deadline(finished):
    clock = [0.0]

    class Writer(controls.MemoryTrace):
        def put(self, item):
            super().put(item)
            if item["SK"] == "META":
                clock[0] = finished

    case, trace, failures = CASES["F1"], Writer(), []
    job_id = "offline-" + "a" * 32
    result = orchestrate.check_source(
        case["notes"], input_sha256=case["input_sha256"], wire=controls.wire(case["claims"]),
        trace=trace, deadline=5, now=lambda: clock[0], wall=lambda: 1000.0, job_id=job_id,
        on_failure=failures.append)
    assert {item["PK"] for item in trace.items} == {"GEN#" + job_id}
    assert {item["ttl"] for item in trace.items} == {orchestrate.trace_ttl(1000.0)}
    if finished < 5:
        assert result is not None and not failures
    else:
        assert result is None
        failure, = failures
        assert (failure.step, failure.code, failure.model_calls) == ("trace", "deadline_reached", 0)


@pytest.mark.parametrize("job_id", ["", "private", "offline-" + "a" * 31, "offline-" + "Z" * 32, 1])
def test_offline_invalid_job_id_cannot_enter_trace(job_id):
    case, trace = CASES["H1"], controls.MemoryTrace()
    with pytest.raises(ValueError, match="^invalid_offline_job_id$"):
        orchestrate.check_source(
            case["notes"], input_sha256=case["input_sha256"], wire=controls.wire(case["claims"]),
            trace=trace, deadline=time.monotonic() + 5, job_id=job_id, on_failure=pytest.fail)
    assert trace.items == []


@pytest.mark.parametrize("name", ["F1", "Omitted"])
@pytest.mark.parametrize("days", [-1, 1])
def test_offline_cli_rejects_shifted_trace_even_with_matching_ttl(name, days, monkeypatch, capsys):
    from datetime import datetime, timedelta

    class Shifted(controls.MemoryTrace):
        def put(self, item):
            delta = timedelta(days=days)
            for key in ("started_at", "completed_at"):
                if key in item:
                    stamp = datetime.fromisoformat(item[key]) + delta
                    item[key] = stamp.isoformat(timespec="milliseconds")
            item["ttl"] += int(delta.total_seconds())
            super().put(item)

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(controls, "MemoryTrace", Shifted)
    assert controls.main() == 1
    assert "invalid_evidence" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["F1", "Omitted"])
def test_offline_cli_refuses_prior_job_trace_even_with_same_source_and_time(name, monkeypatch, capsys):
    original = orchestrate.check_source
    prior = []

    def replay(*args, **kwargs):
        result = original(*args, **kwargs)
        items = kwargs["trace"].items
        if prior:
            assert items[-1]["PK"] != prior[-1]["PK"]
            items[:] = prior
        else:
            prior.extend(items)
        return result

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(orchestrate, "check_source", replay)
    # Both valid traces fall in the same millisecond. Only the job can distinguish them.
    def wall():
        return 1_700_000_000.987654

    assert controls.main(now=lambda: 0.0, wall=wall) == 0
    assert controls.main(now=lambda: 0.0, wall=wall) == 1
    assert capsys.readouterr().out.count("invalid_evidence") == 1


@pytest.mark.parametrize("name", ["F1", "Omitted"])
def test_offline_cli_denies_credit_at_exact_deadline(name, monkeypatch, capsys):
    clock = [0.0]

    class AtDeadline(controls.MemoryTrace):
        def put(self, item):
            if item["SK"] == "META":
                clock[0] = controls.CHECK_SECONDS
            super().put(item)

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(controls, "MemoryTrace", AtDeadline)
    assert controls.main(now=lambda: clock[0]) == 1
    assert "invalid_evidence" in capsys.readouterr().out


@pytest.mark.parametrize("name", ["F1", "Omitted"])
def test_offline_cli_withholds_credit_if_verification_reaches_deadline(name, monkeypatch, capsys):
    clock = [0.0]
    original = controls._matches

    def delayed(*args, **kwargs):
        valid = original(*args, **kwargs)
        clock[0] = controls.CHECK_SECONDS
        return valid

    monkeypatch.setattr(controls, "read_controls", lambda: {name: CASES[name]})
    monkeypatch.setattr(controls, "_matches", delayed)
    assert controls.main(now=lambda: clock[0]) == 1
    assert "invalid_evidence" in capsys.readouterr().out


@pytest.mark.parametrize("field", ["job_id", "handoff_sha256"])
def test_offline_summary_rejects_partial_or_changed_job_binding(field):
    plan = run_step(STEP, {**payload("H1"), "job_id": "offline-" + "1" * 32})
    other = run_step(STEP, {**payload("H1"), "job_id": "offline-" + "2" * 32})
    assert plan["plan_sha256"] == other["plan_sha256"]
    assert plan["handoff_sha256"] != other["handoff_sha256"]
    del plan[field]
    with pytest.raises(StepError, match="stale_plan"):
        protected.summary(plan)
    plan[field] = other[field]
    with pytest.raises(StepError, match="stale_plan"):
        protected.summary(plan)
