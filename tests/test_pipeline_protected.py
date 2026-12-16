"""Offline ADR-014 prefix using the actual guard, step 3, registry and coordinator."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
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
    v = run_step("validate_facts", {"facts": controls.wire(case["claims"]), "lines": guard["lines"]})
    return {"notes": case["notes"], "input_sha256": case["input_sha256"], "guard": guard, "validated": v}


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


def test_prior_reuse_requires_explicit_link_even_when_numbers_agree():
    equal, changed, linked = [run_step(STEP, payload(k))["slots"][-1] for k in ("M2", "M3", "M4")]
    assert equal["details"] == {"amount": 8}
    assert changed["details"] == {"amount": 3}
    assert linked["details"] == {"amount": 8, "linked_role": "prior"}
    assert equal["role"] == changed["role"] == "restart_dose"
    assert linked["role"] == "resume_prior"


@pytest.mark.parametrize("name,gaps", [("Gaps", ["continuation", "arrange"]),
                                      ("F2", ["arrange", "review"]), ("F1", [])])
def test_confirm_only_missing_tasks(name, gaps):
    plan = run_step(STEP, payload(name))
    assert [c["role"] for c in plan["confirmations"]] == gaps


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


def check(name, monkeypatch, *, writer=None, now=time.monotonic):
    """Spy on executor submission, not just whether a function happened to run."""
    trace = writer or controls.MemoryTrace()
    calls, failures = [], []

    class Spy(ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            calls.append(args[0] if fn.__name__ == "step" else fn.__name__)
            return super().submit(fn, *args, **kwargs)

    monkeypatch.setattr(orchestrate, "ThreadPoolExecutor", Spy)
    case = CASES[name]
    result = orchestrate.check_source(
        case["notes"], input_sha256=case["input_sha256"], wire=controls.wire(case["claims"]),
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
