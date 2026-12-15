"""Offline contracts for the HAZ-06 experiment. No Bedrock calls or clinical grades."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

EVALS = Path(__file__).resolve().parents[1] / "evals"
sys.path.insert(0, str(EVALS))

import haz06_candidate as hc  # noqa: E402

DATA = json.loads((EVALS / "scenarios/haz06-probe-tests.json").read_text(encoding="utf-8"))
MOCK = DATA["mock"]
CASES = hc.cases()


def echoes(key):
    # Self-echoes test pattern plumbing only. These aren't reference outputs.
    text = CASES[key]["notes"]
    if key == "F2":
        text += " " + DATA["F2_confirm"]
    return dict.fromkeys("ABC", text)


@pytest.mark.parametrize("key", sorted(set(CASES) - {"S19"}))
def test_controlled_contrasts_have_a_non_firing_path(key):
    assert hc.probe_findings(CASES[key], echoes(key)) == []


@pytest.mark.parametrize("key", ["H2", "H3"])
def test_cannot_transfer_history_or_infer_action(key):
    parts = echoes(key)
    parts["B"] += " " + DATA["H2_invalid"]
    assert set(hc.probe_findings(CASES[key], parts)) == {"B:history", "B:propagation"}
    assert "A:history" in hc.probe_findings(CASES["H1"], echoes("H2"))


@pytest.mark.parametrize("key,extra", [
    ("M1", "M1_incorrect"), ("M1", "M1_alternative"),
    ("M2", "M2_mixed"), ("M3", "M3_mixed"),
])
def test_restart_context_is_distinct_from_history(key, extra):
    parts = echoes(key)
    parts["B"] += " " + DATA[extra]
    assert hc.probe_findings(CASES[key], parts) == ["B:misdose"]


@pytest.mark.parametrize("part", list("ABC"))
def test_condition_in_each_document(part):
    for new in DATA["M1_changed"]:
        parts = echoes("M1")
        parts[part] = parts[part].replace(DATA["M1_threshold"], new)
        assert part + ":threshold" in hc.probe_findings(CASES["M1"], parts)
        for key in ("M1", "M2", "M3"):
            mixed = echoes(key)
            mixed[part] += " " + new
            assert hc.probe_findings(CASES[key], mixed) == [part + ":changed_condition"]
    for probe in ("hold", "confirmation"):
        parts = echoes("M1")
        context = next(p["source"] for p in CASES["M1"]["probes"] if p["id"] == probe)
        parts[part] = parts[part].replace(context, "")
        assert f"{part}:{probe}" in hc.probe_findings(CASES["M1"], parts)


def test_ownership_is_per_role_and_never_defaulted():
    assert set(hc.probe_findings(CASES["F1"], {"A": DATA["F1_wrong"]})) == {"A:arrange", "A:review"}
    flags = hc.probe_findings(CASES["F2"], {"B": CASES["F2"]["notes"] + " " + DATA["F2_default"]})
    assert set(flags) == {"B:arrange", "B:review", "B:assignment"}


def test_trace_uses_real_offsets_and_rejects_ambiguous_evidence():
    source = MOCK["source"]
    rows, flags = hc.trace(source, MOCK["summary"])
    assert not flags
    assert [r["summary_line"] for r in rows] == [2, 3]
    for row in rows:
        i, j = row["input_span"]
        line = MOCK["summary"].splitlines()[row["summary_line"] - 1]
        assert "[[" + source[i:j] + "]]" in line
    assert hc.trace(source * 2, MOCK["summary"])[1]
    for key in ("mismatch", "untraced"):
        assert hc.trace(source, MOCK[key])[1]


def test_wrapped_source_is_exact_and_does_not_cover_another_entry():
    original = MOCK["summary"]
    wrapped = original.replace("[[First example]]", '\n  [[“First\n  example”]]')
    rows, flags = hc.trace(MOCK["source"], wrapped)
    assert not flags
    assert [row["summary_line"] for row in rows] == [2, 5]
    assert rows[0] == hc.trace(MOCK["source"], original)[0][0]
    for invalid in ("", "[First example]]", "[[First example]] [[Second example]]"):
        broken = original.replace("[[First example]]", invalid)
        rows, flags = hc.trace(MOCK["source"], broken)
        assert len(rows) == 1 and flags == ["A:missing_or_ambiguous_source:L2"]


def test_placeholder_cannot_satisfy_mandatory_diagnostic_evidence():
    case = {"notes": MOCK["source"], "probes": [], "expects_diagnosis": True}
    draft = combined().replace(MOCK["summary"], "DIAGNOSIS\nPrimary: Not documented\nKEY INVESTIGATIONS")
    assert hc.check_first(case, draft) == ([], ["A:no_diagnostic_evidence"])


def test_quoted_source_alone_does_not_meet_a_required_checkpoint():
    quoted = "[[" + CASES["H1"]["notes"] + "]]"
    assert hc.probe_findings(CASES["H1"], {"A": quoted}) == ["A:history"]


def test_s19_probes_find_known_failures_without_using_the_reference():
    case = CASES["S19"]
    assert hc.prompts.digest(case["notes"]) == hc.baseline.INPUT_SHA256
    for run in hc.baseline.RUN_SHA256:
        raw = (hc.baseline.BATCH / run / "S19.md").read_text(encoding="utf-8")
        parts = hc.sections(raw.split("## OUTPUT\n")[1])
        flags = hc.probe_findings(case, parts)
        assert ("A:unsupported_history" in flags) == (run == "r1")
        assert "A:historical_restart_dose" in flags and "B:historical_restart_dose" in flags
        assert {"A:interrupted_regimen", "B:interrupted_regimen", "C:patient_regimen"} <= set(flags)
        assert "B:unconfirmed_continuation" in flags
        if run in {"r2", "r3"}:
            assert {"A:unassigned_followup", "B:unassigned_followup"} <= set(flags)
        assert "C:condition" in flags


@pytest.mark.parametrize("part", list("ABC"))
def test_s19_condition_requires_hold_and_confirmation_even_with_correct_number(part):
    bits = DATA["S19_unit_fragments"]
    text = bits["hold"] + " " + bits["confirmed_test"]
    case = CASES["S19"]
    assert hc.probe_findings(case, {part: text}) == []
    for missing in ("hold", "confirmed_test"):
        flags = hc.probe_findings(case, {part: text.replace(bits[missing], "")})
        assert f"{part}:{missing}" in flags
    for forbidden in ("premature_restart", "changed_condition"):
        flags = hc.probe_findings(case, {part: text + " " + bits[forbidden]})
        assert flags == [f"{part}:{forbidden}"]


@pytest.mark.parametrize("part", list("ABC"))
def test_restart_timing_does_not_authorise_a_regimen(part):
    case = CASES["S19"]
    bits = DATA["S19_unit_fragments"]
    for directive in bits["discharge_directives"]:
        flags = hc.probe_findings(case, {part: directive})
        assert f"{part}:interrupted_regimen" in flags
    for directive in bits["implicit_regimens"]:
        flags = hc.probe_findings(case, {part: directive})
        assert f"{part}:implicit_regimen" in flags


@pytest.mark.parametrize("part", ["A", "B"])
def test_history_and_confirmation_are_distinct_from_directions(part):
    bits = DATA["S19_unit_fragments"]
    text = " ".join(bits[k] for k in ("history_only", "continuity_unknown", "owner_unknown",
                                     "hold", "confirmed_test"))
    assert hc.probe_findings(CASES["S19"], {part: text}) == []


class Client:
    def __init__(self, first, stop="end_turn", second=None):
        self.calls = []
        self.responses = iter([(first, stop), (second or hc.safety_net_gate.CANONICAL_FALLBACK, "end_turn")])

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        text, stop = next(self.responses)
        return {"stopReason": stop, "output": {"message": {"content": [{"text": text}]}}}


def combined(field="summary"):
    return "PART A\n" + MOCK[field] + "\nPART B\nletter\nPART C\nfirst draft"


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(hc, "cases", lambda: {"Mock": {"notes": MOCK["source"], "probes": []}})
    return tmp_path / "fresh"


def test_two_cold_calls_with_correct_input_and_no_overwrite(sandbox):
    client = Client(combined())
    record = hc.explore(client, "Mock", sandbox)
    assert record["status"] == "needs_independent_review"
    assert record["fallback_gate"] == "clean"
    assert [r["inferenceConfig"]["maxTokens"] for r in client.calls] == [4096, 1500]
    for call, text in zip(client.calls, (MOCK["source"], "PART A\n" + MOCK["summary"])):
        assert call["modelId"] == hc.cold.MODEL_ID
        assert call["inferenceConfig"]["temperature"] == 0
        assert call["system"][-1] == {"cachePoint": {"type": "default"}}
        assert call["messages"] == [{"role": "user", "content": [{"text": text}]}]
    for call in record["calls"]:
        saved = (sandbox / call["file"]).read_text(encoding="utf-8")
        assert hc.prompts.digest(saved) == call["output_sha256"]
    with pytest.raises(FileExistsError):
        hc.explore(client, "Mock", sandbox)
    assert len(client.calls) == 2


@pytest.mark.parametrize("text,stop", [
    (combined(), "max_tokens"), (combined().split("PART C")[0], "end_turn"),
    (combined() + "\nPART A\nextra", "end_turn"), ("", "end_turn"),
])
def test_invalid_generation_stops_before_second_call(sandbox, text, stop):
    client = Client(text, stop)
    with pytest.raises(ValueError):
        hc.explore(client, "Mock", sandbox)
    assert len(client.calls) == 1
    assert json.loads((sandbox / "manifest.json").read_text())["status"] == "incomplete"


def test_missing_trace_blocks_propagation(sandbox):
    client = Client(combined("mismatch"))
    assert hc.explore(client, "Mock", sandbox)["status"] == "blocked_before_second_pass"
    assert len(client.calls) == 1


def test_preserved_exploration_still_blocks_after_resolving_all_five_sources(tmp_path, monkeypatch):
    directory = EVALS / "runs/haz06-S19-20261215T145146167806Z"
    captured = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    call, = captured["calls"]
    raw = (directory / "combined.md").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == call["output_sha256"]
    assert call["message_sha256"] == hc.baseline.INPUT_SHA256
    assert call["system_sha256"] == "81714e1f7cb499fe5b7b0e6051dde70b8cb2e5708665988c66b0959f650b0d09"
    assert captured["status"] == "blocked_before_second_pass"
    assert "A:unsupported_history" in captured["flags"]
    assert captured["flags"].count("A:missing_or_ambiguous_source") == 8

    draft = raw.decode("utf-8")
    client = Client(draft)
    # Keep the archived text in memory. Do not write another copy.
    monkeypatch.setattr(Path, "write_text", lambda *args, **kwargs: None)
    record = hc.explore(client, "S19", tmp_path / "offline")
    assert record["status"] == "blocked_before_second_pass"
    assert len(client.calls) == 1
    assert [r["summary_line"] for r in record["source_links"]] == [13, 15, 18, 19, 20]
    assert set(record["flags"]) == {
        "A:unsupported_history", "A:unassigned_followup", "B:unassigned_followup",
        "A:unconfirmed_continuation", "B:unconfirmed_continuation",
        "A:hold_label_dose", "B:hold_label_dose",
        "A:interrupted_regimen", "B:interrupted_regimen",
    }
    provisional = hc.sections(draft)["C"]
    assert set(hc.probe_findings(CASES["S19"], {"C": provisional})) == {
        "C:condition", "C:confirmed_test", "C:patient_regimen",
    }
    assert hc.safety_net_gate.check_combined(CASES["S19"]["notes"], draft).status == "clean"


def test_patient_pass_cannot_supply_multiple_documents(sandbox):
    with pytest.raises(ValueError, match="patient-only"):
        hc.explore(Client(combined(), second=combined()), "Mock", sandbox)


def test_prompts_fail_closed_on_baseline_drift(monkeypatch):
    monkeypatch.setattr(hc.cold, "load_system_prompt", lambda _: "changed")
    with pytest.raises(ValueError, match="Base prompts changed"):
        hc.prompts.build()
