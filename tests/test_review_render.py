"""src/generate/review_render.py — the checks that guard a re-render, and the summaries
(W10, ADR-013). Invented fixtures only (tests/review_fixture.py)."""

from __future__ import annotations

import copy

import pytest

import review_fixture as F

import review_render as RR  # noqa: E402
from pipeline import assemble as AS  # noqa: E402
from pipeline import orchestrate as O  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402


def inputs(**kw):
    outcome, _notes, _trace = F.released(**kw)
    s = outcome.stored
    i, step7 = RR.inputs_from(s["units"], s["templates"], s["generated_on"])
    return copy.deepcopy(i), copy.deepcopy(step7), outcome


def code(fn, *a, **k):
    with pytest.raises(RR.ReviewError) as e:
        fn(*a, **k)
    return e.value.code


def test_this_module_is_outside_the_pipeline_package_so_pipeline_version_ignores_it():
    from pathlib import Path
    package = Path(O.__file__).resolve().parent
    for name in ("review_render.py", "review_record.py", "review_app.py"):
        assert (package.parent / name).is_file() and not (package / name).exists()
    assert Path(RR.__file__).resolve().parent == package.parent


def test_pinned_line_must_be_canonical_and_in_part_c():
    i, step7, _ = inputs()
    i["safety_net"] = dict(i["safety_net"], part_c="Rest at home.")            # the line is gone
    assert code(RR.render, i, step7) == "pinned_line_missing"
    i, step7, _ = inputs()
    improvised = "If you are worried, come back to the ward."
    i["safety_net"] = dict(i["safety_net"], pinned_line=improvised, part_ab=improvised, part_c=improvised)
    assert code(RR.render, i, step7) == "pinned_line_missing"                   # present, but not pinned


@pytest.mark.parametrize("advice", [None, "", "Rest at home.", "Rest.\nDrink fluids."])
def test_an_edited_advice_always_renders_with_the_pinned_line(advice):
    i, step7, _ = inputs()
    i["safety_net"] = RR.safety_net_for_render(i["safety_net"], advice)
    out = RR.render(i, step7)
    assert SN.ADULT_LINE in out["c_body"] and SN.ADULT_LINE in out["part_a"] and SN.ADULT_LINE in out["part_b"]
    if advice:
        assert SN.AB_PINNED_LABEL in out["part_a"] and advice in out["c_body"]


def test_advice_that_the_gate_could_not_read_in_part_a_is_refused():
    i, step7, _ = inputs()
    i["safety_net"] = RR.safety_net_for_render(i["safety_net"], "Rest.\nFOLLOW UP:\nCall the ward.")
    assert code(RR.render, i, step7) == "advice_not_readable"


def test_a_placeholder_left_in_any_document_is_refused():
    i, step7, _ = inputs()
    i["safety_net"] = dict(i["safety_net"], part_ab=SN.ADULT_LINE + " {{SAFETY_NET}}")
    assert code(RR.render, i, step7) == "placeholder_unfilled"


def test_a_step_block_that_is_not_in_part_a_exactly_once_is_refused():
    assert code(RR._block, ["A:", "x", "A:", "x"], ["A:", "x"]) == "block_not_found"
    assert code(RR._block, ["A:", "x"], ["B:", "y"]) == "block_not_found"
    assert RR._block(["h", "A:", "x", "t"], ["A:", "x"]) == {"start_line": 1, "end_line": 3}


def test_a_render_that_8a_refuses_is_render_failed_with_the_step_code_only():
    i, step7, _ = inputs()
    i["reconciliation"]["reconciliation"][0]["tag"] = "doubled"
    with pytest.raises(RR.ReviewError) as e:
        RR.render(i, step7)
    assert e.value.code == "render_failed" and e.value.detail == {"step_code": "bad_input"}
    assert code(RR.inputs_from, {"facts": {}}, {}, "2026-12-04") == "render_failed"


def test_a_clinician_touched_entry_renders_without_a_mark_and_the_stored_entry_is_not_changed():
    i, step7, outcome = inputs()
    stored = outcome.stored["units"]["reconciliation"]
    before = copy.deepcopy(stored)
    content = RR.generated_5a(stored)
    assert [e["marks"] for e in content["entries"]] == [[], ["notes_disagree"], ["inferred"], ["unverified"]]
    for e in content["entries"][1:]:
        e.update(marks=[], clinician="confirmed")
    recon = RR.recon_for_render(stored, content)
    assert stored == before
    assert recon["reconciliation"][0] is stored["reconciliation"][0]            # untouched: as stored
    assert [AS.med_line(e) for e in recon["reconciliation"]] == [
        "- Amoxicillin 500mg TDS — NEW", "- Ramipril 2.5mg OD — DECREASED (was 5mg)",
        "- Zyxoprine 10mg ON — CONTINUED", "- Paracetamol 1g QDS — CONTINUED"]
    assert stored["reconciliation"][2]["basis"] == "inferred_from_dh"           # what the model wrote stays


def test_changed_document_names_sections_by_fixed_keys_in_a_b_and_c():
    _, _, outcome = inputs()
    a, b = outcome.bundle["part_a"], outcome.bundle["part_b"]
    c = outcome.bundle["part_c"].split("\n\n", 1)[1]
    assert RR.changed_document("part_a", a, a.replace("Cough and fever.", "Cough, fever."))[
        "sections_changed"] == ["presenting_complaint"]
    assert RR.changed_document("part_a", a, a.replace("AGE / SEX: 58-year-old woman", "AGE / SEX: 59F"))[
        "sections_changed"] == ["header"]
    assert RR.changed_document("part_a", a, a.replace("Not documented.", "For resuscitation."))[
        "sections_changed"] == ["resuscitation_status"]
    assert RR.changed_document("part_b", b, b + "PS: thank you.\n")["sections_changed"] == ["safety_net"]
    out = RR.changed_document("part_c", c, c.replace("We gave you antibiotic tablets.", "We gave you tablets."))
    assert out["sections_changed"] == ["what_we_did"] and out["banner_removed"] is True
    assert set(out) <= {"kind", "lines_before", "lines_after", "lines_added", "lines_removed",
                        "sections_changed", "banner_removed"}
    every = RR.changed_document("part_a", a, "x\n")["sections_changed"]
    assert every and set(every) <= set(RR.SECTION_KEYS)


def test_unit_hashes_are_canonical_and_change_with_any_value():
    _, _, outcome = inputs()
    content = RR.generated_5a(outcome.stored["units"]["reconciliation"])
    same = {"entries": copy.deepcopy(content["entries"]), "discharge_status": content["discharge_status"]}
    assert RR.sha256_json(content) == RR.sha256_json(same)
    for field in RR.VALUE_FIELDS:
        other = copy.deepcopy(content)
        other["entries"][0][field] = "changed"
        assert RR.sha256_json(other) != RR.sha256_json(content), field


def test_a_block_is_located_whatever_space_ends_its_lines_and_required_as_the_document_shows_it():
    doc = ["Title", "Your medicines ", "  - Drug A", "", "tail"]
    assert RR.locate(doc, ["Your medicines", "- Drug A"]) == ["Your medicines ", "  - Drug A"]
    assert RR.locate(doc, ["Your medicines", "- Drug B"]) is None
    assert RR.has_lines(doc, ["Your medicines ", "  - Drug A"]) and not RR.has_lines(doc, ["Your medicines", "- Drug A"])


def test_a_block_code_should_have_rendered_and_did_not_closes_the_render(monkeypatch):
    """Fail closed: a block that cannot be found is never just left unprotected."""
    i, step7, _ = inputs()
    real = RR.locate
    expected = sum(len(blocks) for blocks in RR.render(i, step7)["required"].values())
    assert expected == 11                       # this generation: 4 in A, 4 in B, 3 in C
    for nth in range(expected):                 # whichever one is not found
        calls = []

        def locate(doc_lines, block_lines, nth=nth, calls=calls):
            calls.append(1)
            return None if len(calls) == nth + 1 else real(doc_lines, block_lines)
        monkeypatch.setattr(RR, "locate", locate)
        assert code(RR.render, i, step7) == "block_not_found", nth


def test_the_status_table_every_status_against_every_kind_of_list():
    def content(status, tags):
        return {"discharge_status": status, "entries": [{"tag": t, "marks": []} for t in tags]}
    lists = {"none": [], "not_active": ["stopped", "withheld"], "active": ["stopped", "new"]}
    refused = {("none_required", "active"), ("not_documented", "active"), ("listed", "none")}
    for status in AS.MED_STATUSES:
        for kind, tags in lists.items():
            conflict = RR.status_conflict(content(status, tags))
            assert (conflict is not None) is ((status, kind) in refused), (status, kind)
    assert RR.status_conflict(content("listed", [])) == {"reason": "listed_without_entries", "entries": []}
    assert RR.status_conflict(content("none_required", ["stopped", "new"])) == {
        "reason": "active_entry_under_no_list", "entries": [1]}
