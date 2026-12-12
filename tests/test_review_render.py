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
    real = RR.occurrences
    expected = sum(len(blocks) for blocks in RR.render(i, step7)["required"].values())
    assert expected == 11                       # this generation: 4 in A, 4 in B, 3 in C
    for nth in range(expected):                 # whichever one is not found
        calls = []

        def occurrences(doc_lines, block_lines, nth=nth, calls=calls, **how):
            calls.append(1)
            return [] if len(calls) == nth + 1 else real(doc_lines, block_lines, **how)
        monkeypatch.setattr(RR, "occurrences", occurrences)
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


# =================================================================================================
# W10 follow-ups, PR A (11 Dec 2026; ADR-013 "The review follow-ups, PR A")
# =================================================================================================

# --- follow-up 2: the "Held back" pointer is located from the decision that made it --------------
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

    def omits(p, headings, comp, held_headings, fill):
        return real(p, headings, comp, set() if p == part else held_headings, fill)
    monkeypatch.setattr(AS, "_render_sections", omits)
    assert code(RR.render, i, step7) == "block_not_found"


def test_a_pointer_without_its_heading_closes_the_render(monkeypatch):
    """Located TOGETHER: the pointer under another heading is not the block."""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections

    def renamed(p, headings, comp, held_headings, fill):
        out = real(p, headings, comp, held_headings, fill)
        return ["TREATMENT GIVEN:" if line == "TREATMENT:" else line for line in out]
    monkeypatch.setattr(AS, "_render_sections", renamed)
    assert code(RR.render, i, step7) == "block_not_found"


def test_a_pointer_the_decision_did_not_predict_closes_the_render(monkeypatch):
    """The other direction: never fewer protected pointers than the document shows."""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections

    def one_more(p, headings, comp, held_headings, fill):
        out = real(p, headings, comp, held_headings, fill)
        return out + (["ALSO HELD:", AS.HELD_BACK_LINE, ""] if p == "part_a" and "vte_assessment" in headings else [])
    monkeypatch.setattr(AS, "_render_sections", one_more)
    assert code(RR.render, i, step7) == "block_not_found"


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
    assert RR.has_block(doc, {"block": "medications", "lines": BOX, "ends": ends}) is found


def test_only_the_two_blocks_a_review_can_change_must_end_and_each_does_in_every_render():
    for kw in ({}, {"status": "none_required"}, {"advice": True, "held": True, "language": True,
                                                 "resus_documented": True}):
        i, step7, _ = inputs(**kw)
        out = RR.render(i, step7)
        for doc in RR.DOCS:
            body = (out["c_body"] if doc == "part_c" else out[doc]).split("\n")
            for b in out["required"][doc]:
                assert b["ends"] is (b["block"] in (RR.BLOCK_MEDS, RR.BLOCK_SAFETY_NET)), (doc, b["block"])
                assert RR.has_block(body, b)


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
    assert (refused.value.code, refused.value.detail) == ("required_block_missing", {"block": block["block"]})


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

# --- P1 2 and P1 3: where a required block is located ---------------------------------------------
# CLASS: a required block found inside another required block, or found where it does not qualify.
# `locate` chooses the FIRST candidate that (a) is outside every block already located, and (b)
# for a block that must end, is followed by a blank line or the end of the text. What it returns
# is that candidate's own lines, and where it starts.

H, P = "GP ACTIONS:", "the pointer line."
LOCATE = {    # name: (document, block, taken, ends, exact, the start expected or None)
    "the_first_match_ignoring_end_space": (["x", "  " + H + " ", " " + P, H, P], [H, P], [], False, False, 1),
    "exact_lines_only": (["x", "  " + H + " ", " " + P, H, P], [H, P], [], False, True, 3),
    "a_candidate_inside_a_located_block_is_passed_over": (["x", "  " + H, "  " + P, "y", H, P], [H, P], [(0, 4)], False, False, 4),
    "one_that_only_overlaps_its_first_line_too": (["x", H, P, "y", H, P], [H, P], [(0, 2)], False, False, 4),
    "one_that_only_overlaps_its_last_line_too": (["x", H, P, "y", H, P], [H, P], [(2, 4)], False, False, 4),
    "a_block_that_ends_before_it_does_not_overlap": (["x", H, P, "y"], [H, P], [(0, 1), (3, 4)], False, False, 1),
    "every_candidate_inside_located_blocks": (["x", H, P, H, P], [H, P], [(1, 5)], False, False, None),
    "the_first_candidate_does_not_end_the_second_does": ([H, P, "more", H, P, "", "t"], [H, P], [], True, False, 3),
    "ends_at_the_end_of_the_text": ([H, P, "more", H, P], [H, P], [], True, False, 3),
    "ends_on_a_spaces_only_line": ([H, P, "more", H, P, "   ", "t"], [H, P], [], True, False, 3),
    "no_candidate_ends": ([H, P, "more", H, P, "t"], [H, P], [], True, False, None),
    "the_one_that_ends_is_inside_a_located_block": ([H, P, "more", H, P, ""], [H, P], [(3, 6)], True, False, None),
    "an_indented_one_that_ends_is_chosen_with_its_own_lines": (["  " + H, "  " + P, "", H, P, "t"], [H, P], [], True, False, 0),
    "not_there": (["x", H, "y", P], [H, P], [], False, False, None),
    "a_block_longer_than_the_document": ([H], [H, P], [], False, False, None),
}


@pytest.mark.parametrize("name", sorted(LOCATE))
def test_locate_chooses_the_first_candidate_that_qualifies_and_keeps_its_own_lines(name):
    doc, block, taken, ends, exact, start = LOCATE[name]
    found = RR.locate(doc, block, taken=taken, ends=ends, exact=exact)
    if start is None:
        assert found is None
    else:
        assert found == doc[start:start + len(block)] and found.start == start


def test_the_pointer_pair_is_matched_to_the_letter_as_8a_prints_it(monkeypatch):
    """An indented pair that stands OUTSIDE every block, before the real one (simulated: 8a
    does not print one). The other blocks are located ignoring space at the line ends; the pair
    is not, as the base scanned for the line itself. The real pair is the block."""
    i, step7, _ = inputs(held=True)
    real = AS._render_sections

    def with_an_indented_pair(p, headings, comp, held_headings, fill):
        out = real(p, headings, comp, held_headings, fill)
        if p == "part_a" and "presenting_complaint" in headings:
            return ["  TREATMENT:", "  " + AS.HELD_BACK_LINE, ""] + out
        return out
    monkeypatch.setattr(AS, "_render_sections", with_an_indented_pair)
    out = RR.render(i, step7)
    assert _held(out["required"]["part_a"]) == [["TREATMENT:", AS.HELD_BACK_LINE]]


def _blocks(*named):
    return [{"block": n, "lines": lines, "ends": n in RR.ENDING_BLOCKS} for n, lines in named]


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
    "reported_in_the_views_order_not_the_order_located": (
        _blocks(("re_line", ["Re: x"]), ("held_back", [H, P]), ("medications", BOX_WITH_A_COPY)), ["t"], "re_line"),
    "the_pinned_line_counts_as_the_last_line_of_the_advice_section": (
        _blocks(("medications", ["Your medicines", "- A"]), ("pinned_line", PINNED_C), ("safety_net", ADVICE_C)),
        ["Your medicines", "- A", ""] + ADVICE_C + [""], None),
    "the_pinned_line_inside_the_medicines_box_does_not_count": (
        _blocks(("medications", ["Your medicines", "- A", PIN, "daily"]), ("pinned_line", PINNED_C), ("safety_net", ADVICE_C)),
        ["Your medicines", "- A", PIN, "daily", "", "Ask the ward.", ""], "pinned_line"),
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


@pytest.mark.parametrize("name", sorted(MISSING))
def test_a_required_block_counts_in_a_final_text_only_outside_the_other_required_blocks(name):
    required, lines, missing = MISSING[name]
    assert RR.missing_block(lines, required) == missing


def test_the_order_blocks_are_located_in_the_two_free_text_blocks_first():
    """The medicines box, then the safety-net block, then the rest as the view lists them. A copy
    of any other block can only sit inside one of those two (a 5a value, typed advice), and the
    box comes before the safety-net block in A, B and C."""
    names = ["identifiers_line", "contradictions", "medications", "pinned_line", "safety_net", "held_back", "held_back"]
    order = RR.location_order(_blocks(*((n, [n]) for n in names)))
    assert [names[i] for i in order] == ["medications", "safety_net", "identifiers_line", "contradictions",
                                         "pinned_line", "held_back", "held_back"]
    assert order == [2, 4, 0, 1, 3, 5, 6]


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

# --- new P1 2: placement by search, not first fit ---------------------------------------------------
# THE RULE: a document qualifies when there is an ARRANGEMENT: a qualifying place for every required
# block (its lines; its ending if it must end) with no two places overlapping. One exemption: PART
# C's pinned line stands on the last line of PART C's advice section.

import itertools
import random


def _all_arrangements(doc, blocks):
    """Every arrangement, by brute force: the rule written out, with no cleverness."""
    places = [RR.occurrences(doc, b["lines"], ends=b["ends"], exact=True) for b in blocks]
    found = []
    for starts in itertools.product(*places):
        spans = [(s, s + len(b["lines"])) for s, b in zip(starts, blocks)]
        ok = True
        for i, j in itertools.combinations(range(len(blocks)), 2):
            if {blocks[i]["block"], blocks[j]["block"]} == {"pinned_line", "safety_net"}:
                continue
            if spans[i][0] < spans[j][1] and spans[j][0] < spans[i][1]:
                ok = False
                break
        if ok:
            found.append(list(starts))
    return found


def _first_in_the_order_located(arrangements, blocks):
    order = RR.location_order(blocks)
    return min(arrangements, key=lambda starts: [starts[k] for k in order])


M2, S2 = ["Your medicines", "- A"], ["Advice and getting help", "Your medicines", "- A", "", PIN]
ARRANGE = {    # name: (the required blocks, the text's lines, the starts expected in the blocks' order, or None)
    "each_block_once": (_blocks(("medications", M2), ("held_back", [H, P])), ["t"] + M2 + ["", H, P], [1, 4]),
    "codex_the_advice_section_above_the_box": (      # first fit took the quotation at 2 and found no section
        _blocks(("medications", M2), ("pinned_line", PINNED_C), ("safety_net", S2)), ["t"] + S2 + [""] + M2 + [""], [7, 5, 1]),
    "codex_the_box_above_the_advice_section": (
        _blocks(("medications", M2), ("pinned_line", PINNED_C), ("safety_net", S2)), ["t"] + M2 + [""] + S2 + [""], [1, 8, 4]),
    "the_box_deleted_only_the_quotation_left": (
        _blocks(("medications", M2), ("pinned_line", PINNED_C), ("safety_net", S2)), ["t"] + S2 + [""], None),
    "two_arrangements_the_earlier_box_is_kept": (
        _blocks(("medications", M2), ("held_back", [H, P])), M2 + ["", H, P, ""] + M2 + [""], [0, 3]),
    "the_copy_inside_the_box_and_the_real_pair": (
        _blocks(("held_back", [H, P]), ("medications", BOX_WITH_A_COPY)), ["t"] + BOX_WITH_A_COPY + ["", H, P], [7, 1]),
    "only_the_copy_inside_the_box": (
        _blocks(("held_back", [H, P]), ("medications", BOX_WITH_A_COPY)), ["t"] + BOX_WITH_A_COPY + [""], None),
    "three_blocks_where_first_fit_fails_twice": (
        _blocks(("medications", ["m"]), ("safety_net", ["s", "m"]), ("re_line", ["r", "s", "m"])),
        ["r", "s", "m", "", "s", "m", "", "m", ""], [7, 4, 0]),
    "a_block_with_no_place": (_blocks(("medications", M2), ("held_back", [H, P])), ["t"] + M2 + [""], None),
    "no_blocks": ([], ["t"], []),
}


@pytest.mark.parametrize("name", sorted(ARRANGE))
def test_an_arrangement_is_found_whenever_there_is_one_and_it_is_the_first_in_the_order_located(name):
    blocks, doc, expected = ARRANGE[name]
    assert RR.arrange(doc, blocks) == expected
    every = _all_arrangements(doc, blocks)
    assert (expected is None) is (not every)
    if expected is not None and blocks:
        assert expected == _first_in_the_order_located(every, blocks)
    assert (RR.missing_block(doc, blocks) is None) is (expected is not None)


def _random_case(rng):
    words = ["a", "b", "c", ""]
    names = ["medications", "safety_net", "re_line", "held_back", "sign_off"]
    count = rng.randint(1, 4)
    blocks = []
    for name in rng.sample(names, count):
        lines = [rng.choice(words[:3])] + [rng.choice(words) for _ in range(rng.randint(0, 2))]
        if lines[-1] == "":
            lines[-1] = rng.choice(words[:3])
        blocks.append({"block": name, "lines": lines, "ends": name in RR.ENDING_BLOCKS})
    if rng.random() < 0.3 and any(b["block"] == "safety_net" for b in blocks):
        section = next(b for b in blocks if b["block"] == "safety_net")
        blocks.insert(rng.randint(0, len(blocks)), {"block": "pinned_line", "lines": section["lines"][-1:], "ends": False})
    doc = [rng.choice(words) for _ in range(rng.randint(3, 14))]
    for b in rng.sample(blocks, rng.randint(0, len(blocks))):          # plant some blocks so that many cases qualify
        at = rng.randint(0, len(doc))
        doc[at:at] = b["lines"] + [""]
    return doc, blocks


def test_the_search_agrees_with_the_rule_written_out_on_three_thousand_small_texts():
    """The property: for any text and any blocks, `arrange` finds an arrangement exactly when
    brute force does, and the one it returns is the first in the order located."""
    rng = random.Random(20261212)
    with_one = without = 0
    for _ in range(3000):
        doc, blocks = _random_case(rng)
        every = _all_arrangements(doc, blocks)
        got = RR.arrange(doc, blocks)
        if every:
            with_one += 1
            assert got == _first_in_the_order_located(every, blocks), (doc, blocks)
            assert RR.missing_block(doc, blocks) is None
        else:
            without += 1
            assert got is None, (doc, blocks)
            assert RR.missing_block(doc, blocks) in [b["block"] for b in blocks], (doc, blocks)
    assert with_one > 500 and without > 500


def _own_places(doc, blocks):
    """For each block, its qualifying places that do not lie inside a qualifying place of another
    block (PART C's pinned line inside its advice section excepted): the places where it stands
    as a block of its own."""
    places = [RR.occurrences(doc, b["lines"], ends=b["ends"], exact=True) for b in blocks]
    own = []
    for i, b in enumerate(blocks):
        mine = []
        for s in places[i]:
            e = s + len(b["lines"])
            inside = any(t <= s and e <= t + len(o["lines"]) for j, o in enumerate(blocks) if j != i
                         and {b["block"], o["block"]} != {"pinned_line", "safety_net"} for t in places[j])
            if not inside:
                mine.append(s)
        own.append(mine)
    return own


def _only_contained(doc, blocks):
    """True when two different blocks' places overlap only by one lying inside the other."""
    places = [RR.occurrences(doc, b["lines"], ends=b["ends"], exact=True) for b in blocks]
    for i, j in itertools.combinations(range(len(blocks)), 2):
        if {blocks[i]["block"], blocks[j]["block"]} == {"pinned_line", "safety_net"}:
            continue
        for s in places[i]:
            for t in places[j]:
                a, b = (s, s + len(blocks[i]["lines"])), (t, t + len(blocks[j]["lines"]))
                if a[0] < b[1] and b[0] < a[1] and not (a[0] <= b[0] and b[1] <= a[1]) and not (b[0] <= a[0] and a[1] <= b[1]):
                    return False
    return True


def test_the_block_named_has_no_place_of_its_own_and_is_the_first_such_in_the_views_order():
    """WHICH block a refusal names, and why its sentence is true: "The {block} is missing or
    changed." It is the first block, in the view's order, with no place of its own. Where blocks
    overlap only by one lying inside the other (every block this code renders: see the next
    test), no arrangement means such a block exists, so there is always one to name."""
    rng = random.Random(20261212)
    named = 0
    for _ in range(4000):
        doc, blocks = _random_case(rng)
        if _all_arrangements(doc, blocks) or not _only_contained(doc, blocks):
            continue
        own = _own_places(doc, blocks)
        without = [b["block"] for b, mine in zip(blocks, own) if not mine]
        assert without, (doc, blocks)                                     # the proof's claim
        assert RR.missing_block(doc, blocks) == without[0], (doc, blocks)
        named += 1
    assert named > 300


def test_no_required_block_of_a_real_render_ends_with_the_lines_another_begins_with():
    """What makes "overlap only by lying inside" true of the blocks this code renders, in ANY
    text a clinician can make of them: two runs of lines overlap without one holding the other
    only if the end of one is the beginning of the other."""
    for kw in ({}, {"status": "none_required"}, {"advice": True},
               {"advice": True, "held": True, "language": True, "resus_documented": True,
                "contradiction": [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "ramipril 2.5mg OD")]}):
        for edit in (None, "Rest at home.", f"Rest.\n\n{LABEL}\n{PIN}\nMore.", ""):
            i, step7, _ = inputs(**kw)
            i["safety_net"] = RR.safety_net_for_render(i["safety_net"], edit)
            out = RR.render(i, step7)
            for doc in RR.DOCS:
                blocks = out["required"][doc]
                for x, y in itertools.permutations(blocks, 2):
                    if {x["block"], y["block"]} == {"pinned_line", "safety_net"}:
                        continue
                    for n in range(1, min(len(x["lines"]), len(y["lines"]))):
                        assert x["lines"][-n:] != y["lines"][:n], (doc, x["block"], y["block"])
                assert RR.fused_blocks(blocks) == []


def test_where_two_blocks_could_share_a_line_without_one_holding_the_other_there_is_still_one_answer():
    """The case the block shapes rule out, kept total: the end of one block is the start of
    another, and the text holds them fused. No block lies inside another, so the block named is
    the first, in the order located, that cannot be given a place once those before it have
    theirs."""
    blocks = _blocks(("re_line", ["a", "b"]), ("sign_off", ["b", "c"]))
    assert RR.fused_blocks(blocks) == [("re_line", "sign_off")]
    assert RR.arrange(["a", "b", "c"], blocks) is None
    assert RR.missing_block(["a", "b", "c"], blocks) == "sign_off"
    assert RR.missing_block(["a", "b", "", "b", "c"], blocks) is None


@pytest.mark.parametrize("x,y,fused", [
    (["a", "b"], ["b", "c"], [("re_line", "sign_off")]),                 # the end of one is the start of the other
    (["a", "b", "c"], ["b", "c", "d"], [("re_line", "sign_off")]),
    (["a"], ["a", "b"], []),                                             # x is wholly the start of y: it lies inside y
    (["a", "b"], ["a", "b", "c"], []),
    (["b"], ["a", "b"], []),                                             # x is wholly the end of y: it lies inside y
    (["b", "c"], ["a", "b", "c"], []),
    (["a", "b"], ["c", "d"], []),
    (["a"], ["a"], []),
], ids=["end_is_start", "two_lines_shared", "wholly_the_start_one_line", "wholly_the_start", "wholly_the_end_one_line",
        "wholly_the_end", "nothing_shared", "the_same_line"])
def test_two_blocks_are_fused_only_when_neither_holds_the_other(x, y, fused):
    """A block that is wholly the start, or wholly the end, of another lies INSIDE it wherever
    the two overlap: that is containment, which the naming rule handles, and not a fused pair."""
    assert RR.fused_blocks(_blocks(("re_line", x), ("sign_off", y))) == fused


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
    assert (refused.value.code, refused.value.detail) == ("required_block_missing", {"block": "medications"})


def test_the_render_keeps_the_first_arrangement_and_the_documents_own_lines(monkeypatch):
    """At render too the blocks are placed by search. With a quotation of PART C's medicines box
    typed as advice, the box and the section are each located at their own place, with the
    lines the document shows there."""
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
    starts = RR.arrange(lines, out["required"]["part_c"])
    assert starts == [b["start"] for b in out["required"]["part_c"]]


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
        "edited_with_a_tab_from_the_draft": (out, "part_a", E, a.replace("1 week", "7 days"), False),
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
    assert (refused.value.code, refused.value.detail) == ("required_block_missing", {"block": "pinned_line"})
