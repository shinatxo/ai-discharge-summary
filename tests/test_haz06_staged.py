"""Offline structural controls only. No clinician decisions or inference."""
from dataclasses import replace
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
import haz06_staged as staged  # noqa: E402


def capture(case):
    seen = {}

    def compose(part, digest, blocks):
        seen[part] = {b.slot: b for b in blocks}
        return staged._wire(part, digest, blocks)

    result = staged.run(case, compose=compose)
    assert result.status == "review_required"
    assert result.stages == ("source", "extract", "validate", "reconcile", "A", "B", "C", "assemble")
    assert len(set(result.view_hashes)) == 3
    return seen


@pytest.mark.parametrize("case,role", [
    ("H1", "history"), ("H2", "undocumented"), ("H3", "uncertain"), ("H4", "excluded"),
])
def test_preserve_source_context_and_authorised_action_only(case, role):
    for view in capture(case).values():
        assert set(view) == {"event.admission", "background." + role, "task.gp_action"}
        assert view["task.gp_action"].evidence == ("task.gp_action",)


@pytest.mark.parametrize("case", ["H2", "H3", "H4"])
def test_existence_absence_uncertainty_and_exclusion_are_not_interchangeable(case):
    affirmative = next(f.value for f in staged.source("H1")[1] if f.slot == "background.history")

    def swapped(digest, facts):
        obj = staged.proposal(digest, facts)
        slot, = [r for r in obj["facts"] if r["slot"].startswith("background.")]
        slot["value"] = affirmative
        return obj

    outcome = staged.run(case, extract=swapped)
    assert (outcome.stage, outcome.reason) == ("validate", "unsupported_value")
    assert not outcome.view_hashes


def test_line_ids_and_half_open_offsets_resolve_on_the_pinned_original():
    notes = staged.archive.source_notes(staged.archive.BATCH, staged._read(
        staged.SCENARIOS / "s19-baseline.json"))
    digest, facts = staged.source("S19")
    assert digest == staged.archive.INPUT_SHA256
    for fact in facts:
        assert notes[fact.start:fact.end] == fact.quote
        assert fact.quote in notes.splitlines()[int(fact.line[1:]) - 1]
        assert fact.value in fact.quote


def test_captured_assertion_reuses_a_real_quote_but_never_reaches_composition():
    digest, facts = staged.source("S19")
    before = staged.proposal(digest, facts)
    after = staged.archived_claim(digest, facts)
    changed, = [(a, b) for a, b in zip(before["facts"], after["facts"]) if a != b]
    assert changed[0]["cites"] == changed[1]["cites"]
    assert changed[0]["value"] != changed[1]["value"]
    calls = []
    result = staged.run("S19", extract=staged.archived_claim, compose=lambda *a: calls.append(a))
    assert (result.stage, result.reason) == ("validate", "unsupported_value")
    assert result.stages == ("source", "extract", "validate")
    assert not calls and not result.view_hashes


@pytest.mark.parametrize("mutation,reason", [
    ("extra", "invalid_shape"), ("omit", "coverage"),
    ("duplicate", "unknown_or_duplicate_slot"), ("role", "unknown_or_duplicate_slot"),
    ("time", "unsupported_value"), ("wrong_line", "citation_mismatch"),
    ("swapped_quote", "citation_mismatch"), ("stale", "stale_source"),
])
def test_reject_drift_before_any_draft(mutation, reason):
    def extract(digest, facts):
        obj = staged.proposal(digest, facts)
        rows = obj["facts"]
        if mutation == "extra":
            rows[0]["free_text"] = "unexpected"
        elif mutation == "omit":
            rows.pop()
        elif mutation == "duplicate":
            rows[1] = rows[0]
        elif mutation == "role":
            rows[0]["slot"] = "other.diagnosis"
        elif mutation == "time":
            slots = {r["slot"]: r for r in rows}
            slots["item2.restart"]["value"] = slots["item2.prior"]["value"]
        elif mutation == "wrong_line":
            rows[0]["cites"][0]["lines"] = ["L099"]
        elif mutation == "swapped_quote":
            rows[0]["cites"] = rows[1]["cites"]
        elif mutation == "stale":
            obj["notes_sha256"] = "0" * 64
        return obj

    result = staged.run("S19", extract=extract)
    assert (result.stage, result.reason) == ("validate", reason)
    assert not result.view_hashes


@pytest.mark.parametrize("case,mode", [
    ("M1", "confirm"), ("M2", "explicit"), ("M3", "explicit"), ("M4", "explicit_prior"),
])
def test_conditional_amount_has_the_right_source_in_every_view(case, mode):
    facts = {f.slot: f.value for f in staged.source(case)[1]}
    for part, view in capture(case).items():
        assert ("item.prior" in view) == (part != "C")
        assert not {"item.restart_dose", "item.resume_prior"} & view.keys()
        assert view["item.conditional"].value == facts["item.conditional"]
        assert view["item.hold"].value == facts["item.hold"]
        dose = view["item.dose"]
        assert dose.mode == mode and dose.evidence[0] == "item.conditional"
        assert view["item.frequency"].mode == view["item.prescriber"].mode == "confirm"
        if mode == "confirm":
            assert dose.value is None and "item.prior" not in dose.evidence
        elif mode == "explicit":
            assert dose.value == facts["item.restart_dose"] and "item.prior" not in dose.evidence
        else:
            assert dose.value == facts["item.prior"]
            assert dose.evidence[1:] == ("item.resume_prior", "item.prior")


def test_two_interruptions_and_an_unconfirmed_continuation_stay_separate():
    for part, view in capture("S19").items():
        for item, anchor in (("item1", "conditional"), ("item2", "restart")):
            for gap in ("dose", "frequency", "prescriber"):
                b = view[f"{item}.{gap}"]
                assert b.mode == "confirm" and b.value is None
                assert b.evidence == (f"{item}.{anchor}",)
        assert view["item3.continuation"].mode == "confirm"
        assert view["item3.continuation"].value is None
        assert view["item4.discharge"].mode == "source"
        if part == "C":
            assert not any(key.endswith(".prior") for key in view)
        assert view["task1.arrange"].mode == "source"
        assert view["task1.review"].mode == "confirm"
        assert view["task2.arrange"].mode == view["task2.review"].mode == "confirm"


@pytest.mark.parametrize("case,mode", [("F1", "source"), ("F2", "confirm")])
def test_task_owners_do_not_default_to_one_another(case, mode):
    for view in capture(case).values():
        a, b = view["task.arrange"], view["task.review"]
        assert a.mode == b.mode == mode
        if mode == "source":
            assert a.value != b.value and a.evidence != b.evidence
        else:
            assert a.value is b.value is None


@pytest.mark.parametrize("target", list("ABC"))
@pytest.mark.parametrize("mutation", ["extra_reason", "condition", "dose", "omit", "owner"])
def test_no_downstream_work_after_changed_protected_content(target, mutation):
    calls = []

    def compose(part, digest, blocks):
        calls.append(part)
        obj = staged._wire(part, digest, blocks)
        if part == target:
            rows = {r["slot"]: r for r in obj["blocks"]}
            if mutation == "extra_reason":
                rows["task1.arrange"]["reason"] = "background1.history"
            elif mutation == "condition":
                rows["item1.conditional"]["value"] += " changed"
            elif mutation == "dose":
                rows["item2.dose"]["evidence"] = ["item2.prior"]
            elif mutation == "omit":
                obj["blocks"].remove(rows["item1.hold"])
            elif mutation == "owner":
                rows["task2.review"].update(rows["task1.arrange"], slot="task2.review")
        return obj

    result = staged.run("S19", compose=compose)
    assert result.status == "blocked" and result.reason == "view_mismatch"
    assert calls == list("ABC"[:"ABC".index(target) + 1])
    assert not result.view_hashes


def test_final_assembly_rechecks_earlier_views_after_last_callback():
    saved = {}

    def compose(part, digest, blocks):
        saved[part] = staged._wire(part, digest, blocks)
        if part == "C":
            saved["A"]["blocks"].pop()
        return saved[part]

    result = staged.run("M3", compose=compose)
    assert (result.stage, result.reason) == ("assemble", "stale_view")
    assert not result.view_hashes


def test_mapping_drift_stops_the_run(monkeypatch):
    monkeypatch.setattr(staged, "PROFILE_SHA256", "f" * 64)
    result = staged.run("M2")
    assert result.stage == "source" and result.status == "blocked"


def test_reject_orphan_or_conflicting_regimen():
    _, facts = staged.source("M2")
    with pytest.raises(ValueError, match="missing_history"):
        staged._plan([f for f in facts if f.slot != "item.prior"])
    with pytest.raises(ValueError, match="conflicting_interruption"):
        staged._plan([*facts, replace(facts[-1], slot="item.resume_prior")])


def test_source_change_after_validation_invalidates_all_views(monkeypatch):
    original = staged.source

    def change_source(part, digest, blocks):
        if part == "C":
            monkeypatch.setattr(staged, "source", lambda _: original("H4"))
        return staged._wire(part, digest, blocks)

    out = staged.run("H1", compose=change_source)
    assert (out.stage, out.reason) == ("assemble", "stale_source")
    assert not out.view_hashes


def test_unexpected_failure_has_no_partial_output_or_sensitive_detail():
    def broken(part, digest, blocks):
        raise RuntimeError("do not echo")

    result = staged.run("H1", compose=broken)
    assert result.status == "blocked" and result.reason == "stage_error"
    assert "do not echo" not in repr(result) and not result.view_hashes


def test_cli_emits_metadata_only(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["haz06_staged.py", "--json"])
    assert staged.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["archive_challenge"]["view_hashes"] == []
    assert len(report["controls"]) == 11
    for run in report["controls"].values():
        assert set(run) == {"status", "stage", "reason", "stages", "source_sha256", "view_hashes"}
