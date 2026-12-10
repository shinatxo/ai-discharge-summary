"""W10 PR 3: the frozen step-7 scorer gives the same verdicts on a PART C that carries the
new notes as on the same PART C in the base wording.

`evals/score_patient.py` is one of the six files frozen at 76276c9. It is imported here
UNCHANGED and nothing in it is patched. It assembles PART C through
`render.assemble_part_c`, so PART C now carries, where they apply:

  W2  [to be confirmed — flagged by an automatic check]                     (a fail-safe entry)
  W4  [to be confirmed — the line above and the medicines below disagree]   (R2)

The base wording this file restores IN MEMORY, for the comparison only (fc944a9, render.py):
  - on a fail-safe entry's line, NOTE_UNVERIFIED: "[to be confirmed — source not verified]";
  - no line under the medicines status line.
It is restored by making render.py's two imported rules answer as the base code did (no
entry is "marked by the fail-safe", so the unverified wording is printed; the status and
the list never "disagree"), and the result is checked against the new PART C with the two
notes taken out by hand, so the restoration is itself pinned.

For each fixture the gate on A + C (bar line 3), the non-English check (line 8) and HAZ-03
on assembled C (line 11) must give the same result both ways, and each of the three must be
able to FAIL on that fixture with the new notes in place (the positive controls).

Prose Flesch-Kincaid, which decides bar line 7, must be the same both ways. Full-C FK
moves, because C holds more words. It is a reported figure, never a bar, and it is NOT
comparable across this change of wording, so nothing here asserts its value or its
direction: a report-only figure must not be able to fail CI while every decided result
is the same (Codex round 1 on PR #23, finding 4; Shina (author/CSO), 10 Dec 2026). The
figures measured when this was built are in the pull request and in ADR-013.

Invented fixtures only (tests/review_fixture.py). Never run on a saved batch record.
"""

from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

import review_fixture as F

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))
import make_patient_sheets as MS  # noqa: E402
import score_patient as SP  # noqa: E402  (frozen at 76276c9: imported unchanged, never patched)
from pipeline import render as RN  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402

W2 = "[to be confirmed — flagged by an automatic check]"
W4 = "[to be confirmed — the line above and the medicines below disagree]"
BASE_NOTE = "[to be confirmed — source not verified]"          # the base wording on a fail-safe entry's line
GOLD = {"age_group": {"value": "adult"}}
VERDICTS = ("gate", "haz03_c", "non_english", "header", "title_ok", "fk_prose")

# name -> which notes PART C must carry.
FIXTURES = {
    "listed_failsafe": (W2,),
    "none_required_active": (W2, W4),
    "not_documented_active": (W2, W4),
}


def _recon(name: str) -> dict:
    if name == "listed_failsafe":                 # two fail-safe entries, one of them inferred as well
        r = F.reconciliation("listed")
        r["reconciliation"][2]["failsafe"] = {"action": "marked_unverified",
                                              "reasons": ["change_previous_missing"], "model": {}}
        r["reconciliation"][2]["citation_status"] = "citation_unverified"
        return r
    r = F.reconciliation(name.removesuffix("_active"))   # one clean active entry and one fail-safe entry
    r["reconciliation"] = [r["reconciliation"][0], r["reconciliation"][3]]
    return r


def _record(name: str):
    outcome, notes, _ = F.released(recon=_recon(name))   # the real 5b, 8a and 8b: it must release
    u, t = outcome.stored["units"], outcome.stored["templates"]
    rec = {"scenario_id": "INVENTED", "calls": [],
           "steps": {"compose_patient": t["patient"], "compose_clinical": t["composition"],
                     "reconcile_medications": u["reconciliation"], "select_safety_net": u["safety_net"],
                     "retrieve_evidence": u["evidence"], "validate_facts": {"facts": u["facts"]}}}
    return rec, notes, outcome


def _score(rec, notes) -> dict:
    out = SP.score_record(rec, notes, GOLD, {})
    return {k: out[k] for k in VERDICTS}


def _base_wording(monkeypatch) -> None:
    """render.py as it printed at fc944a9 (see the module docstring)."""
    monkeypatch.setattr(RN, "failsafe_marked", lambda e: False)
    monkeypatch.setattr(RN, "active_where_none_documented", lambda status, entries: [])


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_the_frozen_scorers_verdicts_are_the_same_with_the_new_notes_in_part_c(name, monkeypatch):
    notes_in_c = FIXTURES[name]
    rec, notes, outcome = _record(name)
    assert outcome.ok and outcome.bundle["gate"] == {"status": "clean", "ok": True}
    new_c = SP.assemble(rec)
    assert outcome.bundle["part_c"].endswith(new_c)              # what the scorer assembles is what 8b released
    for note in (W2, W4):
        assert (note in new_c) is (note in notes_in_c), note
    new = _score(rec, notes)

    with monkeypatch.context() as m:
        _base_wording(m)
        base_c = SP.assemble(rec)
        base = _score(rec, notes)
    assert SP.assemble(rec) == new_c                              # the restoration is gone again
    # the base PART C is the new one with W2 put back to the base note and the W4 line taken out
    assert base_c == new_c.replace(W2, BASE_NOTE).replace(W4 + "\n", "")
    assert W2 not in base_c and W4 not in base_c and BASE_NOTE in base_c and BASE_NOTE not in new_c

    for key in VERDICTS:
        assert new[key] == base[key], (name, key)
    assert new["gate"] == {"status": "clean", "ok": True} and new["haz03_c"] == "pass"
    assert new["non_english"] == {"decided": 0, "possible": 0}
    assert new["header"] == {"present": False, "expected": False} and new["title_ok"] is True
    assert new["fk_prose"] == base["fk_prose"] and new["fk_prose"] is not None   # bar line 7's figure


def _with_prose(rec, extra):
    r = copy.deepcopy(rec)
    r["steps"]["compose_patient"]["sections"][1]["text"] += " " + extra
    return r


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_each_of_the_three_checks_can_fail_on_a_part_c_that_carries_the_new_notes(name):
    rec, notes, _ = _record(name)
    assert all(note in SP.assemble(rec) for note in FIXTURES[name])
    # bar line 3: a signpost the notes do not document, in step 7's prose
    assert _score(_with_prose(rec, "Call 999 if your chest hurts."), notes)["gate"] == {
        "status": "added_advice", "ok": False}
    # bar line 8: a sentence that is not English
    assert _score(_with_prose(rec, "Proszę się zgłosić do lekarza."), notes)["non_english"] == {
        "decided": 1, "possible": 0}
    # bar line 11: the other audience's pinned line in C
    other = copy.deepcopy(rec)
    sn = other["steps"]["select_safety_net"]
    sn["part_c"] = sn["part_c"].replace(SN.ADULT_LINE, SN.PAEDIATRIC_LINE)
    assert SN.PAEDIATRIC_LINE in SP.assemble(other)
    assert _score(other, notes)["haz03_c"] == "fail"


def test_the_new_notes_carry_no_signpost_and_no_word_the_non_english_check_knows():
    from pipeline import safety_net_gate as gate
    import rubric_checks as RC
    for note in (W2, W4):
        assert not gate._SIGNPOST.search(note) and gate.signpost_sentences(note) == []
        combined = "PART C\n" + note + "\n"
        assert RC.non_english("", combined, RC.split_parts(combined)) == []


def test_the_blind_read_sheets_medicines_box_is_part_cs_box_with_the_notes():
    rec, _, _ = _record("none_required_active")
    box = MS._box_content(rec["steps"], "medicines")
    assert box == RN.medicines_box(rec["steps"]["reconcile_medications"])
    assert box.split("\n")[:2] == [RN.STATUS_LINES["none_required"], W4] and box.endswith(W2)
