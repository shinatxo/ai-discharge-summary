"""The review function (src/generate/review_app.py) — W10, ADR-013.

Every fixture is invented (tests/review_fixture.py). The generation under review is made
by the real orchestrator, the real 8a / 8b and the worker's own ResultsTable and audit
writers, so the rows the review function reads are the rows a real run leaves.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re

import pytest
from botocore.exceptions import ClientError

import review_fixture as F
from conftest import http_api_event

import review_record as REC  # noqa: E402  (review_fixture put src/generate on the path)
import review_render as RR  # noqa: E402
from pipeline import assemble as AS  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402

U5A, U5B = RR.UNIT_5A, RR.UNIT_5B
HEX64 = re.compile(r"[0-9a-f]{64}")


# --- helpers ----------------------------------------------------------------------------------

@pytest.fixture
def gate(load_dispatcher, load_worker, load_review, fake_ddb):
    """A completed, invented generation and the review function loaded against it."""
    def _make(**kw):
        outcome, notes, _trace = F.released(**kw)
        dispatcher = load_dispatcher()
        worker = load_worker()
        F.seed(fake_ddb, dispatcher, worker, outcome, notes)
        return load_review(), outcome
    return _make


def call(app, method, body=None, *, user=F.USER, job=F.JOB):
    evt = http_api_event(user, body=body, method=method, path=f"/generations/{job}/review",
                         path_params={"id": job})
    resp = app.lambda_handler(evt, None)
    return resp["statusCode"], json.loads(resp["body"]), resp


def view(app, **kw):
    status, body, _ = call(app, "GET", **kw)
    assert status == 200, body
    return body


def post(app, v, unit, action, edit=None, **over):
    body = {"unit": unit, "action": action, "review_rev": v["review_rev"],
            "base_sha256": v["units"][unit]["sha256"]}
    if edit is not None:
        body["edit"] = edit
    body.update(over)
    status, out, _ = call(app, "POST", body)
    return status, out


def rows_of(v):
    """The 5a entries of a view as an edit payload's rows, every one confirmed."""
    return [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], confirmed=True)
            for e in v["units"][U5A]["entries"]]


def confirm_all(v):
    return {"discharge_status": v["units"][U5A]["discharge_status"], "entries": rows_of(v)}


def through_steps(app):
    v = view(app)
    status, v = post(app, v, U5A, "edit", confirm_all(v))
    assert status == 201, v
    status, v = post(app, v, U5B, "accept")
    assert status == 201, v
    return v


def finalise(app, actions=("accept", "accept", "accept")):
    v = through_steps(app)
    for doc, action in zip(RR.DOCS, actions):
        status, v = post(app, v, doc, action)
        assert status == 201, v
    return v


def snapshot(fake_ddb):
    return copy.deepcopy(fake_ddb.items)


def review_ops(fake_ddb):
    """Every transaction operation the review function sent (the seeding never transacts)."""
    return [op for tx in fake_ddb.transact_calls for op in tx]


def rev(fake_ddb, unit, seq):
    return F.rev_rows(fake_ddb)[f"REV#{F.JOB}#{unit}#{seq:02d}"]


def changed(fake_ddb, unit, seq):
    return json.loads(rev(fake_ddb, unit, seq)["rev_changed"]["S"])


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the view -----------------------------------------------------------------------------------

def test_get_returns_the_released_documents_the_two_step_units_and_no_decisions(gate, fake_ddb):
    app, outcome = gate()
    status, v, resp = call(app, "GET")
    assert status == 200 and v["ok"] is True and v["review_rev"] == 0
    assert set(v["units"]) == set(RR.UNITS)
    for doc in RR.DOCS:
        d = v["units"][doc]
        assert d["text"] == outcome.bundle[doc] and d["sha256"] == outcome.bundle["hashes"][doc]
        assert d["state"] is None and d["final_text"] is None and d["can_release"] is False
    assert v["finalised"] is False and v["documents_open"] is False
    # the two step units sit inside PART A, at the lines the view names
    a_lines = v["units"]["part_a"]["text"].split("\n")
    meds = v["units"]["part_a"]["blocks"][U5A]
    advice = v["units"]["part_a"]["blocks"][U5B]
    assert a_lines[meds["start_line"]] == "MEDICATIONS:" and meds["end_line"] - meds["start_line"] == 5
    assert a_lines[advice["start_line"]:advice["end_line"]] == ["SAFETY NET:", SN.ADULT_LINE]
    entries = v["units"][U5A]["entries"]
    assert [e["drug"] for e in entries] == ["amoxicillin", "ramipril", F.SENTINEL_DRUG, "paracetamol"]
    assert [e["marks"] for e in entries] == [[], ["notes_disagree"], ["inferred"], ["unverified"]]
    assert v["units"][U5A]["unresolved"] == [1, 2, 3]
    assert entries[3]["failsafe_reasons"] == ["documented_cite_not_naming_drug"]
    assert v["units"][U5B]["pinned_line"] == SN.ADULT_LINE and v["units"][U5B]["advice_text"] == ""
    assert v["units"]["part_c"]["banner"].startswith("[DRAFT FOR CLINICIAN REVIEW")
    assert v["expires_at"] == int(F.res_row(fake_ddb)["ttl"]["N"])


def test_a_get_writes_nothing(gate, fake_ddb):
    app, _ = gate()
    before = snapshot(fake_ddb)
    view(app)
    assert fake_ddb.items == before and not fake_ddb.transact_calls


def test_every_response_says_no_store(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    responses = [
        call(app, "GET")[2],                                            # 200
        call(app, "GET", user=F.OTHER_USER)[2],                          # 404
        call(app, "POST", {"unit": U5A})[2],                             # 400
        call(app, "POST", {"unit": "part_a", "action": "accept", "review_rev": 0,
                           "base_sha256": v["units"]["part_a"]["sha256"]})[2],     # 409
        call(app, "POST", {"unit": U5B, "action": "accept", "review_rev": 0,
                           "base_sha256": v["units"][U5B]["sha256"]})[2],          # 201
        call(app, "PUT")[2],                                             # 405
    ]
    F.res_row(fake_ddb)["ttl"] = {"N": "1"}
    responses.append(call(app, "GET")[2])                                # 410
    assert [r["statusCode"] for r in responses] == [200, 404, 400, 409, 201, 405, 410]
    for r in responses:
        assert r["headers"]["cache-control"] == "no-store"


# --- owner ---------------------------------------------------------------------------------------

def test_another_users_generation_answers_404_with_the_status_endpoints_body(gate, fake_ddb, load_status):
    app, _ = gate()
    v = view(app)
    before = snapshot(fake_ddb)
    status_get, body_get, _ = call(app, "GET", user=F.OTHER_USER)
    status_post, body_post, _ = call(app, "POST", {"unit": U5B, "action": "accept", "review_rev": 0,
                                                   "base_sha256": v["units"][U5B]["sha256"]},
                                     user=F.OTHER_USER)
    status_app = load_status()
    evt = http_api_event(F.OTHER_USER, method="GET", path=f"/generations/{F.JOB}", path_params={"id": F.JOB})
    status_body = json.loads(status_app.lambda_handler(evt, None)["body"])
    assert status_get == status_post == 404
    assert body_get == body_post == status_body
    assert fake_ddb.items == before and not fake_ddb.transact_calls


@pytest.mark.parametrize("job", ["01HZZZBBBBBBBBBBBBBBBBBBBB", "not-a-ulid", "", "../x"])
def test_an_unknown_or_malformed_id_is_404(gate, job):
    app, _ = gate()
    status, body, _ = call(app, "GET", job=job)
    assert status == 404 and body["error"] == "not_found"


def test_no_verified_sub_is_401(gate):
    app, _ = gate()
    evt = http_api_event("", method="GET", path="/x", path_params={"id": F.JOB})
    assert app.lambda_handler(evt, None)["statusCode"] == 401
    assert app.lambda_handler({"pathParameters": {"id": F.JOB}}, None)["statusCode"] == 401


def test_the_body_cannot_name_a_user(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    status, body = post(app, v, U5B, "accept", user_sub=F.OTHER_USER)
    assert status == 400 and body["error"] == "bad_request"
    assert not F.rev_rows(fake_ddb) and not F.rev_rows(fake_ddb, user=F.OTHER_USER)


def test_only_dynamodb_and_only_the_two_tables_are_touched(gate, fake_ddb):
    app, _ = gate()
    finalise(app)
    assert {op["Update"]["TableName"] for op in review_ops(fake_ddb)} == {F.AUDIT, F.RESULTS}
    assert all(set(op) == {"Update"} for op in review_ops(fake_ddb))       # never a Put or a Delete
    assert {k[0] for k in fake_ddb.items} == {F.AUDIT, F.RESULTS}          # no trace table
    assert not hasattr(app, "trace_store") and not hasattr(app, "orchestrate")


# --- expiry and the ResultsTable condition (correction B) ----------------------------------------

def test_a_generation_that_is_not_complete_is_refused(gate, fake_ddb):
    app, _ = gate()
    F.gen_row(fake_ddb)["status"] = {"S": "pending"}
    assert call(app, "GET")[:2] == (409, {"ok": False, "error": "not_complete"})


@pytest.mark.parametrize("ttl", [{"N": "1"}, {"S": "tomorrow"}, {"N": "soon"}, None],
                         ids=["past", "wrong_type", "not_an_integer", "missing"])
def test_an_expired_row_or_a_row_with_no_usable_ttl_is_refused(gate, fake_ddb, ttl):
    app, _ = gate()
    v = view(app)
    if ttl is None:
        del F.res_row(fake_ddb)["ttl"]
    else:
        F.res_row(fake_ddb)["ttl"] = ttl
    before = snapshot(fake_ddb)
    assert call(app, "GET")[:2] == (410, {"ok": False, "error": "outputs_unavailable"})
    assert post(app, v, U5B, "accept") == (410, {"ok": False, "error": "outputs_unavailable"})
    assert fake_ddb.items == before


def test_a_missing_results_row_is_410(gate, fake_ddb):
    app, _ = gate()
    del fake_ddb.items[(F.RESULTS, f"USER#{F.USER}", f"RES#{F.JOB}")]
    assert call(app, "GET")[:2] == (410, {"ok": False, "error": "outputs_unavailable"})


def test_every_results_update_requires_an_existing_item_and_no_write_names_ttl(gate, fake_ddb):
    """CSO ruling 1 (4 Dec 2026): ttl is checked when the row is read and is never named in
    a write, so it can stay off the role's whitelist. attribute_exists(PK) is what stops
    UpdateItem creating an item."""
    app, _ = gate()
    finalise(app)
    res_ops = [op["Update"] for op in review_ops(fake_ddb) if op["Update"]["TableName"] == F.RESULTS]
    assert len(res_ops) == 5
    for n, op in enumerate(res_ops):
        lock = "attribute_not_exists(review_rev)" if n == 0 else "review_rev = :expected"
        assert op["ConditionExpression"] == f"attribute_exists(PK) AND {lock}"
        assert op["UpdateExpression"] == "SET review_json = :j, review_rev = :n"
        assert "ExpressionAttributeNames" not in op
        assert set(op["ExpressionAttributeValues"]) == ({":j", ":n"} if n == 0 else {":j", ":n", ":expected"})
    for op in review_ops(fake_ddb):                       # every table, every expression
        u = op["Update"]
        assert not re.search(r"ttl", u["UpdateExpression"] + " " + (u.get("ConditionExpression") or ""), re.I)
        assert "ttl" not in (u.get("ExpressionAttributeNames") or {}).values()


def _before_the_write(fake_ddb, monkeypatch, change):
    """Let the read succeed, then change the table just before the transaction lands."""
    real = fake_ddb.transact_write_items

    def racing(*, TransactItems):
        change()
        return real(TransactItems=TransactItems)
    monkeypatch.setattr(fake_ddb, "transact_write_items", racing)


def test_a_row_deleted_between_the_read_and_the_write_is_not_recreated(gate, fake_ddb, monkeypatch):
    """UpdateItem is an upsert: without attribute_exists(PK) this write would create a
    RES# item holding the review state and NO ttl, kept for ever."""
    app, _ = gate()
    v = view(app)
    key = (F.RESULTS, f"USER#{F.USER}", f"RES#{F.JOB}")
    _before_the_write(fake_ddb, monkeypatch, lambda: fake_ddb.items.pop(key))
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "stale"})
    assert key not in fake_ddb.items and not F.rev_rows(fake_ddb)


def test_a_write_on_a_row_expired_since_the_read_leaves_ttl_alone_and_the_row_stays_refused(
        gate, fake_ddb, monkeypatch, load_status):
    """The cost ruling 1 accepts: no write names ttl, so a decision can land on a row that
    expired between the read and the write. The row keeps its ttl (DynamoDB TTL deletes
    it) and is refused on every later read, here and at the status endpoint."""
    app, _ = gate()
    v = view(app)
    expired = {"N": "1700000000"}            # a past time no write could produce by chance
    _before_the_write(fake_ddb, monkeypatch, lambda: F.res_row(fake_ddb).update(ttl=dict(expired)))
    status, _body = post(app, v, U5B, "accept")
    assert status == 201 and "review_json" in F.res_row(fake_ddb)
    assert F.res_row(fake_ddb)["ttl"] == expired                     # unchanged by the write
    gone = (410, {"ok": False, "error": "outputs_unavailable"})
    assert call(app, "GET")[:2] == gone
    assert post(app, v, U5A, "edit", confirm_all(v), review_rev=1) == gone
    assert len(F.rev_rows(fake_ddb)) == 1 and F.res_row(fake_ddb)["ttl"] == expired
    evt = http_api_event(F.USER, method="GET", path=f"/generations/{F.JOB}", path_params={"id": F.JOB})
    served = json.loads(load_status().lambda_handler(evt, None)["body"])
    assert served["status"] == "expired" and "outputs" not in served


def test_the_review_function_never_sets_ttl_and_never_changes_the_workers_attributes(gate, fake_ddb):
    app, _ = gate()
    before = copy.deepcopy(F.res_row(fake_ddb))
    finalise(app)
    after = F.res_row(fake_ddb)
    assert set(after) - set(before) == {"review_json", "review_rev"}
    assert {k: after[k] for k in before} == before                      # ttl and the documents untouched
    for op in review_ops(fake_ddb):
        assert "ttl" not in re.findall(r"[#\w]+(?= =)", op["Update"]["UpdateExpression"])
        assert "ttl" not in (op["Update"].get("ExpressionAttributeNames") or {}).values()
    assert all("ttl" not in item for item in F.rev_rows(fake_ddb).values())


# --- 5a: marks, edits, the recorded action -------------------------------------------------------

def test_5a_cannot_be_accepted_while_an_entry_is_marked(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    status, body = post(app, v, U5A, "accept")
    assert (status, body["error"], body["detail"]) == (409, "marks_unresolved", {"entries": [1, 2, 3]})
    assert not F.rev_rows(fake_ddb) and "review_json" not in F.res_row(fake_ddb)


@pytest.mark.parametrize("left", [1, 2, 3])
def test_an_edit_that_leaves_one_marked_entry_unconfirmed_is_refused(gate, fake_ddb, left):
    app, _ = gate()
    v = view(app)
    edit = confirm_all(v)
    del edit["entries"][left]["confirmed"]
    status, body = post(app, v, U5A, "edit", edit)
    assert (status, body["error"], body["detail"]) == (409, "marks_unresolved", {"entries": [left]})
    assert not F.rev_rows(fake_ddb)


def test_confirming_every_marked_entry_is_recorded_as_edited_and_clears_the_marks(gate, fake_ddb):
    app, outcome = gate()
    v0 = view(app)
    status, v = post(app, v0, U5A, "edit", confirm_all(v0))
    assert status == 201 and v["review_rev"] == 1
    assert v["units"][U5A]["state"] == {"action": "edited", "seq": 1}
    assert v["units"][U5A]["unresolved"] == [] and v["units"][U5A]["edited"] is True
    assert [e["clinician"] for e in v["units"][U5A]["entries"]] == [None, "confirmed", "confirmed", "confirmed"]
    item = rev(fake_ddb, U5A, 1)
    assert item["rev_action"] == {"S": "edited"}
    assert item["rev_generated_sha256"] == {"S": v0["units"][U5A]["sha256"]}
    assert item["rev_final_sha256"] == {"S": v["units"][U5A]["sha256"]}
    assert item["rev_generated_sha256"] != item["rev_final_sha256"]
    assert changed(fake_ddb, U5A, 1) == {
        "kind": "reconciliation", "entries_before": 4, "entries_after": 4, "edited": [], "added": 0,
        "removed": [], "confirmed": [1, 2, 3], "status_changed": False}
    # the marks are gone from all three documents, by code
    for doc in RR.DOCS:
        text = v["units"][doc]["text"]
        assert text != outcome.bundle[doc]
        for mark in (AS.NOTE_CONFLICT, AS.NOTE_INFERRED, AS.UNVERIFIED_MARK, "to be confirmed"):
            assert mark not in text
    assert "- Ramipril 2.5mg OD — DECREASED (was 5mg)\n" in v["units"]["part_a"]["text"]
    assert "Continued unchanged: 2 medicines" in v["units"]["part_b"]["text"]


def test_a_5a_edit_changes_adds_and_removes_and_propagates_to_a_b_and_c(gate, fake_ddb):
    app, _ = gate()
    v0 = view(app)
    rows = rows_of(v0)
    rows[0]["dose"] = "250mg"                                   # edit a clean entry
    del rows[3]                                                 # remove a marked entry
    rows.append({"entry_id": None, "drug": F.SENTINEL_EDIT, "tag": "new", "dose": "40mg",
                 "frequency": "OD"})                            # add one
    status, v = post(app, v0, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    assert status == 201, v
    assert changed(fake_ddb, U5A, 1) == {
        "kind": "reconciliation", "entries_before": 4, "entries_after": 4,
        "edited": [{"entry": 0, "fields": ["dose"]}], "added": 1, "removed": [3], "confirmed": [1, 2],
        "status_changed": False}
    a, b, c = (v["units"][d]["text"] for d in RR.DOCS)
    assert "- Amoxicillin 250mg TDS — NEW" in a and "- Quvalimab 40mg OD — NEW" in a and "Paracetamol" not in a
    assert "- Amoxicillin 250mg TDS — NEW" in b and "- Quvalimab 40mg OD — NEW" in b
    assert "- Amoxicillin 250mg three times a day — new medicine" in c and "Paracetamol" not in c
    assert "- Quvalimab 40mg once a day — new medicine" in c


def test_no_mark_and_no_change_is_accepted_unchanged_by_accept_or_by_an_identical_edit(gate, fake_ddb):
    recon = F.reconciliation()
    recon["reconciliation"] = recon["reconciliation"][:1]         # one clean entry, no mark
    app, outcome = gate(recon=recon)
    v = view(app)
    status, v = post(app, v, U5A, "accept")
    assert status == 201 and v["units"][U5A]["state"] == {"action": "accepted_unchanged", "seq": 1}
    status, v = post(app, v, U5A, "edit", confirm_all(v))          # the same content, sent as an edit
    assert status == 201 and v["units"][U5A]["state"] == {"action": "accepted_unchanged", "seq": 2}
    for seq in (1, 2):
        item = rev(fake_ddb, U5A, seq)
        assert item["rev_action"] == {"S": "accepted_unchanged"}
        assert item["rev_generated_sha256"] == item["rev_final_sha256"]
    assert v["units"][U5A]["edited"] is False
    assert all(v["units"][d]["text"] == outcome.bundle[d] for d in RR.DOCS)


def test_a_changed_discharge_status_is_recorded_and_rendered(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    edit = confirm_all(v)
    edit["discharge_status"] = "referenced_not_listed"
    status, v = post(app, v, U5A, "edit", edit)
    assert status == 201 and changed(fake_ddb, U5A, 1)["status_changed"] is True
    assert AS.MED_STATUS["referenced_not_listed"] in v["units"]["part_a"]["text"]
    assert v["units"][U5A]["discharge_status"] == "referenced_not_listed"
    # recorded by the fixed name only: neither the old nor the new status is in the audit item
    raw = json.dumps(rev(fake_ddb, U5A, 1))
    assert "referenced_not_listed" not in raw and '"listed"' not in raw
    assert "status_changed" in REC.CHANGED_KEYS
    # and a change of status alone is an edit, with nothing else recorded as changed
    status, v = post(app, v, U5A, "edit", dict(confirm_all(v), discharge_status="none_required"))
    assert status == 201 and v["units"][U5A]["state"] == {"action": "edited", "seq": 2}
    assert changed(fake_ddb, U5A, 2) == {
        "kind": "reconciliation", "entries_before": 4, "entries_after": 4, "edited": [], "added": 0,
        "removed": [], "confirmed": [1, 2, 3], "status_changed": True}
    assert AS.MED_STATUS["none_required"] in v["units"]["part_a"]["text"]


def _bad_edits():
    def rows(change):
        def build(v):
            e = confirm_all(v)
            change(e)
            return e
        return build
    return {
        "tag": (rows(lambda e: e["entries"][0].update(tag="doubled")), {"entry": 0, "field": "tag"}),
        "empty_drug": (rows(lambda e: e["entries"][1].update(drug="  ")), {"entry": 1, "field": "drug"}),
        "bracket": (rows(lambda e: e["entries"][0].update(dose="5mg [check]")), {"entry": 0, "field": "dose"}),
        "brace": (rows(lambda e: e["entries"][0].update(route="{{SAFETY_NET}}")), {"entry": 0, "field": "route"}),
        "newline": (rows(lambda e: e["entries"][2].update(frequency="OD\nBD")), {"entry": 2, "field": "frequency"}),
        "too_long": (rows(lambda e: e["entries"][0].update(drug="x" * 121)), {"entry": 0, "field": "drug"}),
        "not_text": (rows(lambda e: e["entries"][0].update(dose=5)), {"entry": 0, "field": "dose"}),
        "unknown_id": (rows(lambda e: e["entries"][0].update(entry_id="reconciliation.9")),
                       {"entry": 0, "field": "entry_id"}),
        "duplicate_id": (rows(lambda e: e["entries"][1].update(entry_id="reconciliation.0")),
                         {"entry": 1, "field": "entry_id"}),
        "extra_key": (rows(lambda e: e["entries"][0].update(note="free text")), {"entry": 0, "field": "entry"}),
        "status": (rows(lambda e: e.update(discharge_status="some")), {"field": "discharge_status"}),
        "entries_not_a_list": (rows(lambda e: e.update(entries="all")), {"field": "entries"}),
        "too_many": (rows(lambda e: e.update(entries=e["entries"] * 16)), {"field": "entries"}),
        "extra_top_key": (rows(lambda e: e.update(changed={"kind": "x"})), {"field": "edit"}),
        "not_an_object": (lambda v: ["amoxicillin"], {"field": "edit"}),
    }


@pytest.mark.parametrize("name", sorted(_bad_edits()))
def test_an_invalid_5a_edit_is_refused_with_a_field_name_and_writes_nothing(gate, fake_ddb, name):
    build, detail = _bad_edits()[name]
    app, _ = gate()
    v = view(app)
    before = snapshot(fake_ddb)
    status, body = post(app, v, U5A, "edit", build(v))
    assert (status, body["error"], body["detail"]) == (422, "edit_invalid", detail)
    assert fake_ddb.items == before


# --- 5b: the advice ------------------------------------------------------------------------------

def test_5b_accepted_unchanged(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    status, v = post(app, v, U5B, "accept")
    assert status == 201 and v["units"][U5B]["state"] == {"action": "accepted_unchanged", "seq": 1}
    assert changed(fake_ddb, U5B, 1) == {"kind": "safety_net", "advice_changed": False,
                                         "lines_before": 0, "lines_after": 0}


def test_an_edited_5b_reaches_a_b_and_c_and_the_pinned_line_stays(gate, fake_ddb):
    app, outcome = gate()
    v0 = view(app)
    advice = "Come back if your breathing gets harder.\nFinish the whole course of tablets."
    status, v = post(app, v0, U5B, "edit", {"advice": "  " + advice + "  \n"})
    assert status == 201 and v["units"][U5B]["state"] == {"action": "edited", "seq": 1}
    assert v["units"][U5B]["advice_text"] == advice and v["units"][U5B]["edited"] is True
    a, b, c = (v["units"][d]["text"] for d in RR.DOCS)
    for doc in (a, b):
        assert f"SAFETY NET:\n{advice}\n\n{SN.AB_PINNED_LABEL}\n{SN.ADULT_LINE}\n" in doc
    assert f"Advice and getting help\n{advice}\n\n{SN.ADULT_LINE}\n" in c
    assert changed(fake_ddb, U5B, 1) == {"kind": "safety_net", "advice_changed": True,
                                         "lines_before": 0, "lines_after": 2}
    item = rev(fake_ddb, U5B, 1)
    assert item["rev_generated_sha256"] == {"S": v0["units"][U5B]["sha256"]}
    assert item["rev_final_sha256"] == {"S": v["units"][U5B]["sha256"]}


def test_documented_advice_can_be_removed_but_never_the_pinned_line(gate, fake_ddb):
    app, _ = gate(advice=True)
    v = view(app)
    assert v["units"][U5B]["advice_text"] == "return to A&E if breathing gets worse"
    status, same = post(app, v, U5B, "edit", {"advice": "return to A&E if breathing gets worse"})
    assert status == 201 and same["units"][U5B]["state"]["action"] == "accepted_unchanged"
    status, v = post(app, same, U5B, "edit", {"advice": ""})
    assert status == 201 and v["units"][U5B]["state"] == {"action": "edited", "seq": 2}
    assert f"SAFETY NET:\n{SN.ADULT_LINE}\n" in v["units"]["part_a"]["text"]
    assert f"Advice and getting help\n{SN.ADULT_LINE}\n" in v["units"]["part_c"]["text"]
    assert "A&E" not in v["units"]["part_c"]["text"]


@pytest.mark.parametrize("edit,code", [
    ({"advice": "See the leaflet [attached]."}, "edit_invalid"),
    ({"advice": "Take {{MEDICATIONS}}"}, "edit_invalid"),
    ({"advice": "x" * 4001}, "edit_invalid"),
    ({"advice": "tab\there\x07"}, "edit_invalid"),
    ({"advice": 7}, "edit_invalid"),
    ({"text": "wrong key"}, "edit_invalid"),
    ("come back", "edit_invalid"),
    ({"advice": "Rest at home.\nVTE ASSESSMENT:\nCall 999."}, "advice_not_readable"),
])
def test_an_unusable_advice_edit_is_refused_and_writes_nothing(gate, fake_ddb, edit, code):
    app, _ = gate()
    v = view(app)
    before = snapshot(fake_ddb)
    status, body = post(app, v, U5B, "edit", edit)
    assert (status, body["error"]) == (422, code)
    assert fake_ddb.items == before


# --- order, reset, stale -------------------------------------------------------------------------

@pytest.mark.parametrize("steps", [(), ("5a",), ("5b",), ("5a_rejected",)])
def test_a_document_cannot_be_decided_before_both_step_units(gate, fake_ddb, steps):
    app, _ = gate()
    v = view(app)
    if "5a" in steps:
        _, v = post(app, v, U5A, "edit", confirm_all(v))
    if "5b" in steps:
        _, v = post(app, v, U5B, "accept")
    if "5a_rejected" in steps:
        _, v = post(app, v, U5B, "accept")
        status, v = post(app, v, U5A, "reject")
        assert status == 201 and v["units"][U5A]["state"]["action"] == "rejected"
    assert v["documents_open"] is False
    for doc in RR.DOCS:
        assert post(app, v, doc, "accept") == (409, {"ok": False, "error": "unit_order"})
    assert not any("#part_" in sk for sk in F.rev_rows(fake_ddb))


def test_a_5a_edit_resets_exactly_the_documents_it_changes(gate, fake_ddb):
    """HAZ-04 control 5. After the first pass PART B prints paracetamol only inside
    'Continued unchanged: 2 medicines', so a new dose for it changes A and C, not B."""
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        status, v = post(app, v, doc, "accept")
        assert status == 201
    b_before = v["units"]["part_b"]["text"]
    edit = confirm_all(v)
    edit["entries"][3]["dose"] = "500mg"
    status, v2 = post(app, v, U5A, "edit", edit)
    assert status == 201
    assert v2["units"]["part_a"]["text"] != v["units"]["part_a"]["text"]
    assert v2["units"]["part_c"]["text"] != v["units"]["part_c"]["text"]
    assert v2["units"]["part_b"]["text"] == b_before
    assert v2["units"]["part_a"]["state"] is None and v2["units"]["part_a"]["final_text"] is None
    assert v2["units"]["part_b"]["state"] == {"action": "accepted_unchanged", "seq": 1}
    assert v2["units"]["part_b"]["final_text"] == b_before
    # the reset document is reviewed again, at the next sequence number; the first record stays
    status, v3 = post(app, v2, "part_a", "accept")
    assert status == 201 and v3["units"]["part_a"]["state"] == {"action": "accepted_unchanged", "seq": 2}
    first, second = rev(fake_ddb, "part_a", 1), rev(fake_ddb, "part_a", 2)
    assert first["rev_generated_sha256"] == {"S": v["units"]["part_a"]["sha256"]}
    assert second["rev_generated_sha256"] == {"S": v2["units"]["part_a"]["sha256"]}


def test_a_5b_edit_resets_all_three_documents(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        _, v = post(app, v, doc, "accept")
    status, v = post(app, v, U5B, "edit", {"advice": "Rest and drink plenty of fluids."})
    assert status == 201
    assert [v["units"][d]["state"] for d in RR.DOCS] == [None, None, None]
    assert v["documents_open"] is True and v["finalised"] is False


@pytest.mark.parametrize("over", [{"review_rev": 0}, {"review_rev": 7}, {"base_sha256": "0" * 64}])
def test_a_stale_revision_or_hash_is_refused(gate, fake_ddb, over):
    app, _ = gate()
    v = view(app)
    _, v = post(app, v, U5B, "accept")                              # review_rev is now 1
    before = snapshot(fake_ddb)
    assert post(app, v, U5A, "edit", confirm_all(v), **over) == (409, {"ok": False, "error": "stale"})
    assert fake_ddb.items == before


def test_two_tabs_the_second_writer_is_refused_and_writes_nothing(gate, fake_ddb, monkeypatch):
    app, _ = gate()
    v = view(app)

    def other_tab():
        F.res_row(fake_ddb)["review_rev"] = {"N": "5"}
    _before_the_write(fake_ddb, monkeypatch, other_tab)
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "stale"})
    assert not F.rev_rows(fake_ddb) and "review_json" not in F.res_row(fake_ddb)


# --- documents -----------------------------------------------------------------------------------

def test_a_document_accepted_unchanged_has_equal_hashes(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    status, v2 = post(app, v, "part_a", "accept")
    assert status == 201 and v2["units"]["part_a"]["state"] == {"action": "accepted_unchanged", "seq": 1}
    item = rev(fake_ddb, "part_a", 1)
    assert item["rev_generated_sha256"] == item["rev_final_sha256"] == {"S": v["units"]["part_a"]["sha256"]}
    assert v2["units"]["part_a"]["final_text"] == v["units"]["part_a"]["text"]
    assert changed(fake_ddb, "part_a", 1) == {
        "kind": "document", "lines_before": len(v["units"]["part_a"]["text"].split("\n")),
        "lines_after": len(v["units"]["part_a"]["text"].split("\n")), "lines_added": 0,
        "lines_removed": 0, "sections_changed": []}


def test_an_edited_document_is_recorded_by_hash_counts_and_section_names_only(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    text = v["units"]["part_a"]["text"]
    edited = (text.replace("GP to recheck U&E in 1 week.", f"GP to recheck U&E in 3 days.\n{F.SENTINEL_LABEL}")
              .replace("ALLERGIES:\nNot documented", "ALLERGIES:\nPenicillin - rash"))
    status, v2 = post(app, v, "part_a", "edit", {"text": edited})
    assert status == 201 and v2["units"]["part_a"]["state"] == {"action": "edited", "seq": 1}
    item = rev(fake_ddb, "part_a", 1)
    assert item["rev_generated_sha256"] == {"S": sha(text)}
    assert item["rev_final_sha256"] == {"S": sha(edited)}
    assert v2["units"]["part_a"]["final_text"] == edited
    n = len(text.split("\n"))
    assert changed(fake_ddb, "part_a", 1) == {
        "kind": "document", "lines_before": n, "lines_after": n + 1, "lines_added": 3, "lines_removed": 2,
        "sections_changed": ["allergies", "follow_up"]}
    assert v2["units"]["part_a"]["text"] == text                    # the generated text is not rewritten


@pytest.mark.parametrize("text", ["", "   \n", "x" * 60_001, "Take {{MEDICATIONS}} daily", "bell\x07", 12, None])
def test_an_unusable_document_edit_is_refused(gate, fake_ddb, text):
    app, _ = gate()
    v = through_steps(app)
    before = snapshot(fake_ddb)
    status, body = post(app, v, "part_b", "edit", {"text": text})
    assert (status, body["error"]) == (422, "edit_invalid")
    assert fake_ddb.items == before


# --- PART C (S4 (a)) -----------------------------------------------------------------------------

def test_part_c_accepted_unchanged_is_released_without_its_banner(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    c = v["units"]["part_c"]
    assert c["text"].startswith(c["banner"] + "\n\n")
    body = c["text"][len(c["banner"]) + 2:]
    status, v2 = post(app, v, "part_c", "accept")
    assert status == 201 and v2["units"]["part_c"]["state"] == {"action": "accepted_unchanged", "seq": 1}
    assert v2["units"]["part_c"]["final_text"] == body
    assert "DRAFT FOR CLINICIAN REVIEW" not in body and "[" not in body
    item = rev(fake_ddb, "part_c", 1)
    assert item["rev_generated_sha256"] == {"S": sha(c["text"])}      # as rendered, banner included
    assert item["rev_final_sha256"] == {"S": sha(body)}               # as released, no banner
    assert changed(fake_ddb, "part_c", 1)["banner_removed"] is True
    assert changed(fake_ddb, "part_c", 1)["lines_added"] == changed(fake_ddb, "part_c", 1)["lines_removed"] == 0


def test_part_c_cannot_be_final_with_a_clinician_note_in_it(gate, fake_ddb):
    app, _ = gate(unverified_treatment=True)
    v = through_steps(app)
    c = v["units"]["part_c"]
    assert AS.C_UNVERIFIED_NOTE in c["text"]
    before = snapshot(fake_ddb)
    assert post(app, v, "part_c", "accept") == (422, {"ok": False, "error": "clinician_note_in_part_c"})
    assert fake_ddb.items == before
    # sending the text back with the note, with the banner, or with any other bracket: refused
    for text in (c["text"], c["text"].replace(AS.C_UNVERIFIED_NOTE, "[checked]"),
                 c["text"].replace(AS.C_UNVERIFIED_NOTE, "") + "\n" + c["banner"]):
        status, body = post(app, v, "part_c", "edit", {"text": text})
        assert (status, body["error"]) == (422, "clinician_note_in_part_c")
    assert fake_ddb.items == before
    # the correction: the clinician removes the note; the banner on the sent text is dropped by code
    fixed = c["text"].replace("\n" + AS.C_UNVERIFIED_NOTE, "")
    status, v2 = post(app, v, "part_c", "edit", {"text": fixed})
    assert status == 201 and v2["units"]["part_c"]["state"] == {"action": "edited", "seq": 1}
    final = v2["units"]["part_c"]["final_text"]
    assert "[" not in final and final.startswith("Your discharge information\n")
    assert changed(fake_ddb, "part_c", 1)["sections_changed"] == ["what_we_did"]


def test_part_c_with_unresolved_medicine_notes_cannot_exist_at_review_time(gate):
    """C's medicine notes go only when 5a's marks are acted on; and no document can be
    decided before 5a. So the bracket rule and the order rule together close the class."""
    app, _ = gate()
    v = view(app)
    assert "[to be confirmed" in v["units"]["part_c"]["text"]
    assert post(app, v, "part_c", "accept")[0] == 409


# --- the flip (checklist 3) and the gate's answer (checklist 4) ----------------------------------

def test_the_last_document_decision_flips_the_row_in_the_same_transaction(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        status, v = post(app, v, doc, "accept")
        assert F.gen_row(fake_ddb)["draft"] == {"BOOL": True}
        assert F.gen_row(fake_ddb)["reviewed_at"] == {"NULL": True}
        assert v["finalised"] is False and v["finalised_at"] is None
        assert all(v["units"][d]["can_release"] is False for d in RR.DOCS)   # not even the decided ones
    gen_before = copy.deepcopy(F.gen_row(fake_ddb))
    status, v = post(app, v, "part_c", "accept")
    assert status == 201 and v["finalised"] is True
    row = F.gen_row(fake_ddb)
    assert row["draft"] == {"BOOL": False}
    assert row["reviewed_at"] == rev(fake_ddb, "part_c", 1)["rev_at"] == {"S": v["finalised_at"]}
    assert {k: v_ for k, v_ in row.items() if k not in ("draft", "reviewed_at")} == \
        {k: v_ for k, v_ in gen_before.items() if k not in ("draft", "reviewed_at")}
    last = fake_ddb.transact_calls[-1]
    assert [op["Update"]["Key"]["SK"]["S"] for op in last] == [
        f"REV#{F.JOB}#part_c#01", f"RES#{F.JOB}", f"GEN#{F.JOB}"]
    assert last[2]["Update"]["ConditionExpression"] == "attribute_exists(PK) AND draft = :true"
    assert all(len(tx) == 2 for tx in fake_ddb.transact_calls[:-1])           # no earlier flip
    assert all(v["units"][d]["can_release"] is True for d in RR.DOCS)
    assert view(app)["units"] == v["units"]


@pytest.mark.parametrize("actions,flips,release", [
    (("accept", "accept", "reject"), True, [True, True, False]),
    (("reject", "reject", "accept"), True, [False, False, True]),
    (("reject", "reject", "reject"), False, [False, False, False]),
])
def test_a_rejected_document_is_never_released_and_all_rejected_does_not_flip(
        gate, fake_ddb, actions, flips, release):
    app, _ = gate()
    v = finalise(app, actions)
    assert v["finalised"] is flips
    assert F.gen_row(fake_ddb)["draft"] == {"BOOL": not flips}
    assert (F.gen_row(fake_ddb)["reviewed_at"] == {"NULL": True}) is (not flips)
    assert [v["units"][d]["can_release"] for d in RR.DOCS] == release
    for doc, action in zip(RR.DOCS, actions):
        item = rev(fake_ddb, doc, 1)
        if action == "reject":
            assert item["rev_action"] == {"S": "rejected"} and item["rev_final_sha256"] == {"NULL": True}
            assert v["units"][doc]["final_text"] is None
            assert json.loads(item["rev_changed"]["S"]) == {"kind": "document", "rejected": True}


def test_after_all_rejected_a_document_can_be_decided_again_and_then_it_flips(gate, fake_ddb):
    app, _ = gate()
    v = finalise(app, ("reject", "reject", "reject"))
    status, v = post(app, v, "part_b", "accept")
    assert status == 201 and v["finalised"] is True
    assert v["units"]["part_b"]["state"] == {"action": "accepted_unchanged", "seq": 2}
    assert [v["units"][d]["can_release"] for d in RR.DOCS] == [False, True, False]


def test_after_the_flip_every_decision_is_refused(gate, fake_ddb):
    app, _ = gate()
    v = finalise(app)
    before = snapshot(fake_ddb)
    for unit in RR.UNITS:
        for action, edit in (("accept", None), ("reject", None),
                             ("edit", {"advice": "x"} if unit == U5B else {"text": "x"})):
            assert post(app, v, unit, action, edit) == (409, {"ok": False, "error": "finalised"})
    assert fake_ddb.items == before


def test_a_row_already_marked_reviewed_is_finalised_even_with_no_review_state(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": False}
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "finalised"})


def test_the_flip_happens_once_a_concurrent_flip_cancels_the_whole_transaction(gate, fake_ddb, monkeypatch):
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        _, v = post(app, v, doc, "accept")
    _before_the_write(fake_ddb, monkeypatch, lambda: F.gen_row(fake_ddb).update(draft={"BOOL": False}))
    assert post(app, v, "part_c", "accept") == (409, {"ok": False, "error": "stale"})
    assert f"REV#{F.JOB}#part_c#01" not in F.rev_rows(fake_ddb)
    assert F.gen_row(fake_ddb)["reviewed_at"] == {"NULL": True}


# --- REV#: write-once, the key, the sequence (finding 1) -----------------------------------------

def test_a_rev_item_is_created_with_attribute_not_exists_and_never_changed(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    key = (F.AUDIT, f"USER#{F.USER}", f"REV#{F.JOB}#{U5B}#01")
    planted = {"PK": {"S": key[1]}, "SK": {"S": key[2]}, "rev_action": {"S": "rejected"}}
    fake_ddb.items[key] = copy.deepcopy(planted)
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "review_record_exists"})
    assert fake_ddb.items[key] == planted                           # not one attribute touched
    assert "review_json" not in F.res_row(fake_ddb)                 # and the state did not move
    del fake_ddb.items[key]
    finalise(app)
    rev_ops = [op["Update"] for op in review_ops(fake_ddb) if op["Update"]["Key"]["SK"]["S"].startswith("REV#")]
    assert len(rev_ops) == 6
    assert all(op["ConditionExpression"] == "attribute_not_exists(PK)" for op in rev_ops)


def test_rev_items_carry_exactly_the_rev_attributes(gate, fake_ddb):
    app, _ = gate()
    finalise(app, ("accept", "accept", "reject"))
    items = F.rev_rows(fake_ddb)
    assert sorted(items) == sorted(f"REV#{F.JOB}#{u}#01" for u in RR.UNITS)
    for sk, item in items.items():
        assert set(item) == {"PK", "SK"} | set(REC.REV_ATTRIBUTES)
        assert all(name.startswith("rev_") for name in set(item) - {"PK", "SK"})
        assert item["PK"] == {"S": f"USER#{F.USER}"} and item["rev_reviewer_sub"] == {"S": F.USER}
        assert item["rev_generation_id"] == {"S": F.JOB} and sk.split("#")[2] == item["rev_unit"]["S"]
        assert HEX64.fullmatch(item["rev_generated_sha256"]["S"])
        REC.check_clean(sk, {k: v for k, v in item.items() if k not in ("PK", "SK")})


def test_sequence_numbers_are_two_digits_and_09_sorts_before_10(gate, fake_ddb):
    """The A10-before-A2 class (carried from the TraceTable piece): the sort key must order
    a unit's decisions as they were made, past nine."""
    app, _ = gate()
    v = view(app)
    for n in range(1, 12):
        status, v = post(app, v, U5B, "accept")
        assert status == 201 and v["units"][U5B]["state"]["seq"] == n
    sks = [sk for sk in F.rev_rows(fake_ddb)]
    made = [f"REV#{F.JOB}#{U5B}#{n:02d}" for n in range(1, 12)]
    assert sorted(sks) == made                                       # byte order == the order made
    assert made[8].endswith("#09") and made[9].endswith("#10") and made[8] < made[9]
    out = fake_ddb.query(TableName=F.AUDIT, KeyConditionExpression="PK = :pk",
                         ExpressionAttributeValues={":pk": {"S": f"USER#{F.USER}"}})
    assert [i["SK"]["S"] for i in out["Items"] if i["SK"]["S"].startswith("REV#")] == made


def test_the_100th_decision_for_one_unit_is_refused(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    _, v = post(app, v, U5B, "accept")
    res = F.res_row(fake_ddb)
    state = json.loads(res["review_json"]["S"])
    state["seqs"][U5B] = 98
    res["review_json"] = {"S": json.dumps(state)}
    v = view(app)
    status, v = post(app, v, U5B, "accept")
    assert status == 201 and f"REV#{F.JOB}#{U5B}#99" in F.rev_rows(fake_ddb)
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "review_limit"})
    assert fake_ddb.items == before
    assert post(app, v, U5A, "edit", confirm_all(v))[0] == 201          # the limit is per unit
    with pytest.raises(REC.RecordInvalid):
        REC.sort_key(F.JOB, U5B, 100)
    with pytest.raises(REC.RecordInvalid):
        REC.sort_key(F.JOB, U5B, 0)


# --- nothing clinical in the audit table or the logs ---------------------------------------------

def _texts(app, v):
    """Every line of clinical text in play: the documents and the 5a values."""
    lines = set()
    for doc in RR.DOCS:
        for text in (v["units"][doc]["text"], v["units"][doc]["final_text"] or ""):
            lines.update(l.strip() for l in text.split("\n"))
    for e in v["units"][U5A]["entries"]:
        lines.update(str(e[f]) for f in ("drug", "dose", "frequency") if e[f])
    return {l for l in lines if len(l) >= 4}


def leaks(fake_ddb, caplog, needles) -> list[str]:
    """Where any needle appears: in an audit-table item or in a log line."""
    found = []
    for (table, _pk, sk), item in fake_ddb.items.items():
        if table == F.AUDIT:
            blob = json.dumps(item, ensure_ascii=False).lower()
            found += [f"audit {sk}: {n}" for n in needles if n.lower() in blob]
    logged = caplog.text.lower()
    found += [f"log: {n}" for n in needles if n.lower() in logged]
    return found


def _full_flow_with_edits(app):
    v = view(app)
    rows = rows_of(v)
    rows[0]["dose"] = "250mg"
    rows.append({"entry_id": None, "drug": F.SENTINEL_EDIT, "tag": "new", "dose": "40mg", "frequency": "OD"})
    _, v = post(app, v, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    _, v = post(app, v, U5B, "edit", {"advice": f"Come back if worse. {F.SENTINEL_LABEL}"})
    text = v["units"]["part_a"]["text"].replace(
        "PATIENT IDENTIFIERS: not extracted — confirm from the patient record",
        f"PATIENT IDENTIFIERS: {F.SENTINEL_LABEL}")
    _, v = post(app, v, "part_a", "edit", {"text": text})
    _, v = post(app, v, "part_b", "reject")
    status, v = post(app, v, "part_c", "accept")
    assert status == 201 and v["finalised"] is True
    return v


def test_no_audit_item_and_no_log_line_holds_clinical_text_or_an_identifier(gate, fake_ddb, caplog):
    app, _ = gate()
    with caplog.at_level("DEBUG"):
        v = _full_flow_with_edits(app)
        call(app, "GET", user=F.OTHER_USER)
        post(app, v, U5B, "accept")
    needles = {F.SENTINEL_DRUG, F.SENTINEL_EDIT, F.SENTINEL_LABEL, "amoxicillin", "ramipril"} | _texts(app, v)
    assert len(needles) > 40
    assert leaks(fake_ddb, caplog, needles) == []
    assert len(F.rev_rows(fake_ddb)) == 5
    assert F.USER not in caplog.text                                  # nor the reviewer's sub
    assert "review_recorded" in caplog.text                            # the log check read real lines


def test_the_leak_check_can_fire_positive_control(gate, fake_ddb, caplog, monkeypatch):
    """The same flow with a deliberately leaky summary and the code's own guard switched
    off: the check above must find the drug name in the audit table."""
    app, _ = gate()
    real = RR.changed_5a

    def leaky(generated, final):
        return dict(real(generated, final), fields=[e["drug"] for e in final["entries"]])
    monkeypatch.setattr(RR, "changed_5a", leaky)
    monkeypatch.setattr(REC, "check_clean", lambda sk, attrs: None)
    with caplog.at_level("DEBUG"):
        _full_flow_with_edits(app)
    found = leaks(fake_ddb, caplog, {F.SENTINEL_DRUG, F.SENTINEL_EDIT})
    assert f"audit REV#{F.JOB}#{U5A}#01: {F.SENTINEL_EDIT}" in found
    assert f"audit REV#{F.JOB}#{U5A}#01: {F.SENTINEL_DRUG}" in found


def test_the_codes_own_guard_refuses_a_summary_that_carries_text(gate, fake_ddb, monkeypatch):
    app, _ = gate()
    real = RR.changed_5a
    monkeypatch.setattr(RR, "changed_5a",
                        lambda g, f: dict(real(g, f), fields=[e["drug"] for e in f["entries"]]))
    v = view(app)
    before = snapshot(fake_ddb)
    assert post(app, v, U5A, "edit", confirm_all(v)) == (500, {"ok": False, "error": "review_record_invalid"})
    assert fake_ddb.items == before


def _clean_attrs(**over):
    attrs = REC.build(generation_id=F.JOB, unit="part_a", seq=3, action="edited",
                      generated_sha256="a" * 64, final_sha256="b" * 64,
                      changed={"kind": "document", "lines_added": 1, "sections_changed": ["follow_up"]},
                      reviewer_sub=F.USER, at="2026-12-04T10:00:00.123456+00:00")
    attrs.update(over)
    return attrs


def test_check_clean_accepts_the_record_shape():
    REC.check_clean(f"REV#{F.JOB}#part_a#03", _clean_attrs())
    rejected = _clean_attrs(rev_action={"S": "rejected"}, rev_final_sha256={"NULL": True},
                            rev_changed={"S": '{"kind":"document","rejected":true}'})
    REC.check_clean(f"REV#{F.JOB}#part_a#03", rejected)


@pytest.mark.parametrize("name,over", [
    ("text_in_changed_value", {"rev_changed": {"S": '{"kind":"document","sections_changed":["Ramipril 5mg"]}'}}),
    ("text_in_changed_key", {"rev_changed": {"S": '{"kind":"document","Ramipril 5mg":1}'}}),
    ("changed_not_json", {"rev_changed": {"S": "Ramipril 5mg"}}),
    ("changed_a_list", {"rev_changed": {"S": '["document"]'}}),
    ("changed_a_float", {"rev_changed": {"S": '{"lines_added":1.5}'}}),
    ("changed_null", {"rev_changed": {"S": '{"kind":null}'}}),
    ("action", {"rev_action": {"S": "reviewed by Dr A"}}),
    ("unit", {"rev_unit": {"S": "part_d"}}),
    ("generated_hash", {"rev_generated_sha256": {"S": "Ramipril 5mg"}}),
    ("final_hash", {"rev_final_sha256": {"S": "not a hash"}}),
    ("final_hash_null_when_not_rejected", {"rev_final_sha256": {"NULL": True}}),
    ("generation_id", {"rev_generation_id": {"S": "Bed 7"}}),
    ("reviewer", {"rev_reviewer_sub": {"S": "Dr A. Example"}}),
    ("time", {"rev_at": {"S": "this morning"}}),
    ("seq_text", {"rev_seq": {"N": "three"}}),
    ("seq_range", {"rev_seq": {"N": "100"}}),
    ("schema", {"rev_schema_version": {"N": "2"}}),
    ("extra_attribute", {"rev_note": {"S": "free text"}}),
    ("gen_attribute", {"draft": {"BOOL": False}}),
])
def test_check_clean_refuses_anything_that_is_not_hash_only(name, over):
    with pytest.raises(REC.RecordInvalid):
        REC.check_clean(f"REV#{F.JOB}#part_a#03", _clean_attrs(**over))


def test_check_clean_refuses_a_key_that_does_not_match_the_item():
    for sk in (f"REV#{F.JOB}#part_a#04", f"REV#{F.JOB}#part_b#03", f"GEN#{F.JOB}", f"REV#{F.JOB}#part_a#3"):
        with pytest.raises(REC.RecordInvalid):
            REC.check_clean(sk, _clean_attrs())
    missing = _clean_attrs()
    del missing["rev_changed"]
    with pytest.raises(REC.RecordInvalid):
        REC.check_clean(f"REV#{F.JOB}#part_a#03", missing)


# --- the re-render: byte for byte, or fail closed (correction F) ---------------------------------

@pytest.mark.parametrize("kw", [{}, {"advice": True}, {"unverified_treatment": True},
                                {"status": "none_required"}, {"status": "not_documented"},
                                {"contradiction": [F._cite("L004", "ramipril 5mg OD"),
                                                   F._cite("L005", "ramipril 2.5mg OD")]}],
                         ids=["default", "advice", "unverified_section", "none_required", "not_documented",
                              "contradiction"])
def test_the_unedited_re_render_is_the_released_documents_byte_for_byte(kw):
    outcome, _notes, _trace = F.released(**kw)
    s = outcome.stored
    docs = {d: outcome.bundle[d] for d in RR.DOCS}
    out = RR.generated(docs, s["hashes"], s["units"], s["templates"], s["generated_on"])
    assert all(out[d] == outcome.bundle[d] for d in RR.DOCS)
    assert out["part_c"] == out["banner"] + "\n\n" + out["c_body"]
    assert out["warnings"] == outcome.bundle["warnings"]


SCRUBBED = {
    # orchestrate.scrub clears a quote over 200 characters; 8a printed it in the contradictions block
    "long_quote": [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "r" * 201)],
    # ... and replaces a malformed line id; 8a printed that too
    "malformed_line_id": [F._cite("L004", "ramipril 5mg OD"),
                          dict(F._cite("L005", "ramipril 2.5mg OD"), lines=["L5"])],
}


@pytest.mark.parametrize("name", sorted(SCRUBBED))
def test_when_the_stored_units_cannot_reproduce_the_documents_the_gate_fails_closed(gate, fake_ddb, name):
    app, outcome = gate(contradiction=SCRUBBED[name])
    printed = "r" * 201 if name == "long_quote" else "[L5]"
    assert printed in outcome.bundle["part_a"]                        # 8a released it ...
    assert printed not in json.dumps(outcome.stored["units"])         # ... and scrub removed it
    before = snapshot(fake_ddb)
    assert call(app, "GET")[:2] == (409, {"ok": False, "error": "rerender_mismatch"})
    body = {"unit": U5B, "action": "accept", "review_rev": 0, "base_sha256": "0" * 64}
    for unit, action, edit in ((U5A, "edit", {"discharge_status": "listed", "entries": []}),
                               (U5B, "edit", {"advice": "x"}), (U5B, "accept", None),
                               ("part_a", "accept", None), ("part_c", "reject", None)):
        b = dict(body, unit=unit, action=action)
        if edit is not None:
            b["edit"] = edit
        assert call(app, "POST", b)[:2] == (409, {"ok": False, "error": "rerender_mismatch"})
    assert fake_ddb.items == before


def test_a_changed_stored_document_or_hash_is_a_mismatch(gate, fake_ddb):
    app, _ = gate()
    res = F.res_row(fake_ddb)
    good = copy.deepcopy(res)
    res["gp_letter"] = {"S": res["gp_letter"]["S"] + " "}
    assert call(app, "GET")[1]["error"] == "rerender_mismatch"
    res.update(copy.deepcopy(good))
    hashes = json.loads(res["output_sha256_json"]["S"])
    hashes["part_c"] = "0" * 64
    res["output_sha256_json"] = {"S": json.dumps(hashes)}
    assert call(app, "GET")[1]["error"] == "rerender_mismatch"
    res.update(copy.deepcopy(good))
    assert call(app, "GET")[0] == 200


@pytest.mark.parametrize("attr", ["units_json", "templates_json", "output_sha256_json", "generated_on", "summary"])
def test_a_results_row_without_what_the_gate_needs_is_not_reviewable(gate, fake_ddb, attr):
    app, _ = gate()
    del F.res_row(fake_ddb)[attr]
    assert call(app, "GET")[:2] == (409, {"ok": False, "error": "not_reviewable"})


def test_an_unreadable_review_state_is_not_reviewable(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    post(app, v, U5B, "accept")
    for bad in ("{", json.dumps({"v": 2}), json.dumps({"v": 1, "recon": {"entries": "x"}, "advice": None,
                                                        "seqs": {}, "units": {}, "finals": {}})):
        F.res_row(fake_ddb)["review_json"] = {"S": bad}
        assert call(app, "GET")[:2] == (409, {"ok": False, "error": "not_reviewable"})


# --- request shape and failures -----------------------------------------------------------------

def _valid(v):
    return {"unit": U5B, "action": "accept", "review_rev": v["review_rev"],
            "base_sha256": v["units"][U5B]["sha256"]}


@pytest.mark.parametrize("name,change", [
    ("no_unit", lambda b: b.pop("unit")),
    ("unknown_unit", lambda b: b.update(unit="part_d")),
    ("unknown_action", lambda b: b.update(action="approve")),
    ("recorded_action_name", lambda b: b.update(action="accepted_unchanged")),
    ("rev_missing", lambda b: b.pop("review_rev")),
    ("rev_text", lambda b: b.update(review_rev="0")),
    ("rev_bool", lambda b: b.update(review_rev=False)),
    ("hash_missing", lambda b: b.pop("base_sha256")),
    ("hash_not_hex", lambda b: b.update(base_sha256="xyz")),
    ("accept_with_an_edit", lambda b: b.update(edit={"advice": "x"})),
    ("edit_without_one", lambda b: b.update(action="edit")),
    ("client_changed", lambda b: b.update(changed={"kind": "safety_net"})),
    ("client_final_hash", lambda b: b.update(final_sha256="a" * 64)),
])
def test_a_malformed_request_is_400_and_writes_nothing(gate, fake_ddb, name, change):
    app, _ = gate()
    body = _valid(view(app))
    change(body)
    before = snapshot(fake_ddb)
    assert call(app, "POST", body)[:2] == (400, {"ok": False, "error": "bad_request"})
    assert fake_ddb.items == before


@pytest.mark.parametrize("raw,status", [("{not json", 400), ("[1, 2]", 400), ("", 400),
                                        ('{"unit":"' + "x" * 200_001 + '"}', 413)])
def test_a_body_that_is_not_a_json_object_or_is_too_large(gate, raw, status):
    app, _ = gate()
    evt = http_api_event(F.USER, body=raw, method="POST", path="/x", path_params={"id": F.JOB})
    assert app.lambda_handler(evt, None)["statusCode"] == status


def test_a_review_state_over_the_limit_is_refused(gate, fake_ddb, monkeypatch):
    app, _ = gate()
    monkeypatch.setattr(app, "MAX_STATE_BYTES", 50)
    v = view(app)
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "accept") == (413, {"ok": False, "error": "review_state_too_large"})
    assert fake_ddb.items == before


def test_a_dynamodb_error_is_a_fixed_code_never_a_message(gate, fake_ddb, monkeypatch, caplog):
    app, _ = gate()
    v = view(app)

    def boom(**kw):
        raise ClientError({"Error": {"Code": "ProvisionedThroughputExceededException",
                                     "Message": f"table busy for {F.SENTINEL_LABEL}"}}, "X")
    monkeypatch.setattr(fake_ddb, "transact_write_items", boom)
    with caplog.at_level("INFO"):
        assert post(app, v, U5B, "accept") == (500, {"ok": False, "error": "review_write_failed"})
    monkeypatch.setattr(fake_ddb, "get_item", boom)
    with caplog.at_level("INFO"):
        assert call(app, "GET")[:2] == (500, {"ok": False, "error": "lookup_failed"})
    assert F.SENTINEL_LABEL not in caplog.text and "ProvisionedThroughputExceededException" in caplog.text


def test_the_released_text_matches_the_recorded_hash(gate, fake_ddb):
    """What PR 2's download serves is `final_text`; it must be the text the record names."""
    app, _ = gate()
    v = finalise(app)
    for doc in RR.DOCS:
        assert sha(v["units"][doc]["final_text"]) == rev(fake_ddb, doc, 1)["rev_final_sha256"]["S"]
        assert "reviewed" not in v["units"][doc]["final_text"].lower()     # no mark in any document
