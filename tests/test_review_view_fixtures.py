"""The SPA's fixture file is what the review function returns today (W10 PR 2).

`ui-spa/src/test/fixtures/review-views.json` is built by `tests/build_review_views.py` from
the real review function. This test builds it again and requires the committed file back,
byte for byte, so the SPA's tests cannot pass on a view the API no longer returns.

    REVIEW_FIXTURES_WRITE=1 python -m pytest -p no:cacheprovider -q tests/test_review_view_fixtures.py

writes the file (after a deliberate change to the review API).

THE NUMBER (TI-W10-69, decision 68; ADR-013, "The version check"). The second half of this file holds
`tests/review_contract.json`: what the review screen and the review function agree on, recorded under the
number they agree on it by. If what they agree on changes and the number does not, the test fails and says
to raise it. The rule, and the command that writes the record again, are RULE and COMMAND below.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
from collections import Counter

import pytest

import build_review_views as B
import review_fixture as F
import test_review_messages as M
from test_review import call, confirm_all, view

import review_record as REC  # noqa: E402  (review_fixture put src/generate on the path)
import review_render as RR  # noqa: E402
from pipeline import assemble as AS  # noqa: E402
from pipeline import reconcile as RC  # noqa: E402
from pipeline import render as RN  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402
from pipeline.compose import A_HEADINGS, B_HEADINGS  # noqa: E402


def test_the_committed_fixtures_are_what_the_review_function_returns(
        fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch):
    text = B.dumps(B.build(fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch))
    if os.environ.get("REVIEW_FIXTURES_WRITE") == "1":
        B.OUT.parent.mkdir(parents=True, exist_ok=True)
        B.OUT.write_text(text, encoding="utf-8")
    assert B.OUT.read_text(encoding="utf-8") == text, (
        "the committed fixtures differ from a fresh build: see this file's docstring")


def test_a_second_build_is_identical_so_the_check_cannot_flap(
        fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch):
    first = B.dumps(B.build(fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch))
    fake_ddb.items.clear()
    second = B.dumps(B.build(fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch))
    assert first == second


def test_the_fixtures_hold_what_the_spa_tests_rest_on():
    data = json.loads(B.OUT.read_text(encoding="utf-8"))
    views = data["views"]
    # The gate test's case: a final text exists and nothing may be released (carried 1).
    for name in ("one_document_decided", "two_documents_decided", "before_step_edit"):
        a = views[name]["units"]["part_a"]
        assert a["final_text"] and a["can_release"] is False and views[name]["finalised"] is False
    # A hand-edited document's final text is not its draft text.
    b = views["finalised_mixed"]["units"]["part_b"]
    assert b["state"]["action"] == "edited" and b["final_text"] != b["text"] and b["can_release"] is True
    c = views["finalised_mixed"]["units"]["part_c"]
    assert c["state"]["action"] == "rejected" and c["can_release"] is False and c["final_text"] is None
    # The REV# item's hash is the hash of the final text (the download test's anchor).
    for name, hashes in data["released_final_sha256"].items():
        for doc in RR.DOCS:
            final = views[name]["units"][doc]["final_text"]
            expected = hashlib.sha256(final.encode("utf-8")).hexdigest() if final is not None else None
            assert hashes[doc] == expected, (name, doc)
    # PART C is released without its banner.
    c_all = views["finalised_all"]["units"]["part_c"]
    assert c_all["banner"] and c_all["text"].startswith(c_all["banner"]) and c_all["banner"] not in c_all["final_text"]
    # The step change dropped the hand-edited letter and every document whose text changed.
    before, after = views["before_step_edit"], views["after_step_edit"]
    assert before["units"]["part_b"]["state"]["action"] == "edited"
    assert all(after["units"][d]["state"] is None for d in RR.DOCS)
    # W10 PR B: the entries the review marks, each with the fields that hold the mark and the value
    # as the draft wrote it; the refusals that name them by index; and the advice that cannot be confirmed.
    held = views["held_entries"]["units"][RR.UNIT_5A]["entries"]
    assert [(e["marks"], e["not_typable_fields"]) for e in held] == [
        (["not_typable"], ["dose"]), (["notes_disagree", "not_typable"], ["frequency", "previous_dose"]),
        (["inferred"], []), (["unverified"], [])]
    assert held[0]["dose"] == B.HELD_DOSE and held[1]["frequency"] == B.HELD_FREQUENCY
    assert held[1]["previous_dose"] == B.HELD_PREVIOUS_DOSE                  # not stripped (ruling 9)
    changed = views["held_entries_changed"]["units"][RR.UNIT_5A]
    assert changed["unresolved"] == [] and all(e["not_typable_fields"] == [] for e in changed["entries"])
    assert [e["clinician"] for e in changed["entries"]] == ["edited", "edited", "confirmed", "confirmed"]
    refusals = data["refusals"]
    assert refusals["marks_unresolved_not_typable_one"]["detail"] == {"entries": [1], "not_typable": [1]}
    assert refusals["marks_unresolved_not_typable_all"]["detail"] == {"entries": [0, 2], "not_typable": [0, 2]}
    assert refusals["marks_unresolved_not_typable_some"]["detail"] == {"entries": [0, 1, 2, 3], "not_typable": [0, 1]}
    assert refusals["marks_unresolved"]["detail"] == {"entries": [1, 2, 3]}  # as it was: none of them is such an entry
    assert refusals["edit_invalid_held_field"]["detail"] == {"entry": 0, "field": "dose"}
    assert refusals["advice_not_typable"] == {"ok": False, "error": "advice_not_typable"}
    assert views["advice_not_typable"]["units"][RR.UNIT_5B]["can_confirm"] is False
    assert all(v["units"][RR.UNIT_5B]["can_confirm"] is True for n, v in views.items() if n != "advice_not_typable")
    # Codex round 1 on PR #25, P1 3: the places a refusal names.
    same = views["same_names"]["units"][RR.UNIT_5A]["entries"]
    assert [e["drug"] for e in same] == ["Example SR", "Example\tSR"]
    assert refusals["marks_unresolved_same_names"]["detail"] == {"entries": [0, 1], "not_typable": [1]}
    assert refusals["marks_unresolved_first_removed"]["detail"] == {"entries": [0, 1, 2]}
    assert refusals["status_active_first_removed"]["detail"] == {"reason": "active_entry_under_no_list", "entries": [0, 1, 2]}
    # Codex re-check 1 on PR #25, P1: the same entry is one place earlier once the first is removed.
    alike = views["two_alike"]["units"][RR.UNIT_5A]["entries"]
    assert [(e["drug"], e["marks"]) for e in alike] == [
        ("amoxicillin", []), ("ramipril", ["not_typable"]), ("ramipril", ["unverified"])]
    assert refusals["marks_unresolved_two_alike"]["detail"] == {"entries": [1, 2], "not_typable": [1]}
    assert refusals["edit_invalid_two_alike_first_removed"]["detail"] == {"entry": 0, "field": "dose"}
    # W10 PR B2: each required block with its lines; and the refusals the screen's sentences rest on. A
    # detail names a block, and its neighbours, by the fixed word and the place in the view's list.
    for name, view in views.items():
        for doc in RR.DOCS:
            ranges = view["units"][doc]["required_blocks"]
            assert all(0 <= r["start_line"] < r["end_line"] <= view["units"][doc]["text"].count("\n") + 1 for r in ranges), (name, doc)
        by_name = {r["block"]: r for r in view["units"]["part_a"]["required_blocks"]}
        for block, unit in (("medications", RR.UNIT_5A), ("safety_net", RR.UNIT_5B)):
            assert {k: by_name[block][k] for k in ("start_line", "end_line")} == view["units"]["part_a"]["blocks"][unit], name

    def told(view, doc, block, reason=None, nth=0, **neighbours):
        listed = [r["block"] for r in views[view]["units"][doc]["required_blocks"]]
        detail = {"block": block, "at": [i for i, b in enumerate(listed) if b == block][nth]}
        detail.update({"reason": reason} if reason else {})
        detail.update({side: {"block": b, "at": listed.index(b)} for side, b in neighbours.items()})
        return detail
    moved, not_ended = "out_of_order", "no_blank_line_after"
    expected = {
        # neither step unit was ever changed: S9 and S10; and a medicine typed under the box (ruling E)
        "block_moved_first_a": told("steps_accepted", "part_a", "identifiers_line", moved, after="language_line"),
        "block_moved_between_a": told("steps_accepted", "part_a", "medications", moved, before="resuscitation_status", after="safety_net"),
        "block_moved_last_b": told("steps_accepted", "part_b", "sign_off", moved, before="safety_net"),
        "block_moved_between_c": told("steps_accepted", "part_c", "medications", moved, before="translation_header", after="safety_net"),
        "block_not_ended_c": told("steps_accepted", "part_c", "medications", not_ended),
        "block_not_ended_a": told("steps_accepted", "part_a", "safety_net", not_ended),
        "block_medicine_typed_under_a": told("steps_accepted", "part_a", "medications"),
        "pointer_changed": told("two_pointers", "part_a", "held_back", nth=1),
        "pointer_moved": told("two_pointers", "part_a", "held_back", moved, nth=1, before="medications", after="safety_net"),
        # one was: what 8730776 said, of the block it named, with its place (ruling D)
        "required_block_missing": told("steps_decided", "part_a", "medications"),
        "block_moved_between_a_changed_review": told("steps_decided", "part_a", "medications"),
        "block_not_ended_c_changed_review": told("steps_decided", "part_c", "medications"),
        # ... and the same two texts of PART A, sent again after a step unit was decided again (K2)
        "block_moved_first_a_after_the_medicines": told("medicines_accepted_again", "part_a", "language_line"),
        "block_not_ended_a_after_the_medicines": told("medicines_accepted_again", "part_a", "safety_net"),
        "block_moved_first_a_after_the_advice": told("advice_changed_later", "part_a", "safety_net"),
        "block_not_ended_a_after_the_advice": told("advice_changed_later", "part_a", "safety_net"),
    }
    assert {name: refusals[name]["detail"] for name in expected} == expected
    for name, rev, edited in (("steps_accepted", 2, False), ("two_pointers", 2, False), ("medicines_accepted_again", 3, False), ("advice_changed_later", 3, True)):
        units = views[name]["units"]
        assert (views[name]["review_rev"], units[RR.UNIT_5A]["edited"], units[RR.UNIT_5B]["edited"]) == (rev, False, edited), name
    assert refusals["payload_too_large"] == {"ok": False, "error": "payload_too_large"}
    assert refusals["review_state_too_large"] == {"ok": False, "error": "review_state_too_large"}
    assert [r["block"] for r in views["two_pointers"]["units"]["part_a"]["required_blocks"]].count("held_back") == 2
    # Codex re-check 2 on PR #25, P2: the real answer to the retry, with the very list it answers.
    assert refusals["status_active_first_put_back"] == {
        "ok": False, "error": "status_contradicts_entries", "detail": {"reason": "active_entry_under_no_list", "entries": [0, 1, 2, 3]}}
    assert refusals["edit_invalid_first_put_back"] == {"ok": False, "error": "edit_invalid", "detail": {"entry": 3, "field": "dose"}}
    assert set(data["sent"]) == {"status_active_first_put_back", "edit_invalid_first_put_back", "block_moved_first_a", "block_not_ended_a"}
    assert data["block_names"] == B.block_names()
    # No fixture carries the invented user's sub, and the notes are the invented ones.
    assert F.USER not in B.OUT.read_text(encoding="utf-8")
    assert all("zyxoprine" in i["notes"] for i in data["inputs"].values() if "DH:" in i["notes"])


def test_the_strip_list_is_pythons_and_differs_from_javascripts_trim_as_recorded():
    data = json.loads(B.OUT.read_text(encoding="utf-8"))
    cps = data["strip_code_points"]
    assert cps == [c for c in range(0x110000) if chr(c).isspace()] and len(cps) == 29
    assert {0x1C, 0x1D, 0x1E, 0x1F, 0x85} <= set(cps) and 0xFEFF not in cps


# --- what the two sides agree on, recorded under its number ----------------------------------------------

RECORD = B.ROOT / "tests" / "review_contract.json"
RULE = ("Raise the number, in both homes and in the same commit, with any change to what the view, a request or a "
        "refusal holds or means.")
HOMES = ("CONTRACT in src/generate/review_app.py", '"contract" under "rules" in ui-spa/src/review/messages.json')
COMMAND = ("REVIEW_CONTRACT_WRITE=1 REVIEW_FIXTURES_WRITE=1 python -m pytest -p no:cacheprovider -q "
           "tests/test_review_view_fixtures.py")

JSON_TYPES = {type(None): "null", bool: "boolean", int: "integer", float: "number", str: "string", list: "array",
              dict: "object"}


def fields(objects) -> dict[str, str]:
    """Every field of some JSON objects and the types it has in them, one line each: `units.part_a.final_text` ->
    "null or string". The members of a list are `[]`. A field that is not in every object at its place says so."""
    types, inside, seen, held = {}, {}, Counter(), Counter()

    def walk(value, path):
        types.setdefault(path, set()).add(JSON_TYPES[type(value)])
        if isinstance(value, dict):
            seen[path] += 1
            for key, inner in value.items():
                at = f"{path}.{key}" if path else key
                inside[at] = path
                held[at] += 1
                walk(inner, at)
        elif isinstance(value, list):
            for inner in value:
                walk(inner, f"{path}[]")
    for each in objects:
        walk(each, "")
    return {path: " or ".join(sorted(types[path])) + (", not in every one" if held[path] < seen[inside.get(path)] else "")
            for path in sorted(types) if path}


# THE FIXED SETS, READ FROM THE CODE (decision 75, addition a), as tests/test_review_messages.py reads them, and never
# from the views, which hold only some of the words of a set. Where the word stands -> (the set's name in the code, how
# it is read). A `*` is any one unit. Each is read when asked, so that a control can change the code under it.

def _named(module, prefix):
    """The words of every constant of `module` whose name starts with `prefix`: a new one is in the set by its name."""
    return [v for k, v in vars(module).items() if k.startswith(prefix) and isinstance(v, str)]


def _warning_parts():
    """The first argument of each `_warn` call of 8a: a word, or the name the line above gives one of two words to."""
    tree, words = M._tree(M.ASSEMBLE), set()
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)):
        given = {n.targets[0].id: n.value for n in ast.walk(fn)
                 if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
        for node in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and M._name(n.func) == "_warn"):
            part = node.args[0]
            for word in ([part] if isinstance(part, ast.Constant) else [given[part.id].body, given[part.id].orelse]):
                assert M._const(word, str), f"a part of a warning that this cannot read: {ast.unparse(node)}"
                words.add(word.value)
    return words


def _step_codes():
    """The codes of the steps that lay the documents out again (review_render._laid_out): 8a, 8b, and the one function of
    step 7 that 8a calls. A code that `render_failed` names is one of these."""
    step_7 = [n for n in ast.walk(M._tree(STEP_7)) if isinstance(n, ast.FunctionDef) and n.name == "patient_input"]
    assert len(step_7) == 1
    codes = [n.args[0] for tree in (M._tree(M.ASSEMBLE), M._tree(STEP_8B), *step_7) for n in ast.walk(tree)
             if isinstance(n, ast.Call) and M._name(n.func) == "StepError"]
    assert codes and all(M._const(c, str) for c in codes)
    return {c.value for c in codes}


def _refused_fields():
    """`detail.field`: the words written where an edit is refused, and the list's own fields, which a loop gives."""
    app = [n for n in ast.walk(M._tree(M.REVIEW_APP))
           if isinstance(n, ast.FunctionDef) and n.name in ("_decide_step", "_decide_document")]
    assert len(app) == 2
    words = set(RR.VALUE_FIELDS)
    for node in (n for tree in [M._tree(M.REVIEW_RENDER), *app] for n in ast.walk(tree)):
        said = [v for k, v in zip(node.keys, node.values) if M._const(k, str) == "field"] if isinstance(node, ast.Dict) else []
        said += [node.args[1]] if isinstance(node, ast.Call) and M._name(node.func) == "_field_error" else []
        for word in said:
            assert M._const(word, str) or ast.unparse(word) == "field", f"a refused field that this cannot read: {ast.unparse(node)}"
            words |= {word.value} if M._const(word, str) else set()
    return words


STEP_7, STEP_8B = (B.ROOT / "src" / "generate" / "pipeline" / name for name in ("compose_patient.py", "render.py"))
ENTRY = "units.reconcile_medications.entries[]"
VIEW_SETS = {
    "units.*.state.action": ("review_record.ACTIONS", lambda app: REC.ACTIONS),
    "units.*.text_label": ("review_app.DRAFT_LABEL", lambda app: [app.DRAFT_LABEL]),
    "units.*.required_blocks[].block": ("review_render.BLOCK_NAMES", lambda app: RR.BLOCK_NAMES),
    "units.reconcile_medications.discharge_status": ("pipeline.assemble.MED_STATUSES", lambda app: AS.MED_STATUSES),
    "units.reconcile_medications.reconciliation_check": (
        "every answer of pipeline.reconcile.reconciliation_check, asked of each status with no entry and with each tag",
        lambda app: {RC.reconciliation_check(s, entries) for s in AS.MED_STATUSES
                     for entries in [[], *([{"tag": tag}] for tag in AS.TAG_WORD)]}),
    f"{ENTRY}.tag": ("pipeline.assemble.TAG_WORD", lambda app: AS.TAG_WORD),
    f"{ENTRY}.clinician": ("review_render.CLINICIAN_STATES", lambda app: RR.CLINICIAN_STATES),
    f"{ENTRY}.marks[]": ("review_render.MARK_*", lambda app: _named(RR, "MARK_")),
    f"{ENTRY}.not_typable_fields[]": ("review_render.TEXT_FIELDS", lambda app: RR.TEXT_FIELDS),
    f"{ENTRY}.failsafe_reasons[]": ("pipeline.reconcile.FAILSAFE_REASONS", lambda app: RC.FAILSAFE_REASONS),
    f"{ENTRY}.checks[]": ("pipeline.reconcile.CHECKS", lambda app: RC.CHECKS),
    f"{ENTRY}.cites[].role": ("review_app.CITE_LISTS", lambda app: app.CITE_LISTS),
    f"{ENTRY}.cites[].quote_state": ("review_app.QUOTE_*", lambda app: _named(app, "QUOTE_")),
    "units.select_safety_net.route": ("pipeline.safety_net.DOCUMENTED and FALLBACK", lambda app: [SN.DOCUMENTED, SN.FALLBACK]),
    "units.select_safety_net.audience": (
        "every audience of pipeline.safety_net.select_safety_net, asked of each of its AGE_GROUPS",
        lambda app: {SN.select_safety_net({"facts": {"documented_advice": [], "age_group": g}, "flags": []})["audience"]
                     for g in SN.AGE_GROUPS}),
    "units.select_safety_net.pinned_line": ("pipeline.safety_net.ADULT_LINE and PAEDIATRIC_LINE",
                                            lambda app: [SN.ADULT_LINE, SN.PAEDIATRIC_LINE]),
    "warnings[].part": ("the parts that pipeline.assemble gives its _warn calls", lambda app: _warning_parts()),
    "warnings[].heading": ("pipeline.compose.A_HEADINGS and B_HEADINGS, and pipeline.render.ORDER",
                           lambda app: [*A_HEADINGS, *B_HEADINGS, *RN.ORDER]),
    "warnings[].kind": ("pipeline.assemble.WARNING_KINDS", lambda app: AS.WARNING_KINDS),
}
REQUEST_SETS = {
    "unit": ("review_render.UNITS", lambda app: RR.UNITS),
    "action": ("review_app.ACTIONS_IN", lambda app: app.ACTIONS_IN),
    "edit.discharge_status": ("pipeline.assemble.MED_STATUSES", lambda app: AS.MED_STATUSES),
    "edit.entries[].tag": ("pipeline.assemble.TAG_WORD", lambda app: AS.TAG_WORD),
}
REFUSAL_SETS = {
    "message": ("review_app.NOT_FOUND_BODY", lambda app: [app.NOT_FOUND_BODY["message"]]),
    "detail.step_code": ("the codes of the StepErrors in pipeline.assemble, pipeline.render and "
                         "pipeline.compose_patient.patient_input", lambda app: _step_codes()),
    "detail.field": ("the fields named where review_render, _decide_step and _decide_document refuse an edit, and "
                     "review_render.VALUE_FIELDS", lambda app: _refused_fields()),
    "detail.reason": ("review_render.REASON_*", lambda app: _named(RR, "REASON_")),
    "detail.block": ("review_render.BLOCK_NAMES", lambda app: RR.BLOCK_NAMES),
    "detail.before.block": ("review_render.BLOCK_NAMES", lambda app: RR.BLOCK_NAMES),
    "detail.after.block": ("review_render.BLOCK_NAMES", lambda app: RR.BLOCK_NAMES),
}
# The view's other text: the documents' own words, a value or an id. No set of words to hold. (A refusal has none.)
FREE_TEXT = ("job_id", "generated_on", "completed_at", "finalised_at", "units.*.sha256", "units.*.text", "units.*.final_text",
             "units.part_c.banner", "units.select_safety_net.advice_text",
             *(f"{ENTRY}.{f}" for f in ("entry_id", "draft_drug", *RR.TEXT_FIELDS)), f"{ENTRY}.cites[].quote", f"{ENTRY}.cites[].lines[]")


def sets(app) -> dict:
    return {side: {place: {"set": name, "values": sorted(set(read(app)))} for place, (name, read) in table.items()}
            for side, table in (("view", VIEW_SETS), ("request", REQUEST_SETS), ("refusal", REFUSAL_SETS))}


# What no fixture generation has, so that no field of the record has an unknown type (decision 75, point 3): one more
# view, for the record only, built by the review function itself from an invented generation. And the one refusal whose
# detail no fixture has, answered by the function when a layout step refuses the list.

def seldom_seen() -> dict:
    """An invented list with a route, an earlier frequency and a quote that is not in the line it cites; and prose
    that repeats a dose, which 8a warns of by the sentence's number."""
    recon, comp = F.reconciliation(), F.composition()
    first, second = recon["reconciliation"][:2]
    first["route"], second["previous"] = "PO", {"dose": "5mg", "frequency": "BD"}
    first["discharge_cites"] += [dict(F._cite("L005", "amoxicillin 2g"), verified=False, reason="quote_not_found")]
    first.update(citation_status="citation_unverified", reason="quote_not_found")
    [treatment] = [s for s in comp["sections"] if (s["part"], s["heading"]) == ("part_a", "treatment")]
    treatment["text"] = "Treated with amoxicillin 500mg."
    return {"recon": recon, "composition_": comp}


@pytest.fixture
def answers(fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch):
    """The review function with its views and its refusals: the fixture file's, built again from an empty table, and the
    two above. `change(app)` changes the function first, where a control gives one."""
    def _answers(change=lambda app: None):
        def loaded():
            app = load_review()
            change(app)
            return app
        fake_ddb.items.clear()
        built = B.build(fake_ddb, load_dispatcher, load_worker, loaded, monkeypatch)
        views, refusals = list(built["views"].values()), list(built["refusals"].values())
        outcome, notes, _trace = F.released(**seldom_seen())
        F.seed(fake_ddb, load_dispatcher(), load_worker(), outcome, notes)
        app = loaded()
        views.append(view(app))
        laid_out = RR.recon_for_render
        with monkeypatch.context() as step:
            step.setattr(RR, "recon_for_render", lambda stored, content: dict(laid_out(stored, content), discharge_status="?"))
            status, refused, _ = call(app, "POST", {
                "unit": RR.UNIT_5A, "action": "edit", "review_rev": 0, "edit": confirm_all(views[-1]),
                "base_sha256": views[-1]["units"][RR.UNIT_5A]["sha256"]})
        assert (status, refused["error"]) == (422, "render_failed"), refused
        return app, views, [*refusals, refused]
    return _answers


def as_a_record(app, views, refusals) -> dict:
    """What the two sides agree on, as the code has it now, in the record's own form."""
    details: dict = {}
    for r in refusals:
        details.setdefault(r["error"], []).append(r.get("detail"))
    return {
        "contract": app.CONTRACT,
        "view": fields(views),
        "request": {
            "query": F.contract_query(app)["rawQueryString"].replace(str(app.CONTRACT), "<the number>"),
            "a decision": sorted(app.REQUEST_KEYS), "edit of the medicines list": sorted(RR.LIST_EDIT_KEYS),
            "edit of the medicines list, each entry": sorted(RR.ROW_KEYS), "edit of the advice": sorted(app.ADVICE_EDIT_KEYS),
            "edit of a document": sorted(app.DOCUMENT_EDIT_KEYS)},
        "refusals": {
            "codes": {str(status): sorted(c for s, c in M.expected_review_pairs() if s == status)
                      for status in sorted({s for s, _c in M.expected_review_pairs()})},
            "body": {k: v for k, v in fields(refusals).items() if not re.search(r"[.\[]", k)},
            "detail": {code: fields(found) for code, found in sorted(details.items()) if any(found)}},
        "fixed sets": sets(app),
    }


def changes(was, now, at=()) -> list[str]:
    """Every difference between two records, one line each. A field that was renamed is one removed and one added."""
    here = " / ".join(at)
    if isinstance(was, dict) and isinstance(now, dict):
        out = []
        for key in sorted(was.keys() | now.keys()):
            if key not in now:
                out.append(f"{' / '.join((*at, key))}: removed")
            elif key not in was:
                out.append(f"{' / '.join((*at, key))}: added ({json.dumps(now[key], ensure_ascii=False)})")
            else:
                out += changes(was[key], now[key], (*at, key))
        return out
    if isinstance(was, list) and isinstance(now, list):
        return [f"{here}: {v} removed" for v in was if v not in now] + [f"{here}: {v} added" for v in now if v not in was]
    return [] if was == now else [f"{here}: {was} is now {now}"]


def what_to_do(record: dict, now: dict) -> str | None:
    """None where the record holds. Otherwise what has changed and what to do."""
    was_number, number = record["contract"], now["contract"]
    changed = changes(dict(record, contract=None), dict(now, contract=None))
    listed = "".join(f"\n  {line}" for line in changed)
    if number == was_number and not changed:
        return None
    if number == was_number:
        return (f"What the review screen and the review function agree on has changed, and the number is still {number}:{listed}"
                f"\n{RULE}\nThe homes: {HOMES[0]}; {HOMES[1]}.\nThen write the record and the fixtures again:\n  {COMMAND}")
    if number < was_number:
        return f"The number only goes up. It is {number}, and {RECORD.name} was written at {was_number}."
    return (f"The number is {number}, and {RECORD.name} was written at {was_number}. Write it and the fixtures again:"
            f"\n  {COMMAND}{listed}")


def written_again(record: dict | None, now: dict) -> str:
    """The record's new text. It is written again only under a higher number: never to make the test above pass."""
    assert record is None or now["contract"] > record["contract"], (
        f"{RECORD.name} was written at {record['contract']}, and the number is {now['contract']}. {RULE}")
    return json.dumps(now, indent=1, ensure_ascii=False) + "\n"


@pytest.fixture
def now(answers):
    return lambda *change: as_a_record(*answers(*change))


def the_record() -> dict:
    return json.loads(RECORD.read_text(encoding="utf-8"))


def test_what_the_two_sides_agree_on_has_not_changed_without_the_number(now):
    found = now()
    if os.environ.get("REVIEW_CONTRACT_WRITE") == "1":
        RECORD.write_text(written_again(the_record() if RECORD.exists() else None, found), encoding="utf-8")
    problem = what_to_do(the_record(), found)
    assert problem is None, problem


# The controls: the change made in the review function, the views built again, and the test above red. Each is held to
# the function as it is and not to the record, so that a change nobody recorded turns the test above red and not these.

def with_one_more(folder, path, call):
    """A copy of the source file at `path` with one more call in it, for what is read from a file's own text."""
    copy = folder / path.name
    copy.write_text(f"{path.read_text(encoding='utf-8')}\n\ndef one_more():\n    return {call}\n", encoding="utf-8")
    return copy


def _view_with(change):
    def in_the_function(app):
        real = app.State.view

        def view_(self):
            v = real(self)
            change(v)
            return v
        app.State.view = view_
    return in_the_function


CONTROLS = {
    "a field added": (_view_with(lambda v: v.update(seen_by="x")), ['view / seen_by: added ("string")']),
    "a field added to one kind of entry only": (
        _view_with(lambda v: [e.update(seen_by="x") for e in v["units"][RR.UNIT_5A]["entries"][:1]]),
        [f'view / {ENTRY}.seen_by: added ("string, not in every one")']),
    "a field removed": (_view_with(lambda v: v.pop("documents_open")), ["view / documents_open: removed"]),
    "a field renamed": (_view_with(lambda v: v.update(made_on=v.pop("generated_on"))),
                        ["view / generated_on: removed", 'view / made_on: added ("string")']),
    "a type changed": (_view_with(lambda v: v.update(expires_at=str(v["expires_at"]))),
                       ["view / expires_at: integer is now string"]),
    "a type changed in some views only": (_view_with(lambda v: v.update(completed_at=None) if v["review_rev"] else None),
                                          ["view / completed_at: string is now null or string"]),
    "a value added to a fixed set": (lambda app: setattr(app, "QUOTE_WITHDRAWN", "withdrawn"),
                                     [f"fixed sets / view / {ENTRY}.cites[].quote_state / values: withdrawn added"]),
    "a key added to the request": (lambda app: setattr(app, "REQUEST_KEYS", (*app.REQUEST_KEYS, "note")),
                                   ["request / a decision: note added"]),
}


@pytest.mark.parametrize("name", list(CONTROLS))
def test_the_check_above_is_red_positive_control(now, name):
    change, lines = CONTROLS[name]
    problem = what_to_do(now(), now(change))
    assert problem is not None and [line.strip() for line in problem.split("\n")[1:1 + len(lines)]] == lines, problem
    # It says what to do, in the words of the rule, and where.
    assert "the number is still" in problem and RULE in problem and all(home in problem for home in HOMES) and COMMAND in problem


def test_the_check_above_is_red_for_a_new_refusal_code_positive_control(now, monkeypatch, tmp_path):
    """The codes are read from the function's source (decision 75, point 2), so this control is a changed copy of it."""
    unchanged = now()
    monkeypatch.setattr(M, "REVIEW_APP", with_one_more(tmp_path, M.REVIEW_APP, 'Refuse(409, "one_more")'))
    problem = what_to_do(unchanged, now())
    assert problem is not None and problem.split("\n")[1:3] == ["  refusals / codes / 409: one_more added", RULE], problem


def test_every_fixed_set_of_words_is_read_from_the_code_and_not_from_the_views(load_review, monkeypatch, tmp_path):
    """For each of the sets, one word more in the code: the record differs in that set and says so. No view is built,
    so none holds the new word."""
    app = load_review()
    unchanged = sets(app)
    modules = {"review_app": app, "review_record": REC, "review_render": RR, "pipeline.assemble": AS, "pipeline.reconcile": RC}
    assemble = with_one_more(tmp_path, M.ASSEMBLE, '_warn("one_more", "", "", StepError("one_more"))')
    not_one_constant = {
        f"{ENTRY}.marks[]": (RR, "MARK_ONE_MORE", "one_more"),
        f"{ENTRY}.cites[].quote_state": (app, "QUOTE_ONE_MORE", "one_more"),
        "units.reconcile_medications.reconciliation_check": (RC, "reconciliation_check", lambda status, entries: "one_more"),
        "units.select_safety_net.route": (SN, "FALLBACK", "one_more"),
        "units.select_safety_net.audience": (SN, "select_safety_net", lambda inp: {"audience": "one_more"}),
        "warnings[].part": (M, "ASSEMBLE", assemble),
        "units.select_safety_net.pinned_line": (SN, "ADULT_LINE", "one_more"),
        "warnings[].heading": (RN, "ORDER", (*RN.ORDER, "one_more")),
        "message": (app, "NOT_FOUND_BODY", {"message": "one_more"}),
        "detail.step_code": (M, "ASSEMBLE", assemble),
        "detail.field": (M, "REVIEW_RENDER", with_one_more(tmp_path, M.REVIEW_RENDER, '_field_error(0, "one_more")')),
        "detail.reason": (RR, "REASON_ONE_MORE", "one_more"),
    }
    for side, place, name in [(side, place, said["set"]) for side, places in unchanged.items() for place, said in places.items()]:
        if place in not_one_constant:
            module, constant, value = not_one_constant[place]
        else:                                                # the constant that the record names
            module, constant = modules[name.rpartition(".")[0]], name.rpartition(".")[2]
            held = getattr(module, constant)
            value = {**held, "one_more": ""} if isinstance(held, dict) else "one_more" if isinstance(held, str) else (*held, "one_more")
        with monkeypatch.context() as change:
            change.setattr(module, constant, value, raising=False)
            assert f"{side} / {place} / values: one_more added" in changes(unchanged, sets(app)), (place, name)


def _matches(place: str, path: str) -> bool:
    return re.fullmatch(re.escape(place).replace(r"\*", r"[a-z_]+"), path) is not None


def test_the_record_leaves_nothing_of_a_view_or_of_a_refusal_unsaid(answers):
    """Every code that the source gives a detail has its fields in the record. Every field has a type (none is null, or
    an empty list, wherever it was seen). Every field that is text has its set of words, or is listed as free text, and
    not both; in a refusal none is free text. And what the views and the refusals hold at a set's place is in that set,
    so each set stands at the right place."""
    app, views, refusals = answers()
    record = as_a_record(app, views, refusals)
    detail = record["refusals"]["detail"]
    given = {M._const(n.args[0], str) for path in (M.REVIEW_APP, M.REVIEW_RENDER) for n in ast.walk(M._tree(path))
             if isinstance(n, ast.Call) and M._name(n.func) == "ReviewError" and len(n.args) == 2}
    assert given == set(detail) and len(given) == 5
    refusal = {**record["refusals"]["body"], **{f"detail.{k}": types for d in detail.values() for k, types in d.items()}}
    for lines in (record["view"], refusal):
        assert [k for k, types in lines.items() if types.startswith("null") and "or" not in types] == []
        assert [k for k, types in lines.items() if "array" in types and f"{k}[]" not in lines] == []

    text = {side: [k for k, types in lines.items() if "string" in types] for side, lines in (("view", record["view"]), ("refusal", refusal))}
    places = {"view": (*VIEW_SETS, *FREE_TEXT), "refusal": ("error", *REFUSAL_SETS)}      # `error`: the codes themselves
    assert len(text["view"]) > 40 and len(text["refusal"]) == 8
    for side, paths in text.items():
        for path in paths:
            assert sum(_matches(place, path) for place in places[side]) == 1, (side, path)
        for place in places[side]:
            assert any(_matches(place, path) for path in paths), f"no text of a {side} is at {place}"

    held: dict = {}

    def walk(value, path):
        if isinstance(value, dict):
            for key, inner in value.items():
                walk(inner, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            for inner in value:
                walk(inner, f"{path}[]")
        elif isinstance(value, str):
            held.setdefault(path, set()).add(value)
    for v in views:
        walk(v, "")
    for r in refusals:
        walk({"refusal": r}, "")
    for side, prefix in (("view", ""), ("refusal", "refusal.")):
        for place, said in record["fixed sets"][side].items():
            found = set().union(*(words for path, words in held.items() if _matches(prefix + place, path)))
            assert found and found <= set(said["values"]), (place, found - set(said["values"]))


def test_the_record_is_written_again_only_under_a_higher_number():
    record = the_record()
    n = record["contract"]
    for same_or_lower in (n, n - 1):
        with pytest.raises(AssertionError, match="Raise the number, in both homes"):
            written_again(record, dict(record, contract=same_or_lower, view={}))
    assert json.loads(written_again(record, dict(record, contract=n + 1)))["contract"] == n + 1
    assert written_again(None, record) == written_again(dict(record, contract=n - 1), record) == RECORD.read_text(encoding="utf-8")
    # ... and a number raised or lowered without the record is said to be so, whatever else changed.
    assert what_to_do(record, record) is None
    assert what_to_do(record, dict(record, contract=n + 1)).startswith(f"The number is {n + 1}, and review_contract.json was written at {n}. Write it")
    assert COMMAND in what_to_do(record, dict(record, contract=n + 1, view={}))
    assert what_to_do(record, dict(record, contract=n - 1)).startswith("The number only goes up.")


def test_the_rule_is_said_in_the_same_words_beside_the_number_and_where_a_session_reads_it():
    """The comment above CONTRACT, CLAUDE.md section (d) and ADR-013 give the rule in the words of this file's message."""
    for path in (M.REVIEW_APP, B.ROOT / "CLAUDE.md", B.ROOT / "docs" / "adr" / "ADR-013-review-gate.md"):
        words = " ".join(re.sub(r"^\s*(#|>|-) ?", "", line).strip() for line in path.read_text(encoding="utf-8").split("\n"))
        assert RULE in re.sub(r"\s+", " ", words).replace("**", ""), path.name
