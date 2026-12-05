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
    # No fixture carries the invented user's sub, and the notes are the invented ones.
    assert F.USER not in B.OUT.read_text(encoding="utf-8")
    assert all("zyxoprine" in i["notes"] for i in data["inputs"].values() if "DH:" in i["notes"])


def test_the_strip_list_is_pythons_and_differs_from_javascripts_trim_as_recorded():
    data = json.loads(B.OUT.read_text(encoding="utf-8"))
    cps = data["strip_code_points"]
    assert cps == [c for c in range(0x110000) if chr(c).isspace()] and len(cps) == 29
    assert {0x1C, 0x1D, 0x1E, 0x1F, 0x85} <= set(cps) and 0xFEFF not in cps
