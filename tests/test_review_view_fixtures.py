"""The SPA's fixture file is what the review function returns today (W10 PR 2).

`ui-spa/src/test/fixtures/review-views.json` is built by `tests/build_review_views.py` from
the real review function. This test builds it again and requires the committed file back,
byte for byte, so the SPA's tests cannot pass on a view the API no longer returns.

    REVIEW_FIXTURES_WRITE=1 python -m pytest -p no:cacheprovider -q tests/test_review_view_fixtures.py

writes the file (after a deliberate change to the review API).
"""

from __future__ import annotations

import hashlib
import json
import os

import build_review_views as B
import review_fixture as F

import review_render as RR  # noqa: E402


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
