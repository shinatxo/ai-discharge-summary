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
