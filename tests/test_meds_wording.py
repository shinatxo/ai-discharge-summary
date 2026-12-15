"""W10 PR 3, checklist items 11 and 12: the wording of a fail-safe mark, and the note where
the discharge status and the medicines list disagree.

Ruled by Shina (author/CSO) on 10 Dec 2026, before any code:

  W1  PART A and B, on the medicine line of an entry the 5a fail-safe marked, IN PLACE OF
      "(source not verified — check the notes)":
          (flagged by an automatic check — check the notes)
  W2  PART C, the same entry, in place of "[to be confirmed — source not verified]":
          [to be confirmed — flagged by an automatic check]
  W3  PART A and B, directly under the medicines status line:
          [the line above and the medicines below disagree — confirm]
  W4  PART C, directly under its medicines status line:
          [to be confirmed — the line above and the medicines below disagree]

  R1  W1 / W2 on an entry with a fail-safe block, whatever its reasons; one mark per entry.
  R2  W3 / W4 exactly when the status is none_required or not_documented and at least one
      entry is active: one function, called by every reader.
  R3  every other fixed line is unchanged.
  R4  the review view's reconciliation_check is recomputed from the current 5a content.

The classes, each in one sentence:
  - "marked by the fail-safe" is one predicate (reconcile.failsafe_marked), and every reader
    of it — the A / B line, the C line, B's "Continued unchanged" count and the review
    gate's marks — gives the same answer for the same entry;
  - "the status and the list disagree" is one function
    (reconcile.active_where_none_documented), and every reader of it — 5a's
    reconciliation_check, the A, B and C boxes, the review gate's status rule and the
    review view — gives the same answer for the same status and entries.

Invented fixtures only (tests/review_fixture.py; the entries below are made up).
"""

from __future__ import annotations

import copy
import itertools
import json

import pytest

import review_fixture as F
from test_review import U5A, U5B, confirm_all, gate, post, rows_of, view  # noqa: F401  (gate is a fixture)

import review_render as RR  # noqa: E402  (review_fixture put src/generate on the path)
from pipeline import assemble as AS  # noqa: E402
from pipeline import reconcile as R  # noqa: E402
from pipeline import render as RN  # noqa: E402

W1 = "(flagged by an automatic check — check the notes)"
W2 = "[to be confirmed — flagged by an automatic check]"
W3 = "[the line above and the medicines below disagree — confirm]"
W4 = "[to be confirmed — the line above and the medicines below disagree]"
OLD_AB = "(source not verified — check the notes)"
OLD_C = "[to be confirmed — source not verified]"

NO_LIST = ("none_required", "not_documented")
A1, A2, B = R.FS_PREVIOUS_MISSING, R.FS_NO_DISCHARGE_CITE, R.FS_CITE_NOT_NAMING


# --- invented entries, in 5a's grouped form ---------------------------------------------------

def q(quote, verified=True, lines=("L002",)):
    return {"lines": list(lines), "quote": quote, "verified": verified,
            "reason": None if verified else "quote_not_found"}


def entry(drug="bisoprolol", tag="continued", basis="documented", dose="5mg", frequency="OD",
          previous=None, dh=(), dis=(), conflict=False, i=0):
    bad = [c for c in [*dh, *dis] if not c["verified"]]
    return {"entry_id": f"reconciliation.{i}", "drug": drug, "tag": tag, "basis": basis, "dose": dose,
            "route": None, "frequency": frequency, "previous": previous, "conflict": conflict,
            "dh_cites": list(dh), "discharge_cites": list(dis),
            "citation_status": "citation_unverified" if bad else "verified",
            "reason": bad[0]["reason"] if bad else None, "checks": []}


DH = q("bisoprolol 5mg OD")
DH_BAD = q("bisoprolol 5mg OD", verified=False)
DIS = q("TTO: bisoprolol 5mg OD", lines=("L009",))                 # verified, names the drug
DIS_UP = q("Bisoprolol up to 7.5mg OD.", lines=("L009",))
DIS_GENERIC = q("continue regular medications.", lines=("L009",))   # verified, names no drug
PREV = {"dose": "5mg", "frequency": "OD"}


def failsafe(e):
    """The entry as 5a's fail-safe returns it."""
    (out,), _ = R.apply_failsafe([e])
    return out


def clean(drug="ramipril", tag="continued", i=1, **kw):
    """An entry no fail-safe condition holds for (a change tag is given its previous value)."""
    if tag in R.CHANGE_TAGS:
        kw.setdefault("previous", {"dose": "2.5mg", "frequency": "OD"})
    e = failsafe(entry(drug=drug, tag=tag, i=i, dh=[q(f"{drug} 5mg OD")],
                       dis=[q(f"TTO: {drug} 5mg OD", lines=("L009",))], **kw))
    assert e["failsafe"] is None and e["citation_status"] == "verified"
    return e


def recon(status, entries):
    return {"discharge_status": status, "reconciliation": list(entries)}


# One entry per fail-safe reason, each holding that reason alone.
BY_REASON = {
    A1: entry(tag="increased", dose="7.5mg", dh=[DH], dis=[DIS_UP]),
    A2: entry(tag="increased", basis="inferred_from_dh", dose="7.5mg", previous=PREV, dh=[DH]),
    B: entry(dh=[DH], dis=[DIS_GENERIC]),
}


# --- the wording --------------------------------------------------------------------------------

def test_the_four_strings_are_the_ruling_character_for_character():
    assert AS.FAILSAFE_MARK == W1 and RN.NOTE_FAILSAFE == W2
    assert AS.NOTE_STATUS_DISAGREES == W3 and RN.NOTE_STATUS_DISAGREES == W4
    for text in (W1, W2, W3, W4):
        assert text.count("—") == 1 and "-" not in text and "–" not in text
    # C's notes are addressed to the clinician: bracketed, so PART C cannot be final with one.
    assert all(t.startswith("[") and t.endswith("]") for t in (W2, W3, W4))


def test_r3_every_other_fixed_line_is_what_it_was():
    assert AS.UNVERIFIED_MARK == OLD_AB and RN.NOTE_UNVERIFIED == OLD_C
    assert AS.C_UNVERIFIED_NOTE == ("[Check before handing over: part of this section comes from notes "
                                    "whose source was not verified.]")
    assert AS.NOTE_CONFLICT == "[notes disagree — confirm]"
    assert AS.NOTE_INFERRED == "[inferred from drug history — confirm]"
    assert RN.NOTE_CONFLICT == "[dose to be confirmed — the notes disagree]"
    assert RN.NOTE_INFERRED == "[to be confirmed — in the drug history, not on the discharge list]"
    assert AS.MED_STATUS == {
        "not_documented": "Discharge medicines: not documented in these notes",
        "referenced_not_listed": "Discharge medicines: the notes refer to a separate list — attach it",
        "none_required": "No medicines required on discharge (as documented)"}
    assert RN.STATUS_LINES == {
        "not_documented": "[Medicines: not recorded in these notes — add them before this leaflet is given.]",
        "referenced_not_listed": ("[The notes refer to a separate discharge medicines list — add it before "
                                  "this leaflet is given.]"),
        "none_required": "The notes say no medicines are needed on discharge."}


def test_r3_the_unverified_mark_stays_on_header_fields_contradictions_and_prose():
    outcome, _, _ = F.released(unverified_treatment=True, recon=recon("listed", [clean()]) | _REST)
    a, c = outcome.bundle["part_a"], outcome.bundle["part_c"]
    assert "Treated with an oral antibiotic.\n" + OLD_AB in a and AS.C_UNVERIFIED_NOTE in c
    field = {"status": "documented", "items": [{"fact_id": "x.0", "value": "Informal",
                                                 "citation_status": "citation_unverified"}]}
    assert AS.field_value(field, set()) == "Informal " + OLD_AB
    rows = AS.contradictions({"contradictions": [{"fact_id": "contradictions.0", "value": "Allergy differs",
                                                  "citation_status": "citation_unverified", "cites": []}]}, [])
    assert rows[0]["line"] == "- Allergy differs " + OLD_AB


_REST = {"reconciliation_check": "ok", "dh_lines_unreconciled": [], "counts": {"entries": 1},
         "call": {"attempts": 1}}


# --- R1: W1 and W2 on a fail-safe entry, for each reason -----------------------------------------

@pytest.mark.parametrize("reason", [A1, A2, B])
def test_w1_in_a_and_b_and_w2_in_c_for_each_failsafe_reason(reason):
    e = failsafe(BY_REASON[reason])
    assert e["failsafe"]["reasons"] == [reason] and e["citation_status"] == "citation_unverified"
    a, c = AS.med_line(e), RN.medicine_line(e)
    assert a.endswith(" " + W1) and a.count(W1) == 1 and OLD_AB not in a
    assert c.endswith(" " + W2) and c.count(W2) == 1 and OLD_C not in c
    listed = recon("listed", [e])
    assert AS.meds_box_a(listed) == a and AS.meds_box_b(listed) == a      # B: any doubt is shown
    assert RN.medicines_box(listed) == c


def test_all_three_reasons_together_still_give_one_mark():
    e = failsafe(entry(tag="increased", dh=[DH]))                         # the S15 run 4 shape
    assert e["failsafe"]["reasons"] == [A1, A2, B]
    assert AS.med_line(e) == "- Bisoprolol 5mg OD — INCREASED " + W1
    assert RN.medicine_line(e) == "- Bisoprolol 5mg once a day — dose increased " + W2


@pytest.mark.parametrize("with_key", [True, False])
def test_an_unverified_entry_the_failsafe_did_not_mark_keeps_the_old_marks(with_key):
    # A citation that did not verify, and no fail-safe condition: the discharge quote names the drug.
    e = failsafe(entry(dh=[DH_BAD], dis=[DIS]))
    assert e["failsafe"] is None and e["citation_status"] == "citation_unverified"
    if not with_key:
        del e["failsafe"]                                                 # an entry that never met the fail-safe
    assert AS.med_line(e) == "- Bisoprolol 5mg OD — CONTINUED " + OLD_AB
    assert RN.medicine_line(e) == "- Bisoprolol 5mg once a day — keep taking as before " + OLD_C
    assert W1 not in AS.med_line(e) and W2 not in RN.medicine_line(e)


def test_a_failed_citation_that_the_failsafe_also_marked_gets_the_failsafe_mark_only():
    e = failsafe(entry(dh=[DH_BAD], dis=[DIS_GENERIC]))
    assert e["failsafe"]["reasons"] == [B] and e["reason"] == "quote_not_found"   # the failed citation is still recorded
    assert AS.med_line(e) == "- Bisoprolol 5mg OD — CONTINUED " + W1
    assert RN.medicine_line(e) == "- Bisoprolol 5mg once a day — keep taking as before " + W2
    for line in (AS.med_line(e), RN.medicine_line(e)):
        assert "source not verified" not in line


def test_the_other_notes_stay_in_their_order_before_the_failsafe_mark():
    inferred = failsafe(entry(tag="increased", basis="inferred_from_dh", dose="7.5mg", previous=PREV, dh=[DH]))
    assert AS.med_line(inferred) == ("- Bisoprolol 7.5mg OD — INCREASED (was 5mg OD) "
                                     + AS.NOTE_INFERRED + " " + W1)
    assert RN.medicine_line(inferred) == ("- Bisoprolol 7.5mg once a day — dose increased (was 5mg once a day) "
                                          + RN.NOTE_INFERRED + " " + W2)
    both = failsafe(entry(tag="changed", basis="inferred_from_dh", dose=None, previous=PREV, conflict=True,
                          dh=[DH]))
    assert both["failsafe"]["reasons"] == [A2]
    assert AS.med_line(both) == ("- Bisoprolol OD — CHANGED (was 5mg OD) " + AS.NOTE_CONFLICT + " "
                                 + AS.NOTE_INFERRED + " " + W1)
    assert RN.medicine_line(both) == ("- Bisoprolol once a day — changed (was 5mg once a day) "
                                      + RN.NOTE_CONFLICT + " " + RN.NOTE_INFERRED + " " + W2)


def test_a_failsafe_continued_entry_is_on_its_own_line_in_b_and_not_in_the_continued_count():
    marked = failsafe(BY_REASON[B])
    box = AS.meds_box_b(recon("listed", [marked, clean()]))
    assert box.splitlines() == ["- Bisoprolol 5mg OD — CONTINUED " + W1, AS.B_CONTINUED.format(n=1, s="")]
    assert AS.B_NO_CHANGES not in box


# --- "marked" is one predicate (CSO, 10 Dec 2026, ruling 3) ---------------------------------------

def test_failsafe_marked_is_the_block_being_there_whatever_it_holds():
    assert R.failsafe_marked({"failsafe": {"action": R.FS_MARKED, "reasons": [B], "model": {}}}) is True
    assert R.failsafe_marked({"failsafe": {}}) is True                    # "failsafe is not None" (R1)
    assert R.failsafe_marked({"failsafe": None}) is False and R.failsafe_marked({}) is False
    assert AS.failsafe_marked is R.failsafe_marked and RN.failsafe_marked is R.failsafe_marked
    assert RR.failsafe_marked is R.failsafe_marked


def _block_beside_verified(i=0):
    """Hand-built: a fail-safe block beside citation_status "verified" — a state 5a cannot
    produce (apply_failsafe always sets citation_unverified with the block)."""
    e = clean(drug="bisoprolol", i=i)
    return dict(e, failsafe={"action": R.FS_MARKED, "reasons": [B], "model": {}})


def test_a_block_beside_a_verified_status_still_prints_the_failsafe_mark():
    e = _block_beside_verified()
    assert e["citation_status"] == "verified"
    assert AS.med_line(e) == "- Bisoprolol 5mg OD — CONTINUED " + W1
    assert RN.medicine_line(e) == "- Bisoprolol 5mg once a day — keep taking as before " + W2


def test_a_block_beside_a_verified_status_is_listed_in_b_and_not_counted_as_continued():
    box = AS.meds_box_b(recon("listed", [_block_beside_verified(), clean()]))
    assert box.splitlines() == ["- Bisoprolol 5mg OD — CONTINUED " + W1, AS.B_CONTINUED.format(n=1, s="")]
    alone = AS.meds_box_b(recon("listed", [_block_beside_verified()]))
    assert alone == "- Bisoprolol 5mg OD — CONTINUED " + W1 and AS.B_NO_CHANGES not in alone


def test_a_block_beside_a_verified_status_is_a_mark_for_the_gate():
    assert RR.entry_marks(_block_beside_verified()) == [RR.MARK_UNVERIFIED]
    # the mark is given once where the status is unverified as well
    assert RR.entry_marks(failsafe(BY_REASON[B])) == [RR.MARK_UNVERIFIED]
    assert RR.entry_marks(clean()) == []


def test_the_gate_refuses_5a_while_a_block_beside_a_verified_status_is_unresolved(gate, fake_ddb):
    stored = F.reconciliation()
    stored["reconciliation"] = stored["reconciliation"][:1] + [dict(
        stored["reconciliation"][3], entry_id="reconciliation.1", citation_status="verified", reason=None)]
    assert stored["reconciliation"][1]["failsafe"] is not None
    app, outcome = gate(recon=stored)
    assert "- Paracetamol 1g QDS — CONTINUED " + W1 in outcome.bundle["part_a"]
    v = view(app)
    assert v["units"][U5A]["unresolved"] == [1] and v["units"][U5A]["entries"][1]["marks"] == ["unverified"]
    refused = (409, {"ok": False, "error": "marks_unresolved", "detail": {"entries": [1]}})
    assert post(app, v, U5A, "accept") == refused
    unconfirmed = confirm_all(v)
    unconfirmed["entries"][1]["confirmed"] = False
    assert post(app, v, U5A, "edit", unconfirmed) == refused
    assert not F.rev_rows(fake_ddb)
    # each of the three ways through: confirmed, changed, removed
    for way in ("confirmed", "changed", "removed"):
        fake_ddb.items.clear()
        app, _ = gate(recon=stored)
        v = view(app)
        edit = confirm_all(v)
        if way == "changed":
            edit["entries"][1]["dose"] = "500mg"
        if way == "removed":
            del edit["entries"][1]
        status, v2 = post(app, v, U5A, "edit", edit)
        assert status == 201 and v2["units"][U5A]["unresolved"] == [], way
        assert all(W1 not in v2["units"][d]["text"] and W2 not in v2["units"][d]["text"] for d in RR.DOCS)


# --- correction A: a clinician-touched entry re-renders without the mark ---------------------------

def _lines_naming(text, drug):
    return [line for line in text.split("\n") if drug in line]


@pytest.mark.parametrize("way,line_a,line_c", [
    ("confirmed", "- Paracetamol 1g QDS — CONTINUED", "- Paracetamol 1g four times a day — keep taking as before"),
    ("edited", "- Paracetamol 500mg QDS — CONTINUED", "- Paracetamol 500mg four times a day — keep taking as before"),
])
def test_a_confirmed_or_edited_failsafe_entry_renders_with_no_mark_of_either_kind(gate, fake_ddb, way, line_a, line_c):
    # Only the fail-safe entry and one clean entry, so the line under test is the only marked one.
    stored = F.reconciliation()
    stored["reconciliation"] = [stored["reconciliation"][0], dict(stored["reconciliation"][3],
                                                                   entry_id="reconciliation.1")]
    app, outcome = gate(recon=stored)
    assert _lines_naming(outcome.bundle["part_a"], "Paracetamol") == [line_a.replace("500mg", "1g") + " " + W1]
    assert _lines_naming(outcome.bundle["part_b"], "Paracetamol") == [line_a.replace("500mg", "1g") + " " + W1]
    assert _lines_naming(outcome.bundle["part_c"], "Paracetamol") == [line_c.replace("500mg", "1g") + " " + W2]
    v = view(app)
    edit = confirm_all(v)
    if way == "edited":
        edit["entries"][1]["dose"] = "500mg"
    status, v = post(app, v, U5A, "edit", edit)
    assert status == 201 and v["units"][U5A]["entries"][1]["clinician"] == way
    a, b, c = (v["units"][d]["text"] for d in RR.DOCS)
    assert _lines_naming(a, "Paracetamol") == [line_a]
    assert _lines_naming(c, "Paracetamol") == [line_c]
    # B: the confirmed entry is a clean "continued" now and is counted; the edited one too.
    assert _lines_naming(b, "Paracetamol") == [] and AS.B_CONTINUED.format(n=1, s="") in b
    for text in (a, b, c):
        assert W1 not in text and W2 not in text and "automatic check" not in text
        assert OLD_AB not in text and OLD_C not in text and "source not verified" not in text
    # the stored unit keeps what the fail-safe recorded; the view still says why it was marked
    assert v["units"][U5A]["entries"][1]["failsafe_reasons"] == ["documented_cite_not_naming_drug"]


def test_recon_for_render_passes_no_failsafe_block_for_a_clinician_touched_entry():
    stored = F.reconciliation()
    content = RR.generated_5a(stored)
    for e in content["entries"][1:]:
        e.update(marks=[], clinician="confirmed")
    out = RR.recon_for_render(stored, content)["reconciliation"]
    assert out[0] is stored["reconciliation"][0]
    assert stored["reconciliation"][3]["failsafe"] is not None            # the stored entry is not changed
    assert all(not R.failsafe_marked(e) and e["citation_status"] == "verified" for e in out[1:])


# --- R2: W3 and W4, directly under the status line -------------------------------------------------

@pytest.mark.parametrize("status", NO_LIST)
def test_w3_and_w4_sit_directly_under_the_status_line_before_the_first_medicine(status):
    one = recon(status, [clean(tag="new")])
    want_ab = [AS.MED_STATUS[status], W3, "- Ramipril 5mg OD — NEW"]
    assert AS.meds_box_a(one).split("\n") == want_ab
    assert AS.meds_box_b(one).split("\n") == want_ab
    assert RN.medicines_box(one).split("\n") == [RN.STATUS_LINES[status], W4,
                                                 "- Ramipril 5mg once a day — new medicine"]
    # several entries, the first of them not active: still one note, still in second place
    many = recon(status, [clean("aspirin", "stopped", i=0), clean("ramipril", "continued", i=1),
                          failsafe(BY_REASON[B]) | {"entry_id": "reconciliation.2"}])
    for box, note in ((AS.meds_box_a(many), W3), (AS.meds_box_b(many), W3), (RN.medicines_box(many), W4)):
        lines = box.split("\n")
        assert lines[1] == note and box.count(note) == 1 and len(lines) == 5
        assert all(line.startswith("- ") for line in lines[2:])


@pytest.mark.parametrize("status", NO_LIST)
@pytest.mark.parametrize("tags", [(), ("stopped",), ("withheld",), ("stopped", "withheld", "stopped")])
def test_no_note_when_every_entry_is_stopped_or_withheld_or_there_is_none(status, tags):
    r = recon(status, [clean(f"drug{i}", t, i=i) for i, t in enumerate(tags)])
    for box in (AS.meds_box_a(r), AS.meds_box_b(r)):
        assert box.split("\n")[0] == AS.MED_STATUS[status] and W3 not in box and "disagree" not in box
        assert len(box.split("\n")) == 1 + len(tags)
    c = RN.medicines_box(r)
    assert c.split("\n")[0] == RN.STATUS_LINES[status] and W4 not in c and "disagree" not in c
    assert R.reconciliation_check(status, r["reconciliation"]) == "ok"


@pytest.mark.parametrize("status", ["listed", "referenced_not_listed"])
@pytest.mark.parametrize("tags", [(), ("new",), ("continued", "stopped"), ("increased", "new", "withheld")])
def test_never_a_note_for_listed_or_referenced_not_listed(status, tags):
    r = recon(status, [clean(f"drug{i}", t, i=i) for i, t in enumerate(tags)])
    for box in (AS.meds_box_a(r), AS.meds_box_b(r), RN.medicines_box(r)):
        assert W3 not in box and W4 not in box and "disagree" not in box
    assert R.reconciliation_check(status, r["reconciliation"]) == "ok"


@pytest.mark.parametrize("status", NO_LIST)
@pytest.mark.parametrize("tag", sorted(set(AS.TAG_WORD) - R.NOT_ACTIVE))
def test_every_active_tag_brings_the_note_and_one_active_entry_is_enough(status, tag):
    r = recon(status, [clean("aspirin", "stopped", i=0), clean("ramipril", tag, i=1)])
    assert AS.meds_box_a(r).split("\n")[1] == W3 and AS.meds_box_b(r).split("\n")[1] == W3
    assert RN.medicines_box(r).split("\n")[1] == W4
    assert R.active_where_none_documented(status, r["reconciliation"]) == [1]
    assert R.reconciliation_check(status, r["reconciliation"]) == R.DRUGS_WHERE_NONE_DOCUMENTED


def test_in_the_assembled_documents_the_note_is_under_the_status_line_in_a_b_and_c():
    for status in NO_LIST:
        stored = F.reconciliation(status)
        stored["reconciliation"] = stored["reconciliation"][:1]
        outcome, _, _ = F.released(recon=stored)
        for doc, head, note, first in (
                ("part_a", "MEDICATIONS:\n" + AS.MED_STATUS[status], W3, "- Amoxicillin 500mg TDS — NEW"),
                ("part_b", "MEDICATIONS:\n" + AS.MED_STATUS[status], W3, "- Amoxicillin 500mg TDS — NEW"),
                ("part_c", "Your medicines\n" + RN.STATUS_LINES[status], W4,
                 "- Amoxicillin 500mg three times a day — new medicine")):
            text = outcome.bundle[doc]
            assert f"{head}\n{note}\n{first}\n" in text and text.count(note) == 1, (status, doc)
        assert outcome.bundle["gate"] == {"status": "clean", "ok": True}     # still released (ADR-012)


# --- R2 and R4: one function, and 5a's own value unchanged ------------------------------------------

def _old_check(status, entries):
    """5a's expression at the base (fc944a9, reconcile.py), written out."""
    return ("ok" if status not in ("none_required", "not_documented")
            or all(e["tag"] in R.NOT_ACTIVE for e in entries) else "drugs_where_none_documented")


def test_5as_reconciliation_check_is_the_base_expression_on_every_status_and_every_list():
    tags = sorted(AS.TAG_WORD)
    seen = set()
    for status in AS.MED_STATUSES + ("some_other_word",):
        for n in range(4):
            for combo in itertools.product(tags, repeat=n):
                entries = [{"tag": t} for t in combo]
                got = R.reconciliation_check(status, entries)
                assert got == _old_check(status, entries), (status, combo)
                assert (got != "ok") is bool(R.active_where_none_documented(status, entries))
                seen.add((status, got))
    assert ("none_required", "drugs_where_none_documented") in seen and ("none_required", "ok") in seen
    assert ("listed", "drugs_where_none_documented") not in seen
    assert ("referenced_not_listed", "drugs_where_none_documented") not in seen


def test_the_function_returns_the_positions_of_the_active_entries():
    entries = [{"tag": t} for t in ("stopped", "new", "withheld", "continued")]
    assert R.active_where_none_documented("none_required", entries) == [1, 3]
    assert R.active_where_none_documented("not_documented", entries) == [1, 3]
    assert R.active_where_none_documented("listed", entries) == []
    assert R.active_where_none_documented("referenced_not_listed", entries) == []
    assert R.active_where_none_documented("none_required", []) == []
    assert R.active_where_none_documented("none_required", [{}]) == [0]     # no tag is not "stopped": noted


def test_every_reader_holds_the_same_function():
    f = R.active_where_none_documented
    assert AS.active_where_none_documented is f and RN.active_where_none_documented is f
    assert RR.active_where_none_documented is f


@pytest.mark.parametrize("answer", [[], [0]])
def test_each_reader_shows_what_the_function_says_not_a_rule_of_its_own(monkeypatch, answer):
    """The function is replaced by one that gives a fixed answer whatever it is asked. A
    reader with its own copy of the rule would not follow it."""
    calls = []

    def fixed(status, entries):
        calls.append(status)
        return list(answer)

    for module in (R, AS, RN, RR):
        monkeypatch.setattr(module, "active_where_none_documented", fixed)
    # asked about a list that DOES disagree when the answer is "no", and one that does not when "yes"
    status = "none_required" if not answer else "referenced_not_listed"
    r = recon(status, [clean(tag="new")])
    said = bool(answer)
    assert (R.reconciliation_check(status, r["reconciliation"]) != "ok") is said        # 5a
    assert (W3 in AS.meds_box_a(r)) is said                                             # 8a, A
    assert (W3 in AS.meds_box_b(r)) is said                                             # 8a, B
    assert (W4 in RN.medicines_box(r)) is said                                          # C
    content = {"discharge_status": status, "entries": [{"tag": "new", "marks": []}]}
    conflict = RR.status_conflict(content)                                              # the review rule
    assert conflict == ({"reason": RR.REASON_ACTIVE, "entries": [0]} if said else None)
    assert len(calls) == 5


def test_the_review_views_check_follows_the_function_too(gate, monkeypatch):
    stored = F.reconciliation("none_required")
    stored["reconciliation"] = stored["reconciliation"][:1]
    app, _ = gate(recon=stored)
    assert view(app)["units"][U5A]["reconciliation_check"] == "drugs_where_none_documented"
    monkeypatch.setattr(R, "active_where_none_documented", lambda status, entries: [])
    assert view(app)["units"][U5A]["reconciliation_check"] == "ok"


# --- R4: the review view never serves a stored value ------------------------------------------------

@pytest.mark.parametrize("status,stored_word,want", [
    ("none_required", "ok", "drugs_where_none_documented"),
    ("not_documented", "ok", "drugs_where_none_documented"),
    ("listed", "drugs_where_none_documented", "ok"),
    ("referenced_not_listed", "drugs_where_none_documented", "ok"),
])
def test_the_views_check_is_computed_from_the_content_not_read_from_the_stored_unit(gate, status, stored_word, want):
    stored = F.reconciliation(status)
    stored["reconciliation"] = stored["reconciliation"][:1]           # one clean, active entry
    stored["reconciliation_check"] = stored_word                      # a stored value that is wrong for this list
    app, outcome = gate(recon=stored)
    assert outcome.stored["units"]["reconciliation"]["reconciliation_check"] == stored_word
    assert view(app)["units"][U5A]["reconciliation_check"] == want


def test_after_a_5a_edit_the_view_describes_the_list_as_it_is_now(gate, fake_ddb):
    stored = F.reconciliation("none_required")
    stored["reconciliation"] = stored["reconciliation"][:1]
    app, outcome = gate(recon=stored)
    v = view(app)
    assert v["units"][U5A]["reconciliation_check"] == "drugs_where_none_documented"
    assert W3 in v["units"]["part_a"]["text"] and W4 in v["units"]["part_c"]["text"]
    status, v2 = post(app, v, U5A, "edit", dict(confirm_all(v), discharge_status="listed"))
    assert status == 201 and v2["units"][U5A]["edited"] is True
    assert v2["units"][U5A]["reconciliation_check"] == "ok"
    assert view(app)["units"][U5A]["reconciliation_check"] == "ok"    # and on the next read
    # the stored unit is what 5a returned: it is not rewritten, and the view does not read it
    units = json.loads(F.res_row(fake_ddb)["units_json"]["S"])
    assert units["reconciliation"]["reconciliation_check"] == "drugs_where_none_documented"
    for doc in RR.DOCS:
        assert W3 not in v2["units"][doc]["text"] and W4 not in v2["units"][doc]["text"]


def test_an_edit_that_makes_the_list_disagree_is_refused_so_no_edited_view_can_carry_the_note(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    assert v["units"][U5A]["reconciliation_check"] == "ok"
    for status in NO_LIST:
        code, body = post(app, v, U5A, "edit", dict(confirm_all(v), discharge_status=status))
        assert (code, body["error"], body["detail"]["reason"]) == (409, "status_contradicts_entries",
                                                                    RR.REASON_ACTIVE)
    assert not F.rev_rows(fake_ddb) and view(app)["units"][U5A]["reconciliation_check"] == "ok"


# --- the review function: the note is in a required block, and the re-render is byte for byte --------

@pytest.mark.parametrize("status", NO_LIST)
def test_the_unedited_rerender_is_the_released_documents_with_the_notes_in_them(gate, status):
    stored = F.reconciliation(status)
    stored["reconciliation"] = [stored["reconciliation"][0], dict(stored["reconciliation"][3],
                                                                   entry_id="reconciliation.1")]
    app, outcome = gate(recon=stored)
    v = view(app)                                                      # 200: generated() found no mismatch
    for doc in RR.DOCS:
        assert v["units"][doc]["text"] == outcome.bundle[doc]
        assert v["units"][doc]["sha256"] == outcome.bundle["hashes"][doc]
    a, b, c = (outcome.bundle[d] for d in RR.DOCS)
    assert W3 in a and W3 in b and W4 in c and W1 in a and W1 in b and W2 in c
    s = outcome.stored
    out = RR.generated({d: outcome.bundle[d] for d in RR.DOCS}, outcome.bundle["hashes"],
                       s["units"], s["templates"], s["generated_on"])
    assert all(out[d] == outcome.bundle[d] for d in RR.DOCS)
    # the 5a block the view points at in PART A holds the status line, the note and both entries
    block = v["units"]["part_a"]["blocks"][U5A]
    assert a.split("\n")[block["start_line"]:block["end_line"]] == [
        "MEDICATIONS:", AS.MED_STATUS[status], W3, "- Amoxicillin 500mg TDS — NEW",
        "- Paracetamol 1g QDS — CONTINUED " + W1]


@pytest.mark.parametrize("doc,note", [("part_a", W3), ("part_b", W3), ("part_c", W4)])
def test_the_note_is_inside_the_required_medicines_block_of_each_document(doc, note):
    stored = F.reconciliation("none_required")
    stored["reconciliation"] = stored["reconciliation"][:1]
    outcome, _, _ = F.released(recon=stored)
    s = outcome.stored
    inputs, step7 = RR.inputs_from(s["units"], s["templates"], s["generated_on"])
    rendered = RR.render(copy.deepcopy(inputs), copy.deepcopy(step7))
    meds = [b for b in rendered["required"][doc] if b["block"] == RR.BLOCK_MEDS]
    assert len(meds) == 1 and note in meds[0]["lines"]
    text = rendered["c_body"] if doc == "part_c" else rendered[doc]
    assert text.count(note + "\n") == 1
    with pytest.raises(RR.ReviewError) as refused:                     # a hand edit cannot take the note out
        RR.final_document(doc, rendered, text.replace(note + "\n", ""))
    at = next(i for i, b in enumerate(rendered["required"][doc]) if b["block"] == RR.BLOCK_MEDS)      # W10 PR B2
    assert (refused.value.code, refused.value.detail) == ("required_block_missing", {"block": "medications", "at": at})


@pytest.mark.parametrize("status", NO_LIST)
def test_5a_cannot_be_decided_while_the_note_shows_so_no_open_document_carries_it(gate, fake_ddb, status):
    stored = F.reconciliation(status)
    stored["reconciliation"] = stored["reconciliation"][:1]
    app, _ = gate(recon=stored)
    v = view(app)
    assert W3 in v["units"]["part_a"]["text"] and W3 in v["units"]["part_b"]["text"]
    assert W4 in v["units"]["part_c"]["text"] and v["documents_open"] is False
    refused = (409, {"ok": False, "error": "status_contradicts_entries",
                     "detail": {"reason": "active_entry_under_no_list", "entries": [0]}})
    assert post(app, v, U5A, "accept") == refused
    assert post(app, v, U5A, "edit", confirm_all(v)) == refused
    assert post(app, v, "part_a", "accept")[1]["error"] == "unit_order"
    assert not F.rev_rows(fake_ddb)
    # the two ways through: say there is a list, or stop the medicine
    stopped = confirm_all(v)
    stopped["entries"][0]["tag"] = "stopped"
    for edit in (dict(confirm_all(v), discharge_status="listed"), stopped):
        fake_ddb.items.clear()
        app, _ = gate(recon=stored)
        v = view(app)
        code, v2 = post(app, v, U5A, "edit", edit)
        assert code == 201
        code, v2 = post(app, v2, U5B, "accept")
        assert code == 201 and v2["documents_open"] is True
        for doc in RR.DOCS:
            assert W3 not in v2["units"][doc]["text"] and W4 not in v2["units"][doc]["text"]
