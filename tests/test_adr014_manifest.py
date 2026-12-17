"""ADR-014 review evidence must identify the exact controls before executing any."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
import check_protected_facts as controls  # noqa: E402


def test_report_identifies_the_checked_manifest(capsys):
    frozen = controls.MANIFEST.read_bytes()
    records = json.loads(frozen)["controls"]
    assert len(records) == 50
    assert len({row["input_sha256"] for row in records.values()}) == 44
    assert len({row["proposal_sha256"] for row in records.values()}) == 50
    assert controls.main() == 0
    assert capsys.readouterr().out.splitlines()[0] == "manifest_sha256 " + hashlib.sha256(frozen).hexdigest()


def test_coordinator_materials_and_offline_report_exclude_case_text(capsys):
    scenarios = controls.CONTROLS.parent
    guide = (scenarios / "adr014-review" / "README.md").read_text(encoding="utf-8")
    assert controls.main() == 0
    evidence = [guide, controls.MANIFEST.read_text(encoding="utf-8"), capsys.readouterr().out]
    for case in controls.read_controls().values():
        fragments = {case["notes"], *(value for claim in case["claims"] for value in claim[2:])}
        for document in evidence:
            assert not any(fragment in document for fragment in fragments)


@pytest.mark.parametrize("change", [
    "same_error_swap", "rehash", "override", "instructions", "status", "wire",
    "expected_plan", "expected_count", "expected_error", "rules", "manifest", "missing",
])
def test_drift_stops_the_entire_check_before_dispatch(monkeypatch, capsys, change):
    cases = controls.read_controls()
    if change == "same_error_swap":
        assert controls.REJECTIONS["NegatedHistory"] == controls.REJECTIONS["PossibleHistory"]
        cases["NegatedHistory"] = cases["PossibleHistory"]
    elif change == "rehash":
        case = cases["NegatedHistory"]
        case["notes"] += " "
        case["input_sha256"] = hashlib.sha256(case["notes"].encode()).hexdigest()
    elif change == "override":
        # An explicit copy produces the same wire but changes the source proposal.
        row = cases["Mixed"]["claims"][0]
        row.append(row[2])
    elif change == "instructions":
        cases["Mixed"]["claims"] = [r for r in cases["Mixed"]["claims"] if r[0] != "instructions"]
    elif change == "status":
        cases["Omitted"]["discharge_status"] = "listed"
    elif change == "wire":
        original = controls.case_wire
        monkeypatch.setattr(controls, "case_wire", lambda case: {**original(case), "instructions": []})
    elif change == "expected_plan":
        cases["H1"]["expected_plan_sha256"] = cases["H4"]["expected_plan_sha256"]
    elif change == "expected_count":
        monkeypatch.setitem(controls.POSITIVE, "H1", False)
    elif change == "expected_error":
        monkeypatch.setitem(controls.REJECTIONS, "Omitted", "unsupported_source")
    elif change == "rules":
        monkeypatch.setattr(controls.protected, "RULES", "stale")
    elif change == "manifest":
        frozen = controls.MANIFEST.read_bytes()
        monkeypatch.setattr(controls, "MANIFEST", SimpleNamespace(read_bytes=lambda: frozen + b" "))
    elif change == "missing":
        monkeypatch.setattr(controls, "MANIFEST", controls.MANIFEST.with_suffix(".missing"))

    monkeypatch.setattr(controls, "CONTROLS", SimpleNamespace(read_text=lambda **kw: json.dumps(cases)))
    monkeypatch.setattr(controls.orchestrate, "check_source", lambda *a, **kw: pytest.fail("ran a control"))
    assert controls.main() == 1
    assert capsys.readouterr().out == "invalid_manifest\n"
