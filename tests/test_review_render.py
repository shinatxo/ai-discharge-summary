"""src/generate/review_render.py — the checks that guard a re-render, and the summaries
(W10, ADR-013). Invented fixtures only (tests/review_fixture.py)."""

from __future__ import annotations

import copy
import json

import pytest

import review_fixture as F

import review_render as RR  # noqa: E402
from pipeline import assemble as AS  # noqa: E402
from pipeline import orchestrate as O  # noqa: E402
from pipeline import render as RN  # noqa: E402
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


def test_a_step_units_line_range_is_its_anchored_block_and_holds_the_units_lines_to_the_letter():
    """The range the SPA shows a step unit at is the block's reported place in PART A. It is not
    searched for, so a second copy of the lines elsewhere in PART A changes nothing."""
    located = [{"block": "medications", "lines": ["A:", "x"], "ends": True, "start": 1},
               {"block": "safety_net", "lines": ["B:", "y "], "ends": True, "start": 6}]
    assert RR._step_block(located, "medications", ["A:", "x"]) == {"start_line": 1, "end_line": 3}
    assert code(RR._step_block, located, "safety_net", ["B:", "y"]) == "block_not_found"     # space at a line's end
    assert code(RR._step_block, located, "medications", ["A:", "z"]) == "block_not_found"
    i, step7, _ = inputs(advice=True)
    out = RR.render(i, step7)
    a = out["part_a"].split("\n")
    for unit, label in ((RR.UNIT_5A, "MEDICATIONS:"), (RR.UNIT_5B, "SAFETY NET:")):
        at = out["blocks"][unit]
        assert a[at["start_line"]] == label and a[at["end_line"]] == "" and a[at["end_line"] - 1] != ""


# A copy of a step unit's lines in PART A (the author's ruling of 12 Dec 2026, about 12:45). The place
# of a step unit's block comes from 8a. But the unit's lines must also stand EXACTLY ONCE in PART A,
# matched to the letter as the search at cfb55a0 matched them, or the render closes. Why: with a
# second copy in model prose the draft would open; a 5a edit would then render the real box again
# and leave the copy as generated, and the summary the clinician signs would show two medicines
# boxes, one of them stale. This pull request makes no draft reviewable that the base refused.
PROSE_IN_PART_A = {   # what a prose section is made to hold -> (its text, does the render stay open)
    "the_medicines_block_to_the_letter_after_a_sentence": (lambda block, box: "Seen today.\n" + block, False),
    "the_medicines_block_to_the_letter_and_nothing_else": (lambda block, box: block, False),
    "the_medicines_block_then_more_prose": (lambda block, box: block + "\nNothing else.", False),
    "the_box_without_its_label": (lambda block, box: "Seen today.\n" + box, True),
    "the_label_alone": (lambda block, box: "Seen today.\nMEDICATIONS:\nNothing else.", True),
    "the_block_with_its_box_lines_indented": (lambda block, box: "Seen today.\n" + block.replace("\n", "\n "), True),
    "the_block_with_space_after_its_label": (lambda block, box: "Seen today.\nMEDICATIONS: \n" + box, True),
    "the_block_less_its_last_line": (lambda block, box: "Seen today.\n" + block.rsplit("\n", 1)[0], True),
}


@pytest.mark.parametrize("heading", ["presenting_complaint", "follow_up"])       # above the real box, and below it
@pytest.mark.parametrize("name", sorted(PROSE_IN_PART_A))
def test_a_step_units_lines_must_stand_exactly_once_in_part_a_or_the_render_closes(name, heading):
    make, stays_open = PROSE_IN_PART_A[name]
    i, step7, outcome = inputs()
    assert len(i["reconciliation"]["reconciliation"]) >= 2             # a box of several lines
    plain = RR.render(copy.deepcopy(i), step7)
    box = AS.meds_box_a(i["reconciliation"])
    block = "MEDICATIONS:\n" + box
    section = next(s for s in i["composition"]["sections"] if s["part"] == "part_a" and s["heading"] == heading)
    text = make(block, box)
    added = text.count("\n") - section["text"].strip().count("\n")
    section["text"] = text
    assert AS.assemble_clinical(copy.deepcopy(i))["part_a"].count(block + "\n") == (1 if stays_open else 2)   # 8a itself renders it
    if not stays_open:
        assert code(RR.render, i, step7) == "block_not_found"
        stored = copy.deepcopy(outcome.stored)
        stored["templates"]["composition"] = i["composition"]
        assert code(RR.generated, {}, {}, stored["units"], stored["templates"], stored["generated_on"]) == "rerender_mismatch"
        return
    out = RR.render(i, step7)
    a = out["part_a"].split("\n")
    # the real blocks' own ranges: moved down by the lines the prose gained, where the prose stands above them
    shift = {RR.UNIT_5A: added if heading == "presenting_complaint" else 0, RR.UNIT_5B: added}
    for unit in (RR.UNIT_5A, RR.UNIT_5B):
        assert out["blocks"][unit] == {k: v + shift[unit] for k, v in plain["blocks"][unit].items()}, unit
    at = out["blocks"][RR.UNIT_5A]
    assert a[at["start_line"]:at["end_line"]] == block.split("\n")
    assert a[at["start_line"] - 1] == "" and a[at["end_line"]] == ""       # the real box, by itself
    assert RR.final_document("part_a", out, None) == out["part_a"]


@pytest.mark.parametrize("copies,ok", [(0, False), (1, True), (2, False), (3, False)])
def test_the_count_of_a_step_units_lines_only_refuses(copies, ok):
    """Exactly once, to the letter, as the search at cfb55a0 matched: every line of the unit,
    whole, next to each other. The count chooses no place: it answers nothing but a refusal."""
    unit = ["MEDICATIONS:", "- a", "- b"]
    part_a = ["t", ""] + [line for _ in range(copies) for line in unit + [""]] + ["end"]
    if ok:
        assert RR._stands_once(part_a, unit) is None
    else:
        assert code(RR._stands_once, part_a, unit) == "block_not_found"
    # lines that only read like the unit are not copies of it
    near = ["MEDICATIONS: ", "- a", "- b", "", " MEDICATIONS:", " - a", " - b", "", "MEDICATIONS:", "- a", "", "- b", "", "MEDICATIONS:", "- a", "- b extra"]
    if ok:
        assert RR._stands_once(part_a + near, unit) is None
    assert code(RR._stands_once, near, unit) == "block_not_found"


def test_the_render_holds_both_blocks_to_standing_once_in_every_document(monkeypatch):
    """W10 PR B (R6): the medicines box and the safety-net block, in PART A, B and C, each counted
    outside the other's place. (Until then: both step units, in PART A only.) The call is held
    here: each document's lines, the block's own lines there, and where the other block stands."""
    i, step7, _ = inputs(advice=True)
    asked = []
    monkeypatch.setattr(RR, "_stands_once", lambda lines, block, outside=None: asked.append((list(lines), list(block), outside)))
    out = RR.render(i, step7)
    docs = {"part_a": out["part_a"].split("\n"), "part_b": out["part_b"].split("\n"), "part_c": out["c_body"].split("\n")}
    want = []
    for doc in RR.DOCS:
        two = {b["block"]: b for b in out["required"][doc] if b["block"] in RR.ENDING_BLOCKS}
        assert set(two) == set(RR.ENDING_BLOCKS)
        for name, other in ((RR.BLOCK_MEDS, RR.BLOCK_SAFETY_NET), (RR.BLOCK_SAFETY_NET, RR.BLOCK_MEDS)):
            place = (two[other]["start"], two[other]["start"] + len(two[other]["lines"]))
            want.append((docs[doc], two[name]["lines"], place))
    assert asked == want and len(asked) == 6
    a = docs["part_a"]
    units = [a[out["blocks"][u]["start_line"]:out["blocks"][u]["end_line"]] for u in (RR.UNIT_5A, RR.UNIT_5B)]
    assert [asked[0][1], asked[1][1]] == units and units[0][0] == "MEDICATIONS:" and units[1][0] == "SAFETY NET:"
    monkeypatch.undo()
    refuse = {"n": 0}

    def last_one_refused(lines, block, outside=None):
        refuse["n"] += 1
        if refuse["n"] == 6:
            raise RR.ReviewError("block_not_found")
    monkeypatch.setattr(RR, "_stands_once", last_one_refused)
    assert code(RR.render, i, step7) == "block_not_found" and refuse["n"] == 6


@pytest.mark.parametrize("outside,ok", [(None, False), ((2, 5), True), ((6, 9), True), ((1, 5), True), ((3, 5), False),
                                        ((2, 4), False), ((5, 6), False)])
def test_a_copy_is_not_counted_only_where_it_stands_whole_inside_the_other_blocks_place(outside, ok):
    """R6, ruling 3. Two places: lines 2-4 and 6-8. `outside` is the other block's place (start,
    end, end exclusive): a place wholly inside it is that block's text and is not counted."""
    unit = ["MEDICATIONS:", "- a", "- b"]
    lines = ["t", ""] + unit + [""] + unit + ["", "end"]
    assert RR.occurrences(lines, unit) == [2, 6]
    if ok:
        assert RR._stands_once(lines, unit, outside) is None
    else:
        assert code(RR._stands_once, lines, unit, outside) == "block_not_found"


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


# --- the anchored render (Codex re-check 2 on PR #24; ADR-013, the anchored-block design) -----------
# At render NO block is searched for. The layout code reports where it put each one and the review
# checks the lines there (`_anchored`). Every way a report can be wrong closes the render.

EVERY_BLOCK = {"advice": True, "held": True, "language": True, "resus_documented": True,
               "contradiction": [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "ramipril 2.5mg OD")]}
WRONG_SPANS = {   # name: what is done to ONE reported span (a list of spans comes back)
    "not_reported": lambda s: [],
    "reported_twice": lambda s: [s, dict(s)],
    "one_line_early": lambda s: [dict(s, start=s["start"] - 1, end=s["end"] - 1)],
    "one_line_late": lambda s: [dict(s, start=s["start"] + 1, end=s["end"] + 1)],
    "one_line_short_at_the_top": lambda s: [dict(s, start=s["start"] + 1)],
    "one_line_long_at_the_top": lambda s: [dict(s, start=s["start"] - 1)],
    "one_line_short_at_the_end": lambda s: [dict(s, end=s["end"] - 1)],
    "one_line_long_at_the_end": lambda s: [dict(s, end=s["end"] + 1)],
    "past_the_end_of_the_document": lambda s: [dict(s, start=10 ** 6, end=10 ** 6 + s["end"] - s["start"])],
    "before_the_document": lambda s: [dict(s, start=s["start"] - 10 ** 6, end=s["end"] - 10 ** 6)],
    "a_start_that_is_not_a_whole_number": lambda s: [dict(s, start=str(s["start"]))],
    "a_start_that_is_true": lambda s: [dict(s, start=True, end=True + s["end"] - s["start"])],
    "an_end_that_is_a_fraction": lambda s: [dict(s, end=float(s["end"]))],
    "no_start": lambda s: [{k: v for k, v in s.items() if k != "start"}],
    "no_end": lambda s: [{k: v for k, v in s.items() if k != "end"}],
    "a_name_the_review_does_not_derive": lambda s: [dict(s, block="another_block")],
    "under_a_heading_it_does_not_have": lambda s: [dict(s, heading="vte_assessment")],
    "not_an_object": lambda s: [None],
}


def _spans_of(i, step7):
    clinical, spans = AS.clinical_with_spans(copy.deepcopy(i))
    return spans["part_a"], spans["part_b"]


def test_every_block_of_a_real_render_is_where_the_layout_reports_it_with_the_documents_own_lines():
    i, step7, _ = inputs(**EVERY_BLOCK)
    out = RR.render(i, step7)
    a, b = _spans_of(i, step7)
    assert [len(a), len(b)] == [7, 7] and [len(out["required"][d]) for d in RR.DOCS] == [7, 7, 4]
    for doc, spans in (("part_a", a), ("part_b", b)):
        lines = out[doc].split("\n")
        at = {(s["block"], s.get("heading")): s for s in spans}
        for block in out["required"][doc]:
            key = next(k for k in at if k[0] == block["block"])
            assert block["start"] == at[key]["start"] and len(block["lines"]) == at[key]["end"] - at[key]["start"]
            assert lines[block["start"]:block["start"] + len(block["lines"])] == block["lines"]
    # the view's order is kept: the blocks as derived, then the pointers
    assert [x["block"] for x in out["required"]["part_a"]] == [
        "identifiers_line", "language_line", "contradictions", "resuscitation_status", "medications", "safety_net", "held_back"]
    assert [x["block"] for x in out["required"]["part_c"]] == ["translation_header", "medications", "pinned_line", "safety_net"]


@pytest.mark.parametrize("wrong", sorted(WRONG_SPANS))
def test_a_block_that_is_not_where_the_layout_reports_it_closes_the_render(monkeypatch, wrong):
    """Fail closed: a block that is not at its reported place is never just left unprotected,
    and never looked for somewhere else. Each of the 17 reported blocks of this generation in
    turn (7 in A, 7 in B, 3 in C), wrong in one way."""
    i, step7, _ = inputs(**EVERY_BLOCK)
    assert RR.render(i, step7)
    real_ab, real_c = AS.clinical_with_spans, RN.part_c_with_spans
    n_a, n_b = (len(x) for x in _spans_of(i, step7))
    n_c = len(real_c(step7, i["reconciliation"], i["safety_net"], i["language"])[1])
    assert (n_a, n_b, n_c) == (7, 7, 3)
    closed = 0
    for nth in range(n_a + n_b + n_c):
        def damaged(spans, k):
            return spans[:k] + WRONG_SPANS[wrong](spans[k]) + spans[k + 1:]

        def ab(inp, nth=nth):
            clinical, spans = real_ab(inp)
            if nth < n_a:
                spans = dict(spans, part_a=damaged(spans["part_a"], nth))
            elif nth < n_a + n_b:
                spans = dict(spans, part_b=damaged(spans["part_b"], nth - n_a))
            return clinical, spans

        def c(*args, nth=nth):
            text, spans = real_c(*args)
            return text, (damaged(spans, nth - n_a - n_b) if nth >= n_a + n_b else spans)
        monkeypatch.setattr(AS, "clinical_with_spans", ab)
        monkeypatch.setattr(RN, "part_c_with_spans", c)
        is_pointer = nth in (n_a - 1, n_a + n_b - 1) or (nth < n_a + n_b and (real_ab(i)[1]["part_a"] + real_ab(i)[1]["part_b"])[nth]["block"] == "held_back")
        if wrong == "under_a_heading_it_does_not_have" and not is_pointer:
            # a heading on a block that is no pointer: the block is then not the one derived
            assert code(RR.render, i, step7) == "block_not_found", nth
        else:
            assert code(RR.render, i, step7) == "block_not_found", (wrong, nth)
        closed += 1
    assert closed == 17


@pytest.mark.parametrize("spans", [None, [], "spans", {"part_a": []}, {"part_a": None, "part_b": None}, 7])
def test_spans_that_are_not_spans_close_the_render(monkeypatch, spans):
    i, step7, _ = inputs()
    real = AS.clinical_with_spans
    monkeypatch.setattr(AS, "clinical_with_spans", lambda inp: (real(inp)[0], spans))
    assert code(RR.render, i, step7) == "block_not_found"


PIN = SN.ADULT_LINE
ID, MED, SEC, PTR = ["ID"], ["M:", "- a", "- b"], ["S:", "s1", "", PIN], AS.HELD_BACK_LINE
DOC = ["t", ""] + ID + [""] + MED + ["", "H1:", PTR, "", "H2:", PTR, ""] + SEC + [""]
DERIVED = [("identifiers_line", "ID"), ("language_line", None), ("medications", "\n".join(MED)),
           ("pinned_line", PIN), ("safety_net", "\n".join(SEC))]
REPORTED = [{"block": "identifiers_line", "start": 2, "end": 3}, {"block": "medications", "start": 4, "end": 7},
            {"block": "held_back", "heading": "h1", "start": 8, "end": 10},
            {"block": "held_back", "heading": "h2", "start": 11, "end": 13},
            {"block": "safety_net", "start": 14, "end": 18}]


def _anchor(doc=None, derived=None, held=("h1", "h2"), reported=None):
    return RR._anchored(DOC if doc is None else doc, DERIVED if derived is None else derived, list(held),
                        REPORTED if reported is None else reported)


def _changed(index, **change):
    return [dict(s, **change) if k == index else s for k, s in enumerate(REPORTED)]


def test_the_anchored_blocks_are_listed_in_the_views_order_each_with_its_place_and_its_own_lines():
    assert _anchor() == [
        {"block": "identifiers_line", "lines": ["ID"], "ends": False, "start": 2},
        {"block": "medications", "lines": MED, "ends": True, "start": 4},
        {"block": "pinned_line", "lines": [PIN], "ends": False, "start": 17},       # the section's last line
        {"block": "safety_net", "lines": SEC, "ends": True, "start": 14},
        {"block": "held_back", "lines": ["H1:", PTR], "ends": False, "start": 8},
        {"block": "held_back", "lines": ["H2:", PTR], "ends": False, "start": 11}]


def test_the_lines_kept_are_the_documents_own_and_the_pointer_pair_is_held_to_the_letter():
    spaced = ["t", ""] + ID + [""] + ["M: ", "  - a", "- b  "] + ["", "H1:", PTR, "", "H2:", PTR, ""] + SEC[:3] + [PIN + "  ", ""]
    got = {(b["block"], b["start"]): b["lines"] for b in _anchor(doc=spaced)}
    assert got[("medications", 4)] == ["M: ", "  - a", "- b  "] and got[("pinned_line", 17)] == [PIN + "  "]
    assert got[("safety_net", 14)] == SEC[:3] + [PIN + "  "]
    for k, line in ((8, " H1:"), (9, PTR + " "), (12, " " + PTR)):
        indented = list(DOC)
        indented[k] = line
        assert code(_anchor, doc=indented) == "block_not_found", k


ANCHOR_REFUSED = {
    "the_pointers_reported_in_the_other_order": lambda: dict(reported=[REPORTED[0], REPORTED[1], dict(REPORTED[3], start=8, end=10),
                                                                     dict(REPORTED[2], start=11, end=13), REPORTED[4]]),
    "a_pointer_derived_and_not_reported": lambda: dict(reported=REPORTED[:3] + REPORTED[4:]),
    "a_pointer_reported_and_not_derived": lambda: dict(held=("h1",)),
    "no_pointer_derived_and_two_reported": lambda: dict(held=()),
    "a_block_derived_and_not_reported": lambda: dict(reported=REPORTED[1:]),
    "a_block_reported_and_not_derived": lambda: dict(derived=DERIVED[1:]),
    "the_same_block_reported_twice": lambda: dict(reported=REPORTED + [REPORTED[0]]),
    "the_lines_there_are_another_blocks": lambda: dict(reported=_changed(0, start=8, end=9)),
    "one_line_of_the_block_differs": lambda: dict(doc=DOC[:5] + ["- z"] + DOC[6:]),
    "the_medicines_box_does_not_end_there": lambda: dict(doc=DOC[:7] + ["- c"] + DOC[8:]),
    "the_section_does_not_end_there": lambda: dict(doc=DOC[:18] + ["more"]),
    "the_sections_last_line_is_not_the_pinned_sentence": lambda: dict(
        doc=DOC[:17] + ["Come back."] + DOC[18:], derived=DERIVED[:4] + [("safety_net", "\n".join(SEC[:3] + ["Come back."]))]),
    "the_pinned_sentence_is_derived_and_there_is_no_section": lambda: dict(derived=DERIVED[:4], reported=REPORTED[:4]),
    "two_reported_blocks_overlap": lambda: dict(
        doc=["a", "b", "c", ""], derived=[("re_line", "a\nb"), ("sign_off", "b\nc")], held=(),
        reported=[{"block": "re_line", "start": 0, "end": 2}, {"block": "sign_off", "start": 1, "end": 3}]),
    "a_span_of_no_lines": lambda: dict(reported=_changed(0, end=2)),
    "a_span_past_the_end": lambda: dict(reported=_changed(4, end=99)),
    # numbers that would slice to the very lines of the block, and are not a place in the document
    "numbers_below_zero_that_count_from_the_end": lambda: dict(reported=_changed(0, start=2 - len(DOC), end=3 - len(DOC))),
    "a_start_that_is_false_for_a_block_on_the_first_line": lambda: dict(
        doc=["ID", ""], derived=[("identifiers_line", "ID")], held=(), reported=[{"block": "identifiers_line", "start": False, "end": 1}]),
    "an_end_that_is_true_for_a_block_on_the_first_line": lambda: dict(
        doc=["ID", ""], derived=[("identifiers_line", "ID")], held=(), reported=[{"block": "identifiers_line", "start": 0, "end": True}]),
    "a_start_that_is_a_fraction": lambda: dict(reported=_changed(0, start=2.0)),
    "an_end_that_is_a_string": lambda: dict(reported=_changed(0, end="3")),
    "a_span_that_is_a_list": lambda: dict(reported=[["identifiers_line", 2, 3]] + REPORTED[1:]),
    # each pointer at its true place, the two listed in the other order: the report is not in the document's order
    "the_pointers_listed_in_the_other_order_each_at_its_own_place": lambda: dict(
        reported=[REPORTED[0], REPORTED[1], REPORTED[3], REPORTED[2], REPORTED[4]]),
    # Codex re-check 3 on PR #24, P3: the two pointer pairs SWAPPED IN THE DOCUMENT, the report listing them in
    # the derived order, each with its true span. Every line read is the block's; only the order they stand in is not.
    "the_pointer_pairs_swapped_in_the_document_and_reported_in_the_derived_order_at_their_true_places": lambda: dict(
        doc=DOC[:8] + DOC[11:13] + DOC[10:11] + DOC[8:10] + DOC[13:],
        reported=[REPORTED[0], REPORTED[1], dict(REPORTED[2], start=11, end=13), dict(REPORTED[3], start=8, end=10), REPORTED[4]]),
    # ... and with three pointers, any two of them the other way round in the document.
    "of_three_pointers_the_last_two_swapped_in_the_document": lambda: _three_pointers(1, 3, 2),
    "of_three_pointers_the_first_two_swapped_in_the_document": lambda: _three_pointers(2, 1, 3),
    "of_three_pointers_the_first_and_the_last_swapped_in_the_document": lambda: _three_pointers(3, 2, 1),
    "of_three_pointers_the_last_moved_to_the_top_of_the_document": lambda: _three_pointers(3, 1, 2),
    # a block on the last line, reported with an end past the document: the lines there read as the block all the same
    "a_block_on_the_last_line_reported_with_an_end_past_the_document": lambda: dict(
        doc=["t", "ID"], derived=[("identifiers_line", "ID")], held=(), reported=[{"block": "identifiers_line", "start": 1, "end": 5}]),
    "a_box_on_the_last_lines_reported_with_an_end_past_the_document": lambda: dict(
        doc=["t", "M:", "- a"], derived=[("medications", "M:\n- a")], held=(), reported=[{"block": "medications", "start": 1, "end": 9}]),
}


def _three_pointers(*printed):
    """Three pointers, printed in the order given (1, 2, 3 is the derived order) and reported in
    the DERIVED order, each at its true place."""
    doc = [line for n in printed for line in (f"H{n}:", PTR, "")]
    place = {n: 3 * k for k, n in enumerate(printed)}
    return dict(doc=doc, derived=[], held=("h1", "h2", "h3"),
                reported=[{"block": "held_back", "heading": f"h{n}", "start": place[n], "end": place[n] + 2} for n in (1, 2, 3)])


def test_three_pointers_printed_in_the_derived_order_are_each_where_they_are_reported():
    """The control for the three-pointer rows of the table below."""
    assert _anchor(**_three_pointers(1, 2, 3)) == [
        {"block": "held_back", "lines": [f"H{n}:", PTR], "ends": False, "start": 3 * (n - 1)} for n in (1, 2, 3)]


@pytest.mark.parametrize("name", sorted(ANCHOR_REFUSED))
def test_every_way_a_reported_place_can_be_wrong_is_block_not_found(name):
    assert code(_anchor, **ANCHOR_REFUSED[name]()) == "block_not_found"


@pytest.mark.parametrize("after,ok", [([""], True), (["   "], True), ([], True), (["\t"], False), (["x"], False)])
def test_the_two_blocks_a_review_can_change_must_end_at_their_reported_place(after, ok):
    doc = ["t", "M:", "- a"] + after
    args = dict(doc=doc, derived=[("medications", "M:\n- a")], held=(), reported=[{"block": "medications", "start": 1, "end": 3}])
    if ok:
        assert _anchor(**args)[0]["start"] == 1
    else:
        assert code(_anchor, **args) == "block_not_found"
    fixed = dict(args, derived=[("re_line", "M:\n- a")], reported=[{"block": "re_line", "start": 1, "end": 3}])
    assert _anchor(**fixed)[0]["ends"] is False               # a fixed block need not end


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


# =================================================================================================
# W10 follow-ups, PR A (11 Dec 2026; ADR-013 "The review follow-ups, PR A")
# =================================================================================================

# --- follow-up 2: the "Held back" pointer is located from the decision that made it --------------
# (Codex re-check 3 on PR #24, P3, is at the end of this group: the pointers' physical order.)
# CLASS: a required block found by scanning what 8a printed, so that a pointer 8a failed to print
# is simply not required. Every required block is derived from the decision and then located; a
# derived block that is not there, or a pointer that is there and was not derived, closes the render.

def _held(doc_blocks):
    return [b["lines"] for b in doc_blocks if b["block"] == RR.BLOCK_HELD]


def test_the_held_back_pointers_are_derived_from_step_6s_checks_and_located_with_their_headings():
    i, step7, _ = inputs(held=True)
    assert RR.held_pointers(i["composition"]) == {"part_a": ["treatment"], "part_b": ["gp_actions"]}
    out = RR.render(i, step7)
    assert _held(out["required"]["part_a"]) == [["TREATMENT:", AS.HELD_BACK_LINE]]
    assert _held(out["required"]["part_b"]) == [["GP ACTIONS:", AS.HELD_BACK_LINE]]
    assert _held(out["required"]["part_c"]) == []
    i, step7, _ = inputs()
    assert RR.held_pointers(i["composition"]) == {"part_a": [], "part_b": []}


@pytest.mark.parametrize("part", ["part_a", "part_b"])
def test_a_pointer_8a_did_not_print_closes_the_render_codex_recheck_1(monkeypatch, part):
    """Codex's simulation: 8a omits one document's pointer. The render used to succeed with
    one required block fewer."""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections

    def omits(p, headings, comp, held_headings, fill, *report):
        return real(p, headings, comp, set() if p == part else held_headings, fill, *report)
    monkeypatch.setattr(AS, "_render_sections", omits)
    assert code(RR.render, i, step7) == "block_not_found"


def test_a_pointer_without_its_heading_closes_the_render(monkeypatch):
    """The pointer under another heading is not the block: the lines where 8a reports the pair
    are not the pair derived."""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections

    def renamed(p, headings, comp, held_headings, fill, *report):
        out = real(p, headings, comp, held_headings, fill, *report)
        return ["TREATMENT GIVEN:" if line == "TREATMENT:" else line for line in out]
    monkeypatch.setattr(AS, "_render_sections", renamed)
    assert code(RR.render, i, step7) == "block_not_found"


def test_a_pointer_the_decision_did_not_predict_closes_the_render(monkeypatch):
    """The other direction: never fewer protected pointers than 8a prints. (Simulated: 8a holds
    back a heading step 6's decision does not say was held back, and prints and reports its
    pointer.)"""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections
    assert "risk_assessment" not in [s["heading"] for s in i["composition"]["sections"]]

    def one_more(p, headings, comp, held_headings, fill, *report):
        return real(p, headings, comp, set(held_headings) | ({"risk_assessment"} if p == "part_a" else set()), fill, *report)
    monkeypatch.setattr(AS, "_render_sections", one_more)
    printed = AS.clinical_with_spans(i)[0]["part_a"]
    assert "RISK ASSESSMENT:\n" + AS.HELD_BACK_LINE in printed and printed.count(AS.HELD_BACK_LINE) == 2
    assert code(RR.render, i, step7) == "block_not_found"


def _two_pointers_in_part_a():
    """Step 6 holds back two of PART A's headings, so 8a prints two pointers in PART A."""
    i, step7, _ = inputs(held=True)
    i["composition"]["checks"].append({"check": "section_held_back", "part": "part_a", "heading": "risk_assessment"})
    assert RR.held_pointers(i["composition"])["part_a"] == ["treatment", "risk_assessment"]      # 8a's heading order
    return i, step7


def test_two_pointers_are_held_in_the_order_derived_which_is_the_order_8a_prints_them():
    """The control for the test below: the real 8a, two pointers, each where it is reported."""
    i, step7 = _two_pointers_in_part_a()
    spans = [s for s in AS.clinical_with_spans(i)[1]["part_a"] if s["block"] == RR.BLOCK_HELD]
    assert [s["heading"] for s in spans] == ["treatment", "risk_assessment"] and spans[0]["end"] <= spans[1]["start"]
    held = [b for b in RR.render(i, step7)["required"]["part_a"] if b["block"] == RR.BLOCK_HELD]
    assert [(b["lines"][0], b["start"]) for b in held] == [("TREATMENT:", spans[0]["start"]), ("RISK ASSESSMENT:", spans[1]["start"])]


def test_codex_two_pointers_swapped_in_the_document_close_the_render_whatever_order_they_are_reported_in(monkeypatch):
    """Codex re-check 3 on PR #24, P3. CLASS: the self-check held the ORDER OF THE REPORT to the
    derived order, and not the order the pointers stand in. Simulated: 8a prints the two pairs the
    other way round and reports each at its true place, listed in the derived order. Every line at
    every reported place is the block's, and the render used to open."""
    i, step7 = _two_pointers_in_part_a()
    clinical, spans = AS.clinical_with_spans(i)
    lines = clinical["part_a"].split("\n")
    first, second = [s for s in spans["part_a"] if s["block"] == RR.BLOCK_HELD]
    (a0, a1), (b0, b1) = (first["start"], first["end"]), (second["start"], second["end"])
    assert a1 - a0 == b1 - b0 == 2 and a1 <= b0
    swapped = lines[:a0] + lines[b0:b1] + lines[a1:b0] + lines[a0:a1] + lines[b1:]
    assert swapped[b0:b1] == lines[a0:a1] and swapped[a0:a1] == lines[b0:b1] and sorted(swapped) == sorted(lines)
    true_places = [dict(s, start=b0, end=b1) if s is first else dict(s, start=a0, end=a1) if s is second else s
                   for s in spans["part_a"]]
    by_place = sorted(true_places, key=lambda s: s["start"])
    for name, report in (("listed_in_the_derived_order", true_places), ("listed_in_the_documents_order", by_place)):
        monkeypatch.setattr(AS, "clinical_with_spans",
                            lambda inp, report=report: (dict(clinical, part_a="\n".join(swapped)), dict(spans, part_a=report)))
        assert code(RR.render, i, step7) == "block_not_found", name


def _printed_pointers(i):
    """The headings under which the REAL 8a printed the pointer, per document."""
    clinical = AS.assemble_clinical(i)
    labels = {AS.label(h): h for h in RR.A_HEADINGS + RR.B_HEADINGS}
    out = {}
    for doc in ("part_a", "part_b"):
        lines = clinical[doc].split("\n")
        out[doc] = [labels[lines[k - 1]] for k, line in enumerate(lines) if line == AS.HELD_BACK_LINE]
    return out


def _held_check(part, heading, check="section_held_back"):
    return {"check": check, "part": part, "heading": heading}


def _without(comp, *part_headings):
    comp["sections"] = [s for s in comp["sections"] if (s["part"], s["heading"]) not in part_headings]


def _composition_shapes():
    """(name, how to change the unheld composition, the pointers expected). The class is every
    pairing of: a check for the heading or none (or a check of another kind), and a section
    under it or none; in A and in B; for a required and for an optional heading."""
    a, b = ("part_a", "treatment"), ("part_b", "gp_actions")

    def check_and_no_section(c):
        _without(c, a, b)
        c["checks"] = [_held_check(*a), _held_check(*b)]

    def check_and_a_section(c):
        c["checks"] = [_held_check(*a), _held_check(*b)]

    def no_check_and_no_section(c):
        _without(c, a, b)

    def another_kind_of_check(c):
        _without(c, a, b)
        c["checks"] = [_held_check(*a, check="section_unverified"), _held_check(*b, check="x")]

    def only_a(c):
        _without(c, a)
        c["checks"] = [_held_check(*a), _held_check(*b)]

    def only_b(c):
        _without(c, b)
        c["checks"] = [_held_check(*a), _held_check(*b)]

    def optional_headings(c):
        c["checks"] = [_held_check("part_a", "risk_assessment"), _held_check("part_b", "pending_results")]

    def two_in_one_document(c):
        _without(c, a, ("part_a", "follow_up"))
        c["checks"] = [_held_check("part_a", "follow_up"), _held_check(*a)]

    def a_check_for_the_other_part(c):
        _without(c, a)
        c["checks"] = [_held_check("part_b", "treatment")]

    return [("nothing_held", lambda c: None, {"part_a": [], "part_b": []}),
            ("check_and_no_section", check_and_no_section, {"part_a": ["treatment"], "part_b": ["gp_actions"]}),
            ("check_and_a_section", check_and_a_section, {"part_a": [], "part_b": []}),
            ("no_check_and_no_section", no_check_and_no_section, {"part_a": [], "part_b": []}),
            ("another_kind_of_check", another_kind_of_check, {"part_a": [], "part_b": []}),
            ("only_a", only_a, {"part_a": ["treatment"], "part_b": []}),
            ("only_b", only_b, {"part_a": [], "part_b": ["gp_actions"]}),
            ("optional_headings", optional_headings, {"part_a": ["risk_assessment"], "part_b": ["pending_results"]}),
            ("two_in_one_document", two_in_one_document, {"part_a": ["treatment", "follow_up"], "part_b": []}),
            ("a_check_for_the_other_part", a_check_for_the_other_part, {"part_a": [], "part_b": []})]


@pytest.mark.parametrize("name", [n for n, _c, _e in _composition_shapes()])
def test_the_derived_pointers_are_the_pointers_the_real_8a_prints_frozen_rule(name):
    """review_render repeats 8a's condition (assemble.build_clinical computes it inline, so it
    cannot be called). This fails when 8a's condition and the copy part: the REAL 8a is run on
    every shape and what it printed is compared with what was derived."""
    change, expected = next((c, e) for n, c, e in _composition_shapes() if n == name)
    i, step7, _ = inputs()
    change(i["composition"])
    assert _printed_pointers(i) == expected                      # what 8a does, written out by hand
    assert RR.held_pointers(i["composition"]) == expected        # ... and what the review derives
    out = RR.render(i, step7)
    for doc in ("part_a", "part_b"):
        assert _held(out["required"][doc]) == [[AS.label(h), AS.HELD_BACK_LINE] for h in expected[doc]]


def test_the_other_ten_blocks_come_from_their_decisions_not_from_a_scan():
    """Each block of `expected` is built from the inputs and then located. With the inputs
    emptied of the decision, the block is not required, whatever the documents print."""
    i, step7, _ = inputs(contradiction=[F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "ramipril 2.5mg OD")],
                         language=True, advice=True, held=True, resus_documented=True)
    names = {doc: [b["block"] for b in RR.render(i, step7)["required"][doc]] for doc in RR.DOCS}
    assert names == {
        "part_a": ["identifiers_line", "language_line", "contradictions", "resuscitation_status", "medications",
                   "safety_net", "held_back"],
        "part_b": ["re_line", "contradictions", "resuscitation_status", "medications", "safety_net", "sign_off",
                   "held_back"],
        "part_c": ["translation_header", "medications", "pinned_line", "safety_net"]}
    assert sorted({b for blocks in names.values() for b in blocks}) == sorted(RR.BLOCK_NAMES)


# --- follow-up 6: the documents show the advice the view records ----------------------------------
# CLASS: a view whose `advice_text` is not the advice its documents show. Members: PART A's block
# (and PART B's, the same lines) and PART C's section; the draft's own advice (5b's quotes, each
# printed as `- "quote" [lines]` in A and B) and advice the clinician typed (printed as typed);
# some advice and none (the pinned line alone, exactly when there is none).

PIN, LABEL = SN.ADULT_LINE, SN.AB_PINNED_LABEL
QUOTE = "return to A&E if breathing gets worse"


def _rendered(ab_body, c_body):
    """The part of a render the check reads: each document's safety-net block, as located."""
    ab = {"block": RR.BLOCK_SAFETY_NET, "lines": ["SAFETY NET:"] + ab_body}
    c = {"block": RR.BLOCK_SAFETY_NET, "lines": ["Advice and getting help"] + c_body}
    return {"required": {"part_a": [ab], "part_b": [dict(ab)], "part_c": [c]}}


AB_TAIL, C_TAIL = ["", LABEL, PIN], ["", PIN]
SHOWN = {     # name: (A and B's block, C's section, advice_text, edited, do they show it)
    "draft_no_advice": ([PIN], [PIN], "", False, True),
    "draft_one_quote": ([f'- "{QUOTE}" [L007]'] + AB_TAIL, [QUOTE] + C_TAIL, QUOTE, False, True),
    "draft_a_span_of_lines": ([f'- "{QUOTE}" [L007–L009]'] + AB_TAIL, [QUOTE] + C_TAIL, QUOTE, False, True),
    "draft_two_quotes": (['- "rest" [L007]', '- "drink" [L008]'] + AB_TAIL, ["rest", "drink"] + C_TAIL,
                         "rest\ndrink", False, True),
    "draft_quote_with_quote_marks": (['- "say "worse" [x]" [L007]'] + AB_TAIL, ['say "worse" [x]'] + C_TAIL,
                                     'say "worse" [x]', False, True),
    "draft_advice_recorded_block_pinned_only": ([PIN], [PIN], QUOTE, False, False),
    "draft_advice_recorded_a_pinned_only": ([PIN], [QUOTE] + C_TAIL, QUOTE, False, False),
    "draft_advice_recorded_c_pinned_only": ([f'- "{QUOTE}" [L007]'] + AB_TAIL, [PIN], QUOTE, False, False),
    "draft_none_recorded_a_shows_a_quote": ([f'- "{QUOTE}" [L007]'] + AB_TAIL, [PIN], "", False, False),
    "draft_none_recorded_c_shows_advice": ([PIN], [QUOTE] + C_TAIL, "", False, False),
    "draft_another_quote_in_a": (['- "double the dose" [L007]'] + AB_TAIL, [QUOTE] + C_TAIL, QUOTE, False, False),
    "draft_another_line_in_c": ([f'- "{QUOTE}" [L007]'] + AB_TAIL, ["double the dose"] + C_TAIL, QUOTE, False, False),
    "draft_a_medicine_line_in_a": (["- Zyxoprine 10mg ON — CONTINUED"] + AB_TAIL, [QUOTE] + C_TAIL, QUOTE, False, False),
    "draft_one_quote_of_two_in_a": (['- "rest" [L007]'] + AB_TAIL, ["rest", "drink"] + C_TAIL, "rest\ndrink", False, False),
    "draft_one_line_of_two_in_c": (['- "rest" [L007]', '- "drink" [L008]'] + AB_TAIL, ["rest"] + C_TAIL,
                                   "rest\ndrink", False, False),
    "draft_the_quotes_in_another_order": (['- "drink" [L008]', '- "rest" [L007]'] + AB_TAIL, ["rest", "drink"] + C_TAIL,
                                          "rest\ndrink", False, False),
    "draft_one_more_line_in_a": ([f'- "{QUOTE}" [L007]', '- "and more" [L008]'] + AB_TAIL, [QUOTE] + C_TAIL,
                                 QUOTE, False, False),
    "draft_no_citation": ([f'- "{QUOTE}"'] + AB_TAIL, [QUOTE] + C_TAIL, QUOTE, False, False),
    "draft_printed_bare_in_a": ([QUOTE] + AB_TAIL, [QUOTE] + C_TAIL, QUOTE, False, False),
    "draft_no_label_in_a": ([f'- "{QUOTE}" [L007]', "", PIN], [QUOTE] + C_TAIL, QUOTE, False, False),
    "draft_no_pinned_line_in_c": ([f'- "{QUOTE}" [L007]'] + AB_TAIL, [QUOTE], QUOTE, False, False),
    "draft_no_blank_before_the_pinned_line": ([f'- "{QUOTE}" [L007]', LABEL, PIN], [QUOTE] + C_TAIL, QUOTE, False, False),
    "edited_one_line": (["Rest at home."] + AB_TAIL, ["Rest at home."] + C_TAIL, "Rest at home.", True, True),
    "edited_with_a_blank_line": (["Rest.", "", "Drink."] + AB_TAIL, ["Rest.", "", "Drink."] + C_TAIL,
                                 "Rest.\n\nDrink.", True, True),
    "edited_to_nothing": ([PIN], [PIN], "", True, True),
    "edited_holding_the_label_and_the_pinned_line": (["Rest.", "", LABEL, PIN, "More."] + AB_TAIL,
                                                     ["Rest.", "", LABEL, PIN, "More."] + C_TAIL,
                                                     f"Rest.\n\n{LABEL}\n{PIN}\nMore.", True, True),
    "edited_text_that_looks_cited": (['- "rest" (L007)'] + AB_TAIL, ['- "rest" (L007)'] + C_TAIL, '- "rest" (L007)', True, True),
    "edited_but_a_shows_other_text": (["Something else."] + AB_TAIL, ["Rest at home."] + C_TAIL, "Rest at home.", True, False),
    "edited_but_c_shows_other_text": (["Rest at home."] + AB_TAIL, ["Something else."] + C_TAIL, "Rest at home.", True, False),
    "edited_but_printed_as_a_citation": (['- "Rest at home." [L007]'] + AB_TAIL, ["Rest at home."] + C_TAIL,
                                         "Rest at home.", True, False),
    "edited_to_nothing_but_a_shows_advice": (["Rest at home."] + AB_TAIL, [PIN], "", True, False),
    "edited_to_nothing_but_c_shows_advice": ([PIN], ["Rest at home."] + C_TAIL, "", True, False),
    "edited_but_pinned_only": ([PIN], [PIN], "Rest at home.", True, False),
    "edited_a_line_missing": (["Rest."] + AB_TAIL, ["Rest.", "Drink."] + C_TAIL, "Rest.\nDrink.", True, False),
}


@pytest.mark.parametrize("name", sorted(SHOWN))
def test_the_documents_show_the_advice_the_view_records_or_they_do_not(name):
    ab, c, advice_text, edited, shown = SHOWN[name]
    assert RR.advice_shown(_rendered(ab, c), PIN, advice_text, edited=edited) is shown


@pytest.mark.parametrize("name", ["draft_one_quote", "edited_one_line"])
@pytest.mark.parametrize("doc", RR.DOCS)
def test_each_document_is_checked_by_itself_part_b_too_though_its_block_is_part_as_lines(name, doc):
    """One document alone shows something else, or has no block to read: not shown. In a
    real render PART B's block is located from PART A's lines; it is held to the rule anyway."""
    ab, c, advice_text, edited, _ = SHOWN[name]
    assert RR.advice_shown(_rendered(ab, c), PIN, advice_text, edited=edited) is True
    rendered = _rendered(ab, c)
    rendered["required"][doc][0]["lines"] = [rendered["required"][doc][0]["lines"][0], PIN]
    assert RR.advice_shown(rendered, PIN, advice_text, edited=edited) is False
    rendered = _rendered(ab, c)
    rendered["required"][doc] = []                              # no block to read is not "shown"
    assert RR.advice_shown(rendered, PIN, advice_text, edited=edited) is False
    rendered = _rendered(ab, c)
    rendered["required"][doc].append(dict(rendered["required"][doc][0]))      # nor are two
    assert RR.advice_shown(rendered, PIN, advice_text, edited=edited) is False


@pytest.mark.parametrize("kw", [{}, {"advice": True}, {"advice": True, "held": True, "language": True}])
@pytest.mark.parametrize("edit", [None, "", "Rest at home.", "Rest.\n\nDrink fluids.\nCall the ward if worse.",
                                  f"Rest.\n\n{LABEL}\n{PIN}\nMore.", f"Rest.\n\n{PIN}\nMore."])
def test_every_real_render_shows_its_advice_the_draft_and_an_edit(kw, edit):
    i, step7, _ = inputs(**kw)
    draft = i["safety_net"]
    i["safety_net"] = RR.safety_net_for_render(draft, edit)
    out = RR.render(i, step7)
    advice_text = edit if edit is not None else RR.generated_advice(draft)
    assert RR.advice_shown(out, draft["pinned_line"], advice_text, edited=edit is not None) is True
    a, b = (next(x["lines"] for x in out["required"][d] if x["block"] == RR.BLOCK_SAFETY_NET) for d in ("part_a", "part_b"))
    assert a == b                                               # B's block is A's lines
    # ... and the same render does NOT show another advice, or the other route's dress.
    assert RR.advice_shown(out, draft["pinned_line"], advice_text + "\nand more", edited=edit is not None) is False
    if advice_text:
        assert RR.advice_shown(out, draft["pinned_line"], "", edited=edit is not None) is False
        assert RR.advice_shown(out, draft["pinned_line"], advice_text, edited=edit is None) is False


# --- follow-up 7: a string UTF-8 cannot encode ---------------------------------------------------

@pytest.mark.parametrize("text,ok", [("", True), ("plain", True), ("café — \U0001F600", True),
                                     ("\ud800", False), ("\udfff", False), ("\udc00\ud83d", False),
                                     ("5\ud83dmg", False)])
def test_encodable_is_exactly_what_utf_8_can_encode(text, ok):
    assert RR.encodable(text) is ok
    if ok:
        RR.sha256_text(text)
    else:
        with pytest.raises(UnicodeEncodeError):
            RR.sha256_text(text)


# --- follow-up 8: a block a review can change ends where the rendered one ends -------------------
# CLASS (as ruled, 11 Dec 2026): a required block whose content a review can change must end where
# the rendered one ends. That is `medications` and `safety_net`, in A, B and C. "Ends" means the
# same thing at render and in a final text: the next line is empty or spaces only, or the text ends.

@pytest.mark.parametrize("line,blank", [("", True), (" ", True), ("    ", True), ("x", False), (" x ", False),
                                        ("\t", False), ("-", False)])
def test_blank_is_empty_or_spaces_only(line, blank):
    assert RR.blank(line) is blank


BOX = ["MEDICATIONS:", "- Amoxicillin 500mg TDS — NEW"]


@pytest.mark.parametrize("name,doc,ends,found", [
    ("then_an_empty_line", ["x"] + BOX + ["", "ALLERGIES:"], True, True),
    ("then_spaces_only", ["x"] + BOX + ["   ", "ALLERGIES:"], True, True),
    ("then_the_end_of_the_text", ["x"] + BOX, True, True),
    ("then_the_final_newline", ["x"] + BOX + [""], True, True),
    ("then_another_medicine", ["x"] + BOX + ["- Zyxoprine 10mg ON — CONTINUED", ""], True, False),
    ("then_a_heading", ["x"] + BOX + ["ALLERGIES:"], True, False),
    ("then_a_tab", ["x"] + BOX + ["\t"], True, False),
    ("a_stale_box_above_a_good_one", BOX + ["- Zyxoprine 10mg ON — CONTINUED", ""] + BOX + [""], True, True),
    ("not_there", ["x", "MEDICATIONS:", ""], True, False),
    ("a_fixed_block_then_text", ["x"] + BOX + ["- Zyxoprine 10mg ON — CONTINUED", ""], False, True),
])
def test_a_block_that_must_end_is_found_only_where_it_ends(name, doc, ends, found):
    assert bool(RR.occurrences(doc, BOX, ends=ends)) is found


def test_only_the_two_blocks_a_review_can_change_must_end_and_each_does_in_every_render():
    for kw in ({}, {"status": "none_required"}, {"advice": True, "held": True, "language": True,
                                                 "resus_documented": True}):
        i, step7, _ = inputs(**kw)
        out = RR.render(i, step7)
        for doc in RR.DOCS:
            body = (out["c_body"] if doc == "part_c" else out[doc]).split("\n")
            for b in out["required"][doc]:
                assert b["ends"] is (b["block"] in (RR.BLOCK_MEDS, RR.BLOCK_SAFETY_NET)), (doc, b["block"])
                assert b["start"] in RR.occurrences(body, b["lines"], ends=b["ends"])


def _confirmed_inputs(**kw):
    """Inputs whose every 5a entry the clinician confirmed: PART C then carries no bracketed
    note, so a PART C final text is judged on its blocks alone."""
    i, step7, outcome = inputs(**kw)
    stored = outcome.stored["units"]["reconciliation"]
    content = RR.generated_5a(stored)
    for e in content["entries"]:
        if e["marks"]:
            e.update(marks=[], clinician="confirmed")
    i["reconciliation"] = RR.recon_for_render(stored, content)
    return i, step7


@pytest.mark.parametrize("heading,token,after", [("medicines", "{{MEDICATIONS}}", "   "),
                                                 ("safety_net", "{{SAFETY_NET}}", "")])
def test_part_cs_spaces_only_line_under_a_box_is_an_end_at_render_and_in_the_final_text(heading, token, after):
    """C's case: step 7's box section is the token and may carry space around it. Under the
    medicines box that leaves a spaces-only line. The advice section is the last thing in
    PART C, where the same spaces are trimmed with the end of the document: the text ends."""
    i, step7 = _confirmed_inputs(advice=True)
    next(s for s in step7["sections"] if s["heading"] == heading)["text"] = token + "\n   "
    out = RR.render(i, step7)
    assert "[" not in out["c_body"]
    block = next(b for b in out["required"]["part_c"]
                 if b["block"] == {"medicines": RR.BLOCK_MEDS, "safety_net": RR.BLOCK_SAFETY_NET}[heading])
    lines, n = out["c_body"].split("\n"), len(block["lines"])
    at = next(k for k in range(len(lines)) if lines[k:k + n] == block["lines"])
    assert lines[at + n] == after and (after == "   " or at + n == len(lines) - 1)
    assert RR.final_document("part_c", out, None) == out["c_body"]
    box = "\n".join(block["lines"])
    kept = out["c_body"].replace("1 week", "7 days")
    assert kept != out["c_body"] and RR.final_document("part_c", out, kept) == kept
    typed_under = out["c_body"].replace(box + "\n" + after, box + "\nAnd double it.\n")
    assert typed_under != out["c_body"] and box + "\nAnd double it." in typed_under
    with pytest.raises(RR.ReviewError) as refused:
        RR.final_document("part_c", out, typed_under)
    # S10 (W10 PR B2): it stands to the letter, and a line is typed straight under it
    at = out["required"]["part_c"].index(block)
    assert (refused.value.code, refused.value.detail) == (
        "required_block_missing", {"block": block["block"], "at": at, "reason": "no_blank_line_after"})


@pytest.mark.parametrize("heading,token", [("medicines", "{{MEDICATIONS}}"), ("safety_net", "{{SAFETY_NET}}")])
def test_a_box_that_the_render_does_not_end_closes_the_render(heading, token):
    """Fail closed: code should have rendered a blank line (or nothing) under the box."""
    i, step7, _ = inputs()
    next(s for s in step7["sections"] if s["heading"] == heading)["text"] = token + "\nA line step 7 may not write."
    assert code(RR.render, i, step7) == "block_not_found"


# --- follow-up 2 again: the names review_render needs from the pipeline, held here ----------------

def test_the_heading_order_the_pointers_are_derived_in_is_8as():
    from pipeline.compose import PART_HEADINGS
    assert RR.A_HEADINGS == PART_HEADINGS["part_a"] and RR.B_HEADINGS == PART_HEADINGS["part_b"]
    assert PART_HEADINGS["part_b"][0] == "opening"         # 8a renders B's opening first, then the rest in order


# =================================================================================================
# Codex round 1 on PR #24 (at 0030ba7), 11 Dec 2026; ADR-013, "After Codex round 1 on PR #24"
# =================================================================================================

# --- P1 2 and P1 3: where a required block stands ---------------------------------------------------
# CLASS: a required block found inside another required block, or found where it does not qualify.
# After re-check 2 nothing is searched for at render (the layout reports each block's place), and
# `occurrences` only LISTS where a block's lines stand in a final text: to the letter, and for a
# block that must end, followed by a blank line or the end of the text.

H, P = "GP ACTIONS:", "the pointer line."
OCCURRENCES = {    # name: (text, block, must it end, every start expected)
    "to_the_letter_only": (["x", "  " + H + " ", " " + P, H, P], [H, P], False, [3]),
    "space_at_the_end_of_a_line_is_not_the_block": (["x", H + " ", P, H, P + " "], [H, P], False, []),
    "every_place_is_listed_in_order": ([H, P, "y", H, P, H, P], [H, P], False, [0, 3, 5]),
    "places_that_overlap_are_both_listed": (["a", "a", "a"], ["a", "a"], False, [0, 1]),
    "the_first_does_not_end_the_second_does": ([H, P, "more", H, P, "", "t"], [H, P], True, [3]),
    "ends_at_the_end_of_the_text": ([H, P, "more", H, P], [H, P], True, [3]),
    "ends_on_a_spaces_only_line": ([H, P, "more", H, P, "   ", "t"], [H, P], True, [3]),
    "a_tab_is_not_a_blank_line": ([H, P, "\t", "t"], [H, P], True, []),
    "none_ends": ([H, P, "more", H, P, "t"], [H, P], True, []),
    "without_the_end_rule_both_are_listed": ([H, P, "more", H, P, "t"], [H, P], False, [0, 3]),
    "not_there": (["x", H, "y", P], [H, P], False, []),
    "a_block_longer_than_the_text": ([H], [H, P], False, []),
    "an_empty_text": ([], [H], True, []),
    "a_block_with_a_blank_line_in_it": (["S:", "s", "", "pin", ""], ["S:", "s", "", "pin"], True, [0]),
}


@pytest.mark.parametrize("name", sorted(OCCURRENCES))
def test_occurrences_lists_every_place_a_blocks_lines_stand_to_the_letter_and_chooses_none(name):
    text, block, ends, starts = OCCURRENCES[name]
    assert RR.occurrences(text, block, ends=ends) == starts


def test_the_pointer_pair_is_held_to_the_letter_as_8a_prints_it(monkeypatch):
    """The other blocks are checked ignoring space at the line ends; the pair is not. A pair 8a
    reports and prints indented is not the pair (simulated: 8a does not print one). And an
    indented pair that stands in the text unreported, before the real one, is not a block at
    all: the real pair is the block, where 8a reports it."""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections

    def with_an_indented_pair(p, headings, comp, held_headings, fill, spans, before):
        extra = ["  TREATMENT:", "  " + AS.HELD_BACK_LINE, ""] if p == "part_a" and "presenting_complaint" in headings else []
        return extra + real(p, headings, comp, held_headings, fill, spans, before + extra)
    monkeypatch.setattr(AS, "_render_sections", with_an_indented_pair)
    out = RR.render(i, step7)
    assert _held(out["required"]["part_a"]) == [["TREATMENT:", AS.HELD_BACK_LINE]]
    pair = next(b for b in out["required"]["part_a"] if b["block"] == RR.BLOCK_HELD)
    assert out["part_a"].split("\n")[pair["start"] - 1] != "  TREATMENT:" and out["part_a"].count(AS.HELD_BACK_LINE) == 2

    def indents_the_real_pair(p, headings, comp, held_headings, fill, spans, before):
        out = real(p, headings, comp, held_headings, fill, spans, before)
        return ["  " + line if p == "part_a" and line in ("TREATMENT:", AS.HELD_BACK_LINE) else line for line in out]
    monkeypatch.setattr(AS, "_render_sections", indents_the_real_pair)
    assert code(RR.render, i, step7) == "block_not_found"


def _blocks(*named):
    """Required blocks as `render` gives them, in the RENDERED order (`start`: the order listed).
    PART C's pinned line is listed before its advice section, as the view lists it; it has no
    place of its own in a final text (it is the section's last line)."""
    return [{"block": n, "lines": lines, "ends": n in RR.ENDING_BLOCKS, "start": k} for k, (n, lines) in enumerate(named)]


BOX_WITH_A_COPY = ["MEDICATIONS:", "- Amoxicillin 500mg TDS", H, P, "daily — NEW"]
ADVICE_C, PINNED_C = ["Advice and getting help", "Rest.", "", PIN], [PIN]
MISSING = {   # name: (the required blocks in the view's order, the final text's lines, the block reported missing)
    "all_there": (_blocks(("medications", BOX_WITH_A_COPY), ("held_back", [H, P])),
                  ["t"] + BOX_WITH_A_COPY + ["", H, P, "", "end"], None),
    "the_real_pair_gone_the_copy_in_the_box_does_not_count": (
        _blocks(("medications", BOX_WITH_A_COPY), ("held_back", [H, P])), ["t"] + BOX_WITH_A_COPY + ["", "end"], "held_back"),
    # NOT caught, and recorded: the copy inside a SECOND box the clinician pasted. Each block is
    # given its first place, as at render; the second box is free text (the 4 Dec residual).
    "the_copy_in_a_second_pasted_box_is_the_recorded_residual": (
        _blocks(("medications", BOX_WITH_A_COPY), ("held_back", [H, P])),
        ["t"] + BOX_WITH_A_COPY + ["", "x"] + BOX_WITH_A_COPY + ["", "end"], None),
    "the_rendered_text_passes_when_typed_advice_copies_the_box": (
        _blocks(("medications", ["Your medicines", "- A"]), ("pinned_line", PINNED_C),
                ("safety_net", ["Advice and getting help", "Your medicines", "- A", "", PIN])),
        ["t", "Your medicines", "- A", "", "Advice and getting help", "Your medicines", "- A", "", PIN, ""], None),
    "the_box_gone_the_real_pair_kept": (
        _blocks(("medications", BOX_WITH_A_COPY), ("held_back", [H, P])), ["t", H, P, "", "end"], "medications"),
    "the_first_in_the_rendered_order_is_the_one_named": (
        _blocks(("re_line", ["Re: x"]), ("held_back", [H, P]), ("medications", BOX_WITH_A_COPY)), ["t"], "re_line"),
    "the_pinned_line_counts_as_the_last_line_of_the_advice_section": (
        _blocks(("medications", ["Your medicines", "- A"]), ("pinned_line", PINNED_C), ("safety_net", ADVICE_C)),
        ["Your medicines", "- A", ""] + ADVICE_C + [""], None),
    # Re-check 2 changed the block NAMED here, not the refusal. The pinned line is no longer a
    # block placed by itself: it is the section's last line. With the whole section gone, the
    # section is what is missing (`pinned_line` is named only when the section's other lines stand).
    "the_pinned_line_inside_the_medicines_box_does_not_count_and_the_section_is_gone": (
        _blocks(("medications", ["Your medicines", "- A", PIN, "daily"]), ("pinned_line", PINNED_C), ("safety_net", ADVICE_C)),
        ["Your medicines", "- A", PIN, "daily", "", "Ask the ward.", ""], "safety_net"),
    "the_pinned_line_inside_the_medicines_box_does_not_count_for_the_one_typed_over": (
        _blocks(("medications", ["Your medicines", "- A", PIN, "daily"]), ("pinned_line", PINNED_C), ("safety_net", ADVICE_C)),
        ["Your medicines", "- A", PIN, "daily", ""] + ADVICE_C[:3] + ["Ask the ward.", ""], "pinned_line"),
    "the_advice_section_inside_the_medicines_box_does_not_count": (
        _blocks(("medications", ["Your medicines", "- A"] + ADVICE_C + ["", "daily"]), ("pinned_line", PINNED_C),
                ("safety_net", ADVICE_C)),
        ["Your medicines", "- A"] + ADVICE_C + ["", "daily", "", "end", PIN, ""], "safety_net"),
    # Re-check 1 changed the block NAMED here, not the refusal: the lines inside the advice are
    # advice, so the block with no place of its own is the box (it was reported as the section).
    "the_box_copied_inside_typed_advice_is_advice_and_the_box_is_missing": (
        _blocks(("medications", ["Your medicines", "- A"]), ("pinned_line", PINNED_C),
                ("safety_net", ["Advice and getting help", "Your medicines", "- A", "", PIN])),
        ["t", "Advice and getting help", "Your medicines", "- A", "", PIN, ""], "medications"),
    "a_fixed_line_typed_as_advice_does_not_count": (
        _blocks(("re_line", ["Re: x"]), ("safety_net", ["SAFETY NET:", "Re: x", "", LABEL, PIN])),
        ["Re: Zyxa Quvalim", "SAFETY NET:", "Re: x", "", LABEL, PIN, ""], "re_line"),
    "a_block_that_must_end_and_does_not": (
        _blocks(("medications", ["MEDICATIONS:", "- A"])), ["MEDICATIONS:", "- A", "- B", ""], "medications"),
    # The pinned line on the last line of the advice section IS a place of its own (the one
    # exemption), so the block named here is the pointer, further down the view's order.
    "the_pinned_line_is_not_named_for_standing_in_its_section": (
        _blocks(("medications", BOX_WITH_A_COPY), ("pinned_line", PINNED_C), ("safety_net", ADVICE_C), ("held_back", [H, P])),
        BOX_WITH_A_COPY + [""] + ADVICE_C + [""], "held_back"),
    "two_pointers_each_its_own_pair": (
        _blocks(("held_back", ["TREATMENT:", P]), ("held_back", ["FOLLOW UP:", P])),
        ["TREATMENT:", P, "", "FOLLOW UP:", "text", ""], "held_back"),
}


def _named(lines, required):
    """(The block a refusal names, the reason it gives), or (None, None). Since W10 PR B2 `missing_block`
    gives the refusal's whole detail; its places and its neighbours are in tests/test_review_blocks.py."""
    said = RR.missing_block(lines, required)
    if said is None:
        return None, None
    assert required[said["at"]]["block"] == said["block"]
    return said["block"], said.get("reason")


@pytest.mark.parametrize("name", sorted(MISSING))
def test_a_required_block_counts_in_a_final_text_only_outside_the_other_required_blocks_and_in_order(name):
    required, lines, missing = MISSING[name]
    assert _named(lines, required) == (missing, None)          # every row keeps the sentence of 8730776 (W10 PR B2)


def test_in_every_real_render_the_blocks_are_located_apart_except_part_cs_pinned_line():
    for kw in ({}, {"advice": True, "held": True, "language": True, "resus_documented": True,
                    "contradiction": [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "ramipril 2.5mg OD")]}):
        i, step7, _ = inputs(**kw)
        out = RR.render(i, step7)
        for doc in RR.DOCS:
            body = (out["c_body"] if doc == "part_c" else out[doc]).split("\n")
            assert RR.missing_block(body, out["required"][doc]) is None
            spans = [(b["block"], b["start"], b["start"] + len(b["lines"])) for b in out["required"][doc]]
            for b in out["required"][doc]:
                assert body[b["start"]:b["start"] + len(b["lines"])] == b["lines"]
            for x in spans:
                for y in spans:
                    if x is not y and x[1] < y[2] and y[1] < x[2]:
                        assert {x[0], y[0]} == {"pinned_line", "safety_net"} and doc == "part_c", (doc, x, y)


# --- P2 4: the citation after a draft's quote is 5b's own ------------------------------------------

CITED_ROWS = {   # the suffix printed after the quote in A and B -> does the block show the advice
    "[L007]": True, "[L007–L009]": True, "[L007 and double the dose]": False, "[double the dose]": False,
    "[L7]": False, "[L0071]": False, "[L007-L009]": False, "[L007–L009–L011]": False, "[]": False,
    "[L007, L009]": False, "[l007]": False, "[L007] [L008]": False,
}


@pytest.mark.parametrize("suffix", sorted(CITED_ROWS))
def test_a_drafts_quote_must_be_followed_by_5bs_own_citation_and_nothing_else(suffix):
    ab = [f'- "{QUOTE}" {suffix}'] + AB_TAIL
    assert RR.advice_shown(_rendered(ab, [QUOTE] + C_TAIL), PIN, QUOTE, edited=False) is CITED_ROWS[suffix]


def test_the_citation_pattern_is_the_pipelines_line_id_and_what_5b_prints():
    from pipeline import validate as VL
    assert VL._LINE_ID.pattern == r"^L\d{3}$"                    # the id step 3 verifies a citation against
    assert RR._CITED.pattern == r'- "(.*)" \[L\d{3}(?:–L\d{3})?\]'
    for lines in (["L007"], ["L007", "L008"], ["L007", "L008", "L009"]):
        facts = F.facts(advice=True)
        facts["documented_advice"][0]["cites"][0]["lines"] = lines
        sn = SN.select_safety_net({"facts": facts, "flags": []})
        printed = sn["part_ab"].split("\n")[0]
        assert RR._CITED.fullmatch(printed) and RR._CITED.fullmatch(printed).group(1) == sn["advice"][0]["quote"], printed


# --- P1 1: what the function stores, it accepts back -----------------------------------------------
# Holding a stored edit to the rules must never close an honest review: whatever apply_5a_edit and
# clean_advice produce, stored_5a and stored_advice return unchanged, after the JSON round trip
# the review state takes.

def _edit_shapes(generated):
    rows = [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], confirmed=True) for e in generated["entries"]]
    added = {"entry_id": None, "drug": "zyxoprine", "tag": "new", "dose": "5mg", "route": None, "frequency": "OD",
             "previous_dose": None, "previous_frequency": None}
    return {
        "every_mark_confirmed": {"discharge_status": "listed", "entries": rows},
        "a_dose_changed": {"discharge_status": "listed", "entries": [dict(rows[0], dose="250mg")] + rows[1:]},
        "a_marked_entry_changed_not_confirmed": {"discharge_status": "listed",
                                                 "entries": [rows[0], dict(rows[1], dose="5mg", confirmed=False)] + rows[2:]},
        "one_added": {"discharge_status": "listed", "entries": rows + [added]},
        "all_but_one_removed": {"discharge_status": "listed", "entries": rows[:1]},
        "reordered": {"discharge_status": "listed", "entries": rows[::-1]},
        "none_and_none_required": {"discharge_status": "none_required", "entries": []},
        "referred_to_a_separate_list": {"discharge_status": "referenced_not_listed", "entries": rows},
        "only_added_entries": {"discharge_status": "listed", "entries": [added, dict(added, drug="quvalimab", tag="stopped")]},
        "values_with_outer_space": {"discharge_status": "listed", "entries": [dict(rows[0], dose="  250mg  ")] + rows[1:]},
    }


@pytest.mark.parametrize("name", sorted(_edit_shapes(RR.generated_5a(F.reconciliation()))))
def test_every_5a_edit_the_function_stores_is_accepted_back_unchanged(name):
    generated = RR.generated_5a(F.reconciliation())
    content = RR.apply_5a_edit(generated, _edit_shapes(generated)[name])
    stored = json.loads(json.dumps(content, ensure_ascii=False))
    assert RR.stored_5a(generated, stored) == content == stored


@pytest.mark.parametrize("typed", ["Rest at home.", "Rest.\n\nDrink fluids.  \n  Call the ward if worse.", "   ", "",
                                   "Rest \U0001F600", "x" * RR.MAX_ADVICE_CHARS])
def test_every_advice_the_function_stores_is_accepted_back_unchanged(typed):
    stored = json.loads(json.dumps(RR.clean_advice(typed), ensure_ascii=False))
    assert RR.stored_advice(stored) == stored
    assert RR.stored_advice(None) is None


@pytest.mark.parametrize("stored", [False, True, 0, 7, [], ["Rest."], {}, {"advice": "Rest."}])
def test_stored_advice_that_is_not_a_string_or_null_is_refused(stored):
    assert code(RR.stored_advice, stored) == "edit_invalid"


NEEDED_KEYS = RR.VALUE_FIELDS + ("entry_id", "clinician")


@pytest.mark.parametrize("key", NEEDED_KEYS)
def test_a_stored_entry_without_a_key_the_edit_is_rebuilt_from_is_a_refusal_not_a_key_error(key):
    """The keys stored_5a needs to turn stored content back into an edit. Without one it
    refuses with its own error; it does not fall over on the lookup."""
    generated = RR.generated_5a(F.reconciliation())
    stored = json.loads(json.dumps(RR.apply_5a_edit(generated, _edit_shapes(generated)["every_mark_confirmed"])))
    del stored["entries"][1][key]
    with pytest.raises(RR.ReviewError) as refused:
        RR.stored_5a(generated, stored)
    assert (refused.value.code, refused.value.detail) == ("edit_invalid", {"entry": 1, "field": "entry"})


@pytest.mark.parametrize("change", [lambda e: e.update(note="x"), lambda e: e.pop("marks"),
                                    lambda e: e.update(marks=["inferred"]), lambda e: e.update(checks=[])],
                         ids=["an_extra_key", "no_marks", "a_mark_put_back", "another_extra_key"])
def test_a_stored_entry_with_any_other_difference_is_refused_by_the_comparison(change):
    """An extra key, or the marks missing or changed: the edit can still be rebuilt, and what
    apply_5a_edit gives back is not the stored content to the letter. That comparison is what
    refuses these; no separate check of the key set does."""
    generated = RR.generated_5a(F.reconciliation())
    stored = json.loads(json.dumps(RR.apply_5a_edit(generated, _edit_shapes(generated)["every_mark_confirmed"])))
    change(stored["entries"][1])
    with pytest.raises(RR.ReviewError) as refused:
        RR.stored_5a(generated, stored)
    assert (refused.value.code, refused.value.detail) == ("edit_invalid", {"field": "edit"})


# =================================================================================================
# Codex re-check 1 on PR #24 (at 81e5c15), 12 Dec 2026; ADR-013, "After Codex re-check 1 on PR #24"
# =================================================================================================

# --- the rule after re-check 2: a final text keeps the blocks in the order they were rendered -------
# THE RULE (the author's ruling of 12 Dec 2026): each required block stands in the final text to the
# letter, ending as it must, at or after the line where the block rendered before it ends. PART C's
# pinned line is the last line of the advice section and is not placed by itself. Re-check 1's rule —
# any arrangement, found by a search — is gone, and its search with it.
#
# WHICH BLOCK A REFUSAL NAMES: (1) the first block, in the rendered order, with no place of its own
# (no place it stands that is not inside a place another required block stands); (2) only if every
# block has one, the first that cannot be placed after the ones before it; and `pinned_line` in place
# of the advice section when the section stands nowhere whole and its other lines do.

import itertools
import random

X, Y, Z = ["X1", "X2"], ["Y1"], ["Z1", "Z2", "Z3"]
MB, SB = ["M:", "- a", "- b"], ["S:", "s1", "", PIN]
FUSED_BOX = ["M:", "- a", "S:", "s1"]                         # its last two lines read as SB's first two
QUOTING = ["S:", "Rest.", " " + PIN, "", PIN]                  # advice that quotes the pinned sentence, indented
XYZ = (("identifiers_line", X), ("re_line", Y), ("sign_off", Z))
C3 = (("medications", MB), ("pinned_line", [PIN]), ("safety_net", SB))
# Codex re-check 3 on PR #24, P1: a medicine that holds the advice section's OTHER lines (every line but
# its last, the pinned line). SB0 is the section with no advice: its heading, then the pinned line.
SB0 = ["S:", PIN]
BOX_S = ["M:", "- a TDS", "S:", "daily"]                      # holds SB0's other line: the heading
BOX_SB = ["M:", "- a TDS", "S:", "s1", "", "daily"]            # holds SB's other lines: the heading, the advice, the blank line
C0_IN_BOX = (("medications", BOX_S), ("pinned_line", [PIN]), ("safety_net", SB0))
C3_IN_BOX = (("medications", BOX_SB), ("pinned_line", [PIN]), ("safety_net", SB))
ORDERED = {   # name: (the required blocks in the rendered order, the final text's lines, the block named or None)
    "in_order_with_free_text_before_between_and_after": (XYZ, ["t"] + X + ["u"] + Y + ["v", ""] + Z + ["w"], None),
    "in_order_and_touching": (XYZ, X + Y + Z, None),
    "an_empty_text": (XYZ, [], "identifiers_line"),
    "the_first_block_gone": (XYZ, Y + Z, "identifiers_line"),
    "the_middle_block_gone": (XYZ, X + Z, "re_line"),
    "the_last_block_gone": (XYZ, X + Y, "sign_off"),
    "two_gone_the_first_in_the_rendered_order_is_named": (XYZ, X, "re_line"),
    "one_line_of_a_block_changed": (XYZ, X + Y + ["Z1", "Z2", "Z3 "], "sign_off"),
    "a_block_moved_above_the_one_rendered_before_it": (XYZ, Y + X + Z, "re_line"),
    "the_last_block_moved_to_the_top": (XYZ, Z + X + Y, "sign_off"),
    "the_first_block_moved_to_the_end": (XYZ, Y + Z + X, "identifiers_line"),      # S9: the block moved, not the one it passed (`re_line`)
    "a_second_copy_pasted_later_is_free_text": (XYZ, X + Y + Z + ["", "pasted:"] + X, None),
    "a_second_copy_pasted_earlier_is_free_text": (XYZ, Y + ["", "pasted above"] + X + Y + Z, None),
    "the_two_sections_a_review_can_change_in_order": (C3, MB + [""] + SB + [""], None),
    "the_two_sections_moved": (C3, SB + [""] + MB + [""], "safety_net"),
    "the_box_does_not_end": (C3, MB + ["- c", ""] + SB + [""], "medications"),
    "text_directly_under_the_pinned_line": (C3, MB + [""] + SB + ["more"], "safety_net"),
    "only_the_pinned_line_changed": (C3, MB + [""] + SB[:3] + ["Come back if worried.", ""], "pinned_line"),
    "the_pinned_line_deleted_at_the_end_of_the_text": (C3, MB + [""] + SB[:3], "pinned_line"),
    "the_pinned_line_indented": (C3, MB + [""] + SB[:3] + [" " + PIN, ""], "pinned_line"),
    "the_sections_heading_changed": (C3, MB + ["", "Advice:"] + SB[1:] + [""], "safety_net"),
    "a_line_of_advice_changed": (C3, MB + ["", "S:", "s2", "", PIN, ""], "safety_net"),
    "the_whole_section_gone": (C3, MB + ["", "Ask the ward.", ""], "safety_net"),
    "the_section_gone_and_the_pinned_sentence_left_alone": (C3, MB + ["", PIN, ""], "safety_net"),
    "the_box_gone_and_the_pinned_line_changed": (C3, SB[:3] + ["x", ""], "medications"),
    # `pinned_line` is named for the advice section only, and only where there is a pinned line.
    "the_boxs_last_line_changed_is_the_box_not_the_pinned_line": (C3, MB[:2] + ["- z", ""] + SB + [""], "medications"),
    "the_last_line_of_a_section_with_no_pinned_line_changed_is_the_section": (
        (("medications", MB), ("safety_net", ["SAFETY NET:", "s1", "Pinned:", PIN])),
        MB + ["", "SAFETY NET:", "s1", "Pinned:", "x", ""], "safety_net"),
    # Codex re-check 2, P1 1: advice that quotes the pinned sentence before the real one.
    "advice_that_quotes_the_pinned_sentence_as_rendered": (
        (("medications", MB), ("pinned_line", [PIN]), ("safety_net", QUOTING)), MB + [""] + QUOTING + [""], None),
    "the_quotation_kept_and_the_real_pinned_line_typed_over": (
        (("medications", MB), ("pinned_line", [PIN]), ("safety_net", QUOTING)), MB + [""] + QUOTING[:4] + ["x", ""], "pinned_line"),
    "the_quotation_deleted_from_the_advice": (
        (("medications", MB), ("pinned_line", [PIN]), ("safety_net", QUOTING)), MB + ["", "S:", "Rest.", "", PIN, ""], "safety_net"),
    # A copy of one block inside another, with the real one gone: step 1 names the one that is gone.
    "a_copy_of_the_earlier_block_inside_the_later_one": (
        (("re_line", Y), ("safety_net", ["S:"] + Y + ["", PIN])), ["Re: typed over", "S:"] + Y + ["", PIN, ""], "re_line"),
    "a_copy_of_the_later_block_inside_the_earlier_one": (
        (("medications", ["M:", "- a"] + SB + ["", "daily"]), ("safety_net", SB)), ["M:", "- a"] + SB + ["", "daily", "", "end"], "safety_net"),
    "the_box_quoted_in_the_advice_and_the_real_box_gone": (
        (("medications", MB), ("safety_net", ["S:"] + MB + ["", PIN])), ["t", "S:"] + MB + ["", PIN, ""], "medications"),
    "the_box_quoted_in_the_advice_as_rendered": (
        (("medications", MB), ("safety_net", ["S:"] + MB + ["", PIN])), MB + ["", "S:"] + MB + ["", PIN, ""], None),
    "the_box_quoted_in_the_advice_and_the_two_sections_moved": (
        (("medications", MB), ("safety_net", ["S:"] + MB + ["", PIN])), ["S:"] + MB + ["", PIN, ""] + MB + [""], "safety_net"),
    # Codex re-check 2, P2 2: the box's last lines read as the section's first lines.
    "a_box_that_ends_as_the_section_begins_apart_and_in_order": (
        (("medications", FUSED_BOX), ("safety_net", SB)), FUSED_BOX + [""] + SB + [""], None),
    "the_same_two_overlapping_one_run_of_lines_for_both": (
        (("medications", FUSED_BOX), ("safety_net", SB)), ["M:", "- a"] + SB + [""], "safety_net"),
    "the_same_two_with_the_section_above_the_box": (
        (("medications", FUSED_BOX), ("safety_net", SB)), SB + [""] + FUSED_BOX + [""], "safety_net"),
    # The earliest place is not a trap: a block placed early never shuts out one after it that an
    # ordered arrangement would allow.
    "the_earlier_blocks_line_is_also_the_later_blocks_first_line": (
        (("re_line", ["a"]), ("sign_off", ["a", "b"])), ["a", "a", "b"], None),
    "and_with_only_one_such_line_there_is_no_arrangement": (
        (("re_line", ["a"]), ("sign_off", ["a", "b"])), ["a", "b", "a"], "sign_off"),
    "a_line_cannot_serve_two_blocks": (
        (("identifiers_line", ["a", "b"]), ("re_line", ["b", "c"]), ("sign_off", ["c", "d"])), ["a", "b", "c", "d"], "re_line"),
    "and_with_each_its_own_lines_they_stand": (
        (("identifiers_line", ["a", "b"]), ("re_line", ["b", "c"]), ("sign_off", ["c", "d"])), ["a", "b", "b", "c", "c", "d"], None),
    "two_pointers_each_its_own_pair": (
        (("held_back", ["TREATMENT:", P]), ("held_back", ["FOLLOW UP:", P])), ["TREATMENT:", P, "", "FOLLOW UP:", "text", ""], "held_back"),
    # Codex re-check 3, P1. THE RULE (the author's rulings of 12 Dec 2026, about 14:55 and about 15:55):
    # `pinned_line` is named only when the advice section is the block to name, stands nowhere whole, and its
    # other lines stand at a place that SHARES NO LINE with any place where another required block stands.
    # Otherwise the section is named. (At 14:55 the test was "not inside"; a place can share lines with a
    # block without being inside it.)
    "codex_only_the_real_heading_deleted_and_a_copy_of_it_inside_the_box": (C0_IN_BOX, BOX_S + ["", PIN, ""], "safety_net"),
    "a_copy_inside_the_box_and_the_real_heading_typed_over": (C0_IN_BOX, BOX_S + ["", "Advice:", PIN, ""], "safety_net"),
    "a_copy_inside_the_box_and_the_whole_section_gone": (C0_IN_BOX, BOX_S + ["", "Ask the ward.", ""], "safety_net"),
    "a_copy_inside_the_box_and_the_heading_and_the_pinned_line_both_changed": (C0_IN_BOX, BOX_S + ["", "Advice:", "x", ""], "safety_net"),
    "with_advice_every_other_line_inside_the_box_and_the_real_heading_deleted": (C3_IN_BOX, BOX_SB + [""] + SB[1:] + [""], "safety_net"),
    "with_advice_every_other_line_inside_the_box_and_the_whole_section_gone": (C3_IN_BOX, BOX_SB + [""], "safety_net"),
    "the_other_lines_only_inside_a_second_copy_of_the_box": (C0_IN_BOX, BOX_S + [""] + BOX_S + ["", PIN, ""], "safety_net"),
    "the_other_lines_only_inside_a_block_rendered_after_the_section": (
        (("pinned_line", [PIN]), ("safety_net", SB0), ("sign_off", ["Z1", "S:", "Z3"])), [PIN, "", "Z1", "S:", "Z3"], "safety_net"),
    "the_other_lines_only_inside_a_block_rendered_before_the_box": (
        (("translation_header", ["T1", "S:", "s1", ""]), ("medications", MB), ("pinned_line", [PIN]), ("safety_net", SB)),
        ["T1", "S:", "s1", "", ""] + MB + ["", "s1", "", PIN, ""], "safety_net"),
    # The copy at the very end of the block that holds it, and at the very start: still inside that block.
    "the_other_lines_are_the_last_line_of_the_box": (
        (("medications", ["M:", "- a TDS", "S:"]), ("pinned_line", [PIN]), ("safety_net", SB0)), ["M:", "- a TDS", "S:", "", PIN, ""], "safety_net"),
    "the_other_lines_are_the_first_line_of_a_block_rendered_after_the_section": (
        (("pinned_line", [PIN]), ("safety_net", SB0), ("sign_off", ["S:", "Z2"])), [PIN, "", "S:", "Z2"], "safety_net"),
    "with_advice_the_other_lines_are_the_last_lines_of_the_box": (
        (("medications", ["M:", "- a TDS"] + SB[:3]), ("pinned_line", [PIN]), ("safety_net", SB)), ["M:", "- a TDS"] + SB[:3] + ["", PIN, ""], "safety_net"),
    # The ruling of about 15:55: a place that only SHARES lines with another block is not the other lines' own.
    # The medicine of re-check 2's P2 2 — its last lines read as the section's first lines — with the real
    # heading deleted: the other lines stand on the box's last two lines and the blank line under it.
    "the_other_lines_share_lines_with_the_end_of_the_box_and_the_real_heading_is_deleted": (
        (("medications", FUSED_BOX), ("pinned_line", [PIN]), ("safety_net", SB)), FUSED_BOX + [""] + SB[1:] + [""], "safety_net"),
    "the_other_lines_share_lines_with_the_end_of_the_box_and_the_whole_section_is_gone": (
        (("medications", FUSED_BOX), ("pinned_line", [PIN]), ("safety_net", SB)), FUSED_BOX + ["", "Ask the ward.", ""], "safety_net"),
    "the_other_lines_begin_on_the_last_line_of_a_block_rendered_before_the_box": (
        (("translation_header", ["T1", "S:"]), ("medications", MB), ("pinned_line", [PIN]), ("safety_net", SB)),
        ["T1", "S:", "s1", "", ""] + MB + ["", PIN, ""], "safety_net"),
    # ... and touching is not sharing: right under a block, or right above one, the other lines are their own.
    "the_other_lines_stand_right_under_another_block_and_share_no_line_with_it": (
        (("translation_header", ["T1"]), ("pinned_line", [PIN]), ("safety_net", SB0)), ["T1", "S:", "x", ""], "pinned_line"),
    "the_other_lines_stand_right_above_another_block_and_share_no_line_with_it": (
        (("pinned_line", [PIN]), ("safety_net", SB0), ("sign_off", ["Z1"])), ["S:", "Z1"], "pinned_line"),
    "with_the_medicine_that_ends_as_the_section_begins_only_the_real_pinned_line_typed_over": (
        (("medications", FUSED_BOX), ("pinned_line", [PIN]), ("safety_net", SB)), FUSED_BOX + [""] + SB[:3] + ["x", ""], "pinned_line"),
    # ... and the controls: with the copy inside the box, a pinned line that really did change is still named.
    "the_real_pinned_line_typed_over_and_a_copy_inside_a_block_rendered_after_the_section": (
        (("pinned_line", [PIN]), ("safety_net", SB0), ("sign_off", ["Z1", "S:", "Z3"])), ["S:", "x", "", "Z1", "S:", "Z3"], "pinned_line"),
    "a_copy_inside_the_box_and_only_the_real_pinned_line_typed_over": (C0_IN_BOX, BOX_S + ["", "S:", "Come back if worried.", ""], "pinned_line"),
    "a_copy_inside_the_box_and_the_pinned_line_deleted": (C0_IN_BOX, BOX_S + ["", "S:", ""], "pinned_line"),
    "a_copy_inside_the_box_and_the_pinned_line_alone_moved_out_of_its_section": (C0_IN_BOX, [PIN, ""] + BOX_S + ["", "S:", ""], "pinned_line"),
    "with_advice_a_copy_inside_the_box_and_only_the_real_pinned_line_typed_over": (C3_IN_BOX, BOX_SB + [""] + SB[:3] + ["x", ""], "pinned_line"),
    "with_advice_a_copy_inside_the_box_and_the_pinned_line_alone_moved_out_of_its_section": (
        C3_IN_BOX, [PIN, ""] + BOX_SB + [""] + SB[:3], "pinned_line"),
    # The edge of the rule: free text is not a place where another required block stands. A heading parted from
    # its pinned line by a typed line reads as the section with its last line changed.
    "a_line_typed_between_the_heading_and_the_pinned_line": (C0_IN_BOX, BOX_S + ["", "S:", "typed", PIN, ""], "pinned_line"),
}


# What a row is told besides "missing or changed" (W10 PR B2; S9 and S10, the author, 13 Dec 2026). The
# block named is the one in the row; every row that is not here keeps the sentence of 8730776.
TOLD = {
    "a_block_moved_above_the_one_rendered_before_it": "out_of_order",
    "the_last_block_moved_to_the_top": "out_of_order",
    "the_first_block_moved_to_the_end": "out_of_order",
    "the_two_sections_moved": "out_of_order",
    "the_box_quoted_in_the_advice_and_the_two_sections_moved": "out_of_order",
    "the_same_two_with_the_section_above_the_box": "out_of_order",
    "and_with_only_one_such_line_there_is_no_arrangement": "out_of_order",
    "text_directly_under_the_pinned_line": "no_blank_line_after",
}


def _ordered(named):
    """Required blocks as `render` gives them: `start` rises in the order listed, and PART C's
    pinned line stands on the last line of its advice section."""
    out, at = [], 0
    for name, lines in named:
        if name != "pinned_line":
            out.append({"block": name, "lines": list(lines), "ends": name in RR.ENDING_BLOCKS, "start": at})
            at += len(lines) + 1
    for name, lines in named:
        if name == "pinned_line":
            section = next(b for b in out if b["block"] == "safety_net")
            k = out.index(section)
            out.insert(k, {"block": name, "lines": list(lines), "ends": False, "start": section["start"] + len(section["lines"]) - 1})
    return out


def _stands(text, block, s, *, end_rule=True):
    n = len(block["lines"])
    return (s + n <= len(text) and text[s:s + n] == block["lines"]
            and (not end_rule or not block["ends"] or s + n == len(text) or text[s + n].strip(" ") == ""))


def _held_by_the_rule_written_out(text, required):
    """THE ORACLE, independent of the code under test: every way of giving EVERY block a start —
    the pinned line too, as a block of its own — is tried, and one is kept when
      (a) each block's lines stand at its start, to the letter, ending as they must;
      (b) the blocks other than the pinned line are in the rendered order, each starting at or
          after the line where the one before it ends;
      (c) the pinned line's place IS the last line of the advice section's place.
    (c) is a condition of its own here; it is not got by deriving the pin from the section."""
    blocks = sorted(required, key=lambda b: b["start"])
    candidates = [[s for s in range(len(text)) if _stands(text, b, s)] for b in blocks]
    for starts in itertools.product(*candidates):
        at = {id(b): s for b, s in zip(blocks, starts)}
        seq = [(at[id(b)], at[id(b)] + len(b["lines"])) for b in blocks if b["block"] != "pinned_line"]
        if any(later[0] < earlier[1] for earlier, later in zip(seq, seq[1:])):
            continue
        pin = next((b for b in blocks if b["block"] == "pinned_line"), None)
        if pin is not None:
            section = next(b for b in blocks if b["block"] == "safety_net")
            if at[id(pin)] != at[id(section)] + len(section["lines"]) - 1:
                continue
        return True
    return False


def _a_place_of_its_own(text, required):
    """Does every required block stand somewhere outside every place where another one stands? Where each
    does, a refusal is about their order or a box's blank line (S9 and S10, W10 PR B2), and
    tests/test_review_blocks.py holds it to the ruling by trying everything."""
    order = [b for b in required if b["block"] != "pinned_line"]
    places = [[(s, s + len(b["lines"])) for s in range(len(text)) if _stands(text, b, s)] for b in order]
    return all(any(not any(j != k and t <= s and e <= u for j in range(len(order)) for t, u in places[j]) for s, e in places[k])
               for k in range(len(order)))


def _named_by_the_rule_written_out(text, required):
    """The block a refusal names, said again without the code under test (as at 8730776: since W10 PR B2 a
    text in which every block has a place of its own is named by S9 or S10)."""
    order = sorted((b for b in required if b["block"] != "pinned_line"), key=lambda b: b["start"])
    places = [[(s, s + len(b["lines"])) for s in range(len(text)) if _stands(text, b, s)] for b in order]

    def own(k):
        return any(not any(j != k and t <= s and e <= u for j in range(len(order)) for t, u in places[j]) for s, e in places[k])
    k = next((k for k in range(len(order)) if not own(k)), None)
    if k is None:                           # every block has a place of its own: the first that cannot follow
        k = next(k for k in range(len(order)) if not _held_by_the_rule_written_out(text, order[:k + 1]))
    block = order[k]
    if block["block"] == "safety_net" and any(b["block"] == "pinned_line" for b in required):
        # THE PINNED RULE, from the ruling as written (12 Dec 2026, about 15:55; Codex re-check 3, P1), on the
        # text itself: `pinned_line` is named only when the advice section is the block to name, stands
        # NOWHERE WHOLE, and its other lines stand at a place that SHARES NO LINE with any place where
        # another required block stands. Otherwise the advice section is named.
        section, others = block["lines"], block["lines"][:-1]
        whole = any(text[s:s + len(section)] == section for s in range(len(text)))
        taken = {line for j in range(len(order)) if j != k for t, u in places[j] for line in range(t, u)}   # every line of the OTHER blocks' places
        apart = [s for s in range(len(text)) if text[s:s + len(others)] == others
                 and not taken & set(range(s, s + len(others)))]
        if not whole and apart:
            return "pinned_line"
    return block["block"]


def _others_stand_only_on_another_blocks_lines(text, required):
    """Is this the case of Codex re-check 3, P1: the advice section stands nowhere whole and its other
    lines stand somewhere, but every place they stand shares a line with a place of another required
    block? Returns "inside" when every such place is inside one, "shares" when one only shares lines."""
    order = sorted((b for b in required if b["block"] != "pinned_line"), key=lambda b: b["start"])
    section = next((b for b in order if b["block"] == "safety_net"), None)
    if section is None or not any(b["block"] == "pinned_line" for b in required):
        return False
    lines, others = section["lines"], section["lines"][:-1]
    elsewhere = [(s, s + len(b["lines"])) for b in order if b is not section for s in range(len(text)) if _stands(text, b, s)]
    at = [s for s in range(len(text)) if text[s:s + len(others)] == others]
    if any(text[s:s + len(lines)] == lines for s in range(len(text))) or not at:
        return False
    if not all(any(t < s + len(others) and s < u for t, u in elsewhere) for s in at):
        return False
    return "inside" if all(any(t <= s and s + len(others) <= u for t, u in elsewhere) for s in at) else "shares"


@pytest.mark.parametrize("name", sorted(ORDERED))
def test_a_final_text_holds_its_blocks_to_the_letter_in_the_rendered_order_or_names_one(name):
    named, text, missing = ORDERED[name]
    required = _ordered(named)
    assert _named(text, required) == (missing, TOLD.get(name))
    assert _held_by_the_rule_written_out(text, required) is (missing is None)
    if missing is not None and TOLD.get(name) != "out_of_order":
        assert _named_by_the_rule_written_out(text, required) == missing
    # the answer does not depend on the order the view lists the blocks in
    assert _named(text, required[::-1]) == (missing, TOLD.get(name))


LETTERS = ["a", "b", "c"]
PIN_R = "pin"


def _random_ordered_case(rng):
    """Small blocks over a small alphabet, so that lines read as more than one block, blocks hold
    each other and end as each other begin. The pinned sentence is scattered through the text
    like any other line: indented, repeated, alone. It is never put there BECAUSE it is the
    section's last line."""
    names = [n for n in ("identifiers_line", "medications", "re_line", "safety_net", "sign_off") if rng.random() < 0.6] or ["medications"]
    named = []
    for name in names:
        lines = [rng.choice(LETTERS)] + [rng.choice(LETTERS + [""]) for _ in range(rng.randint(0, 2))]
        if lines[-1] == "":
            lines.append(rng.choice(LETTERS))
        named.append((name, lines))
    pinned = "safety_net" in names and rng.random() < 0.6
    if pinned:
        named = [(n, lines + [PIN_R] if n == "safety_net" else lines) for n, lines in named]
        named.append(("pinned_line", [PIN_R]))
    required = _ordered(named)
    blocks = [b for b in required if b["block"] != "pinned_line"]

    def some_of(block):
        cut = rng.random()
        return block if cut < 0.75 else block[:-1] if cut < 0.88 else block[1:]

    def filler():
        kind = rng.random()
        return [rng.choice([PIN_R, " " + PIN_R, PIN_R + " "])] if kind < 0.25 else [rng.choice(LETTERS + ["", " ", "x"])]
    text = []
    if rng.random() < 0.6:                    # mostly as rendered: in order, with the odd line between
        for b in blocks:
            text += filler() if rng.random() < 0.3 else []
            text += some_of(b["lines"])
            text += [""] if rng.random() < 0.6 else []
        text += filler() if rng.random() < 0.3 else []
    else:                                     # or in any order, with copies and pieces
        for _ in range(rng.randint(0, 5)):
            text += some_of(rng.choice(blocks)["lines"]) if rng.random() < 0.5 else filler()
    return required, text[:12]


def test_the_ordered_rule_agrees_with_the_rule_written_out_on_four_thousand_small_texts():
    rng = random.Random(20261212)
    held = refused = pinned_named = with_pin = inside_only = shares_only = 0
    told = {}
    for _ in range(4000):
        required, text = _random_ordered_case(rng)
        want = _held_by_the_rule_written_out(text, required)
        got, why = _named(text, required)
        assert (got is None) is want, (required, text, got)
        with_pin += any(b["block"] == "pinned_line" for b in required)
        if want:
            held += 1
        else:
            refused += 1
            if not _a_place_of_its_own(text, required):
                assert why in (None, "no_blank_line_after"), (required, text, got, why)
                assert got == _named_by_the_rule_written_out(text, required), (required, text, got)
            told[why] = told.get(why, 0) + 1
            pinned_named += got == "pinned_line"
            how = _others_stand_only_on_another_blocks_lines(text, required)   # Codex re-check 3, P1
            if how:
                assert got != "pinned_line", (required, text)
                inside_only += got == "safety_net" and how == "inside"        # 32 of the 4,000, as generated
                shares_only += got == "safety_net" and how == "shares"        # the ruling of about 15:55
    assert held > 400 and refused > 400 and with_pin > 400 and pinned_named > 20
    assert inside_only > 25 and shares_only > 25, (inside_only, shares_only)      # 32 and 32, as generated
    assert told[None] > 2000 and told["no_blank_line_after"] > 200 and told["out_of_order"] > 10, told


def test_as_rendered_every_document_holds_its_blocks_and_with_two_of_them_swapped_it_does_not():
    """Every real render is a final text as it stands. Swap the lines of any two neighbouring
    required blocks and it is refused: the order is part of the rule."""
    for kw in ({}, EVERY_BLOCK):
        i, step7 = _confirmed_inputs(**kw)
        out = RR.render(i, step7)
        for doc in RR.DOCS:
            lines = (out["c_body"] if doc == "part_c" else out[doc]).split("\n")
            assert RR.missing_block(lines, out["required"][doc]) is None
            order = sorted((b for b in out["required"][doc] if b["block"] != "pinned_line"), key=lambda b: b["start"])
            for first, second in zip(order, order[1:]):
                a0, a1 = first["start"], first["start"] + len(first["lines"])
                b0, b1 = second["start"], second["start"] + len(second["lines"])
                swapped = lines[:a0] + lines[b0:b1] + lines[a1:b0] + lines[a0:a1] + lines[b1:]
                assert sorted(swapped) == sorted(lines)
                assert RR.missing_block(swapped, out["required"][doc]) is not None, (doc, first["block"], second["block"])


def test_a_line_dense_text_at_the_limit_is_checked_in_one_pass_per_block():
    """No search for an arrangement: 30,000 one-character lines, each of which reads as part of
    three of the four required blocks, are judged in well under a second."""
    import time
    required = _ordered((("identifiers_line", ["a"]), ("re_line", ["b"]), ("contradictions", ["a", "b"]), ("sign_off", ["b", "a"])))
    text = ["a", "b"] * 15000
    started = time.perf_counter()
    assert RR.missing_block(text, required) is None                    # held: the earliest places
    gone = required + [{"block": "translation_header", "lines": ["zz"], "ends": False, "start": 99}]
    assert RR.missing_block(text, gone) is not None                    # refused: every place of every block weighed
    assert _named(["a"] * 30000, required) == ("re_line", None)
    assert time.perf_counter() - started < 5


def test_the_render_keeps_the_documents_own_lines_where_step_7_put_space_around_a_box():
    """Step 7's box section is the token and may carry space around it, so the box's first
    line can start with space and its last line end with it. The lines kept for the block
    are the DOCUMENT's lines at its place, not the lines the box was built from: they are
    what a final text must hold to the letter, and what PART C accepted as rendered holds."""
    i, step7 = _confirmed_inputs()
    next(s for s in step7["sections"] if s["heading"] == "medicines")["text"] = "  {{MEDICATIONS}}  "
    out = RR.render(i, step7)
    box = next(b for b in out["required"]["part_c"] if b["block"] == RR.BLOCK_MEDS)
    built = RN_box_lines(i)
    lines = out["c_body"].split("\n")
    assert box["lines"] == lines[box["start"]:box["start"] + len(built)]
    assert box["lines"] != built and [line.strip() for line in box["lines"]] == built
    assert box["lines"][1].startswith("  - ") and box["lines"][-1].endswith("  ")
    assert RR.final_document("part_c", out, None) == out["c_body"]           # accepted as rendered
    assert RR.stored_final("part_c", out, "accepted_unchanged", out["c_body"]) == out["c_body"]
    with pytest.raises(RR.ReviewError) as refused:                           # the built lines are not the document's
        RR.final_document("part_c", out, out["c_body"].replace("\n".join(box["lines"]), "\n".join(built)).replace("1 week", "7 days"))
    assert (refused.value.code, refused.value.detail) == (
        "required_block_missing", {"block": "medications", "at": out["required"]["part_c"].index(box)})


def test_with_the_box_quoted_in_typed_advice_each_block_is_where_code_put_it():
    """A quotation of PART C's medicines box typed as advice. The box and the section are each
    at the place the layout reports, with the lines the document shows there; the quotation is
    inside the section and is the section's text."""
    i, step7 = _confirmed_inputs()
    box = RN_box_lines(i)
    i["safety_net"] = RR.safety_net_for_render(i["safety_net"], "\n".join(box))
    out = RR.render(i, step7)
    lines = out["c_body"].split("\n")
    by_name = {b["block"]: b for b in out["required"]["part_c"]}
    assert by_name["medications"]["lines"] == box and lines[by_name["medications"]["start"]:][:len(box)] == box
    assert by_name["safety_net"]["lines"][1:1 + len(box)] == box
    assert by_name["medications"]["start"] < by_name["safety_net"]["start"]
    assert by_name["pinned_line"]["start"] == by_name["safety_net"]["start"] + len(by_name["safety_net"]["lines"]) - 1
    assert RR.final_document("part_c", out, None) == out["c_body"]


def RN_box_lines(i):
    from pipeline import render as RN
    return ["Your medicines"] + RN.medicines_box(i["reconciliation"]).split("\n")


# --- new P1 1: a stored final text is judged by the path that made it ------------------------------

STORED_FINAL_ROWS = (
    "accepted_the_rendered_text", "accepted_the_rendered_text_with_a_tab", "accepted_part_c_without_its_banner_with_a_tab",
    "accepted_but_part_c_keeps_its_banner", "accepted_part_c_that_holds_a_note_to_the_clinician",
    "accepted_but_a_word_differs", "accepted_but_a_line_is_added", "accepted_but_the_final_newline_is_gone",
    "edited_a_word", "edited_part_c_a_word", "edited_typed_at_the_limit_stored_one_over", "edited_two_over_the_limit",
    "edited_without_the_final_newline", "edited_with_two_final_newlines", "edited_with_space_before_the_final_newline",
    "edited_but_it_is_the_rendered_text", "edited_with_a_tab_from_the_draft", "edited_with_a_placeholder",
    "edited_without_the_medicines_box", "edited_part_c_with_a_square_bracket", "edited_part_c_still_with_its_banner",
    "edited_only_a_newline", "edited_empty", "edited_not_a_string", "edited_a_list",
    "an_action_that_releases_no_text", "an_unknown_action", "not_a_string",
)


def _stored_final_rows():
    """Built inside the test, not at import: these rows call the renderer, and a fault in the
    renderer must fail a test by name, not stop the file from being collected."""
    i, step7 = _confirmed_inputs()
    i["reconciliation"]["reconciliation"][0]["frequency"] = "TDS\tdaily"      # written by the model: no edit may hold it
    out = RR.render(i, step7)
    a, c = out["part_a"], out["c_body"]
    assert "\t" in a and "\t" in c and out["part_c"].startswith(out["banner"])
    plain_i, plain_7 = _confirmed_inputs()
    plain = RR.render(plain_i, plain_7)
    pa, pc = plain["part_a"], plain["c_body"]
    at_limit = pa + "\n" + "x" * (RR.MAX_DOCUMENT_CHARS - len(pa) - 1)
    assert len(at_limit) == RR.MAX_DOCUMENT_CHARS
    edited = pa.replace("1 week", "7 days")
    edited_c = pc.replace("1 week", "7 days")
    noted_i, noted_7, _ = inputs()                              # no entry confirmed: PART C holds notes to the clinician
    noted = RR.render(noted_i, noted_7)
    assert "[" in noted["c_body"]
    A, E = "accepted_unchanged", "edited"
    return {
        # name: (the render, the document, the recorded action, the stored text, is it what that path stores)
        "accepted_the_rendered_text": (plain, "part_a", A, pa, True),
        "accepted_the_rendered_text_with_a_tab": (out, "part_a", A, a, True),
        "accepted_part_c_without_its_banner_with_a_tab": (out, "part_c", A, c, True),
        "accepted_but_part_c_keeps_its_banner": (out, "part_c", A, out["part_c"], False),
        # The rendered text to the letter, and still refused: accepting keeps PART C's checks.
        "accepted_part_c_that_holds_a_note_to_the_clinician": (noted, "part_c", A, noted["c_body"], False),
        "accepted_but_a_word_differs": (plain, "part_a", A, edited, False),
        "accepted_but_a_line_is_added": (plain, "part_a", A, pa + "PS\n", False),
        "accepted_but_the_final_newline_is_gone": (plain, "part_a", A, pa.rstrip("\n"), False),
        "edited_a_word": (plain, "part_a", E, edited, True),
        "edited_part_c_a_word": (plain, "part_c", E, edited_c, True),
        "edited_typed_at_the_limit_stored_one_over": (plain, "part_a", E, at_limit + "\n", True),
        "edited_two_over_the_limit": (plain, "part_a", E, at_limit + "x\n", False),
        "edited_without_the_final_newline": (plain, "part_a", E, edited.rstrip("\n"), False),
        "edited_with_two_final_newlines": (plain, "part_a", E, edited + "\n", False),
        "edited_with_space_before_the_final_newline": (plain, "part_a", E, edited.rstrip("\n") + " \n", False),
        "edited_but_it_is_the_rendered_text": (plain, "part_a", E, pa, False),
        # W10 PR B (R5): a document edit may keep a tab.
        "edited_with_a_tab_from_the_draft": (out, "part_a", E, a.replace("1 week", "7 days"), True),
        "edited_with_a_placeholder": (plain, "part_a", E, edited + "{{X}}\n", False),
        "edited_without_the_medicines_box": (plain, "part_a", E, edited.replace("MEDICATIONS:", "MEDICINES:"), False),
        "edited_part_c_with_a_square_bracket": (plain, "part_c", E, edited_c + "[check]\n", False),
        "edited_part_c_still_with_its_banner": (plain, "part_c", E, plain["part_c"].replace("1 week", "7 days"), False),
        "edited_only_a_newline": (plain, "part_a", E, "\n", False),
        "edited_empty": (plain, "part_a", E, "", False),
        "edited_not_a_string": (plain, "part_a", E, 5, False),
        "edited_a_list": (plain, "part_a", E, [pa], False),
        "an_action_that_releases_no_text": (plain, "part_a", "rejected", pa, False),
        "an_unknown_action": (plain, "part_a", "approved", pa, False),
        "not_a_string": (plain, "part_a", A, None, False),
    }


@pytest.mark.parametrize("name", STORED_FINAL_ROWS)
def test_a_stored_final_text_is_what_its_recorded_action_stores_or_it_is_refused(name):
    rows = _stored_final_rows()
    assert tuple(rows) == STORED_FINAL_ROWS                       # every row is run, and none is spare
    rendered, doc, action, text, ok = rows[name]
    if ok:
        assert RR.stored_final(doc, rendered, action, text) == text
    else:
        # Refused with final_document's own code where that is what refuses it (a missing
        # block, a note in PART C); on load every one of them closes the review the same way.
        assert code(RR.stored_final, doc, rendered, action, text) in (
            "edit_invalid", "required_block_missing", "clinician_note_in_part_c")


@pytest.mark.parametrize("doc", RR.DOCS)
def test_whatever_final_document_returns_stored_final_accepts_at_the_boundaries(doc):
    """The property at its source: for the accept path and for the edit path, whatever
    `final_document` returns is accepted back, with the action the handler records for it."""
    i, step7 = _confirmed_inputs(advice=True)
    out = RR.render(i, step7)
    body = RR.generated_body(doc, out)
    shown = out[doc]
    rng = random.Random(20261212)
    typed = [None, shown, body, body.replace("1 week", "7 days"), "\n\n" + body, body + "\n\n  \n",
             body.rstrip("\n") + "\n\n" + "x" * (RR.MAX_DOCUMENT_CHARS - len(body) - 1),
             shown.rstrip("\n") + "\n\n" + "x" * (RR.MAX_DOCUMENT_CHARS - len(shown) - 1),
             body.rstrip("\n") + "\n\n" + "x" * (RR.MAX_DOCUMENT_CHARS - len(body) - 4) + " \n\n"]
    for _ in range(40):                                                  # and edits made at random places
        lines = body.split("\n")
        for _n in range(rng.randint(1, 3)):
            lines.insert(rng.randint(0, len(lines)), rng.choice(["", "Added by the clinician.", "  indented  ", " wide　"]))
        typed.append("\n".join(lines) + rng.choice(["", "\n", " \n \n"]))
    stored_some = 0
    for text in typed:
        assert text is None or len(text) <= RR.MAX_DOCUMENT_CHARS
        try:
            final = RR.final_document(doc, out, text)
        except RR.ReviewError:
            continue                                                     # refused when sent: nothing is stored
        action = "accepted_unchanged" if final == body else "edited"
        assert RR.stored_final(doc, out, action, final) == final
        stored_some += 1
    assert stored_some >= 9


# --- the same question for the two step units: does the load refuse anything they store? -----------

def test_whatever_clean_advice_returns_stored_advice_accepts_on_two_thousand_random_texts():
    rng = random.Random(20261212)
    alphabet = ["a", "Rest", " ", "  ", "\n", "\n\n", " ", " ", " ", "\u0085", "　", "\U0001F600", ".", "é"]
    stored_some = 0
    for _ in range(2000):
        raw = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
        cleaned = RR.clean_advice(raw)
        assert RR.clean_advice(cleaned) == cleaned
        assert RR.stored_advice(json.loads(json.dumps(cleaned, ensure_ascii=False))) == cleaned
        stored_some += bool(cleaned)
    assert stored_some > 1000


def test_whatever_apply_5a_edit_returns_stored_5a_accepts_on_a_thousand_random_edits():
    rng = random.Random(20261212)
    generated = RR.generated_5a(F.reconciliation())
    values = [None, "", "   ", "5mg", " 5mg ", " 5 mg　", "x" * RR.MAX_FIELD_CHARS, " " + "x" * (RR.MAX_FIELD_CHARS - 1),
              "OD", "\U0001F600", "(note)", "5mg; with food"]
    tags, statuses = list(AS.TAG_WORD), list(AS.MED_STATUSES)
    stored = refused = 0
    for _ in range(1000):
        rows = []
        for e in generated["entries"]:
            if rng.random() < 0.2:
                continue                                                 # removed
            row = dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"])
            if rng.random() < 0.5:
                row["confirmed"] = rng.choice([True, False])
            if rng.random() < 0.4:
                row[rng.choice(["dose", "route", "frequency", "previous_dose", "previous_frequency"])] = rng.choice(values)
            if rng.random() < 0.2:
                row["tag"] = rng.choice(tags)
            rows.append(row)
        for n in range(rng.randint(0, 3)):
            rows.append({"entry_id": None, "drug": rng.choice(["zyxoprine", " quvalimab ", "x" * RR.MAX_FIELD_CHARS]),
                         "tag": rng.choice(tags), "dose": rng.choice(values), "route": rng.choice(values),
                         "frequency": rng.choice(values), "previous_dose": rng.choice(values), "previous_frequency": None})
        rng.shuffle(rows)
        try:
            content = RR.apply_5a_edit(generated, {"discharge_status": rng.choice(statuses), "entries": rows})
        except RR.ReviewError:
            refused += 1
            continue
        round_trip = json.loads(json.dumps(content, ensure_ascii=False))
        assert RR.stored_5a(generated, round_trip) == content == round_trip
        stored += 1
    assert stored > 100 and refused > 100


# =====================================================================================================
# Codex re-check 2 on PR #24 (at cfb55a0), 12 Dec 2026: the anchored-block design
# =====================================================================================================

# --- new P1 1: PART C's pinned line is the last line of its advice section -------------------------

ADVICE_THAT_QUOTES_THE_PINNED_SENTENCE = {
    "indented_on_a_line_of_its_own": "Rest.\n {pin}",                        # Codex's case
    "indented_by_three_with_advice_after": "Rest.\n   {pin}\nDrink water.",
    "to_the_letter_on_a_line_of_its_own": "Rest.\n{pin}",
    "to_the_letter_then_more_advice": "{pin}\nRest.",
    "twice_indented": "Rest.\n {pin}\n  {pin}\nDrink water.",
    "inside_a_sentence": "Remember: {pin}",
    "the_other_audiences_sentence_indented": "Rest.\n {other}",
    "under_the_sections_own_heading": "Rest.\n{heading}\n{pin}",
    "no_quotation": "Rest.",
    "no_advice": "",
}


@pytest.mark.parametrize("audience", ["adult", "parent_or_carer"])
@pytest.mark.parametrize("name", sorted(ADVICE_THAT_QUOTES_THE_PINNED_SENTENCE))
def test_part_cs_pinned_line_is_the_last_line_of_the_advice_section_whatever_the_advice_quotes(name, audience):
    from pipeline import render as RN
    from pipeline import safety_net as SN
    i, step7 = _confirmed_inputs()[:2]
    pin, other = (SN.ADULT_LINE, SN.PAEDIATRIC_LINE) if audience == "adult" else (SN.PAEDIATRIC_LINE, SN.ADULT_LINE)
    step7["audience"] = audience
    heading = RN.HEADINGS[audience]["safety_net"]
    advice = RR.clean_advice(ADVICE_THAT_QUOTES_THE_PINNED_SENTENCE[name].format(pin=pin, other=other, heading=heading))
    i["safety_net"] = RR.safety_net_for_render(dict(i["safety_net"], pinned_line=pin), advice)
    out = RR.render(i, step7)
    lines = out["c_body"].split("\n")
    blocks = {b["block"]: b for b in out["required"]["part_c"]}
    section, pinned = blocks["safety_net"], blocks["pinned_line"]
    assert section["lines"] == [heading] + i["safety_net"]["part_c"].split("\n")
    assert pinned["lines"] == [pin] and pinned["start"] == section["start"] + len(section["lines"]) - 1
    assert lines[pinned["start"]] == pin and lines[section["start"]:pinned["start"] + 1] == section["lines"]
    # as rendered, PART C is a final text; with the real pinned line typed over, it is not
    assert RR.final_document("part_c", out, None) == out["c_body"]
    typed_over = "\n".join(lines[:pinned["start"]] + ["Come back if you are worried."] + lines[pinned["start"] + 1:])
    with pytest.raises(RR.ReviewError) as refused:
        RR.final_document("part_c", out, typed_over)
    assert (refused.value.code, refused.value.detail) == (
        "required_block_missing", {"block": "pinned_line", "at": out["required"]["part_c"].index(pinned)})
