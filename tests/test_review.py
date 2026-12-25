"""The review function (src/generate/review_app.py) — W10, ADR-013.

Every fixture is invented (tests/review_fixture.py). The generation under review is made
by the real orchestrator, the real 8a / 8b and the worker's own ResultsTable and audit
writers, so the rows the review function reads are the rows a real run leaves.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import re

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

import review_fixture as F
from conftest import http_api_event

import review_record as REC  # noqa: E402  (review_fixture put src/generate on the path)
import review_render as RR  # noqa: E402
from pipeline import assemble as AS  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402
from pipeline.reconcile import reconciliation_check  # noqa: E402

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


REQUEST_ID = "req-w10-0001"
CONFLICT = [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "ramipril 2.5mg OD")]
GONE = {"ok": False, "error": "not_found", "message": "no such generation for this user"}


def call(app, method, body=None, *, user=F.USER, job=F.JOB, request_id=REQUEST_ID):
    """One request as the screen of the function's own version sends it: the number in the query, and in the body
    of a decision. (Any other number is tests/test_review_contract.py's.)"""
    evt = http_api_event(user, body=F.with_number(app, body), method=method, path="/generations/{id}/review",
                         path_params={"id": job})
    evt["requestContext"]["requestId"] = request_id
    evt.update(F.contract_query(app))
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
    assert body_get == body_post == status_body == GONE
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


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_the_view_never_leaves_after_the_read_deadline(gate, fake_ddb, monkeypatch, method):
    app, _ = gate()
    v = view(app)
    now = [v["expires_at"] - 1]
    monkeypatch.setattr(app.time, "time", lambda: now[0])
    real = app.State.view

    def delayed(state):
        out = real(state)
        now[0] += 1
        return out

    monkeypatch.setattr(app.State, "view", delayed)
    answer = call(app, "GET")[:2] if method == "GET" else post(app, v, U5B, "accept")
    assert answer == (410, {"ok": False, "error": "outputs_unavailable"})
    assert len(F.rev_rows(fake_ddb)) == int(method == "POST")
    assert F.res_row(fake_ddb)["ttl"] == {"N": str(v["expires_at"])}


def test_a_quote_without_a_displayable_source_does_not_leave_the_service(gate, fake_ddb):
    app, _ = gate()
    res = F.res_row(fake_ddb)
    units = json.loads(res["units_json"]["S"])
    entry = units["reconciliation"]["reconciliation"][0]
    units["flags"].append({"line": "L014"})
    entry["dh_cites"] = [{"lines": lines, "quote": "INVISIBLE_QUOTE"} for lines in
                         ([], None, ["[withheld]"], ["L01"], ["L００３"], ["L001\n"])]
    entry["discharge_cites"] = [{"lines": ["L012", "[withheld]"], "quote": "INVISIBLE_QUOTE"},
                                {"lines": ["L013"], "quote": "VISIBLE_QUOTE", "verified": True, "reason": None},
                                {"lines": ["L014"], "quote": "INVISIBLE_QUOTE", "verified": True, "reason": None}]
    res["units_json"] = {"S": json.dumps(units)}
    v = view(app)
    status, after = post(app, v, U5B, "accept")
    assert status == 201
    for body in (v, after):
        assert "INVISIBLE_QUOTE" not in json.dumps(body)
        # Codex round 1 on PR #34, finding 6: a partly withheld citation is left out whole, and
        # counted with the six that have no line id the notes could have.
        assert body["units"][U5A]["entries"][0]["cites"] == [
            {"role": "discharge", "lines": ["L013"], "quote": "VISIBLE_QUOTE", "quote_state": "shown"},
            {"role": "discharge", "lines": ["L014"], "quote": None, "quote_state": "not_kept"}]
        assert body["units"][U5A]["entries"][0]["cites_omitted"] == 7


def test_a_medicine_that_looks_like_a_heading_does_not_blame_the_advice(gate):
    app, _ = gate()
    v = view(app)
    edit = confirm_all(v)
    edit["entries"][0]["drug"] = "Safety net"
    status, body = post(app, v, U5A, "edit", edit)
    assert status == 422 and body["error"] == "render_failed"
    assert view(app) == v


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
        for mark in (AS.NOTE_CONFLICT, AS.NOTE_INFERRED, AS.UNVERIFIED_MARK, AS.FAILSAFE_MARK,
                     "automatic check", "to be confirmed"):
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
    assert AS.REVIEW_MED_STATUS["referenced_not_listed"] in v["units"]["part_a"]["text"]
    assert v["units"][U5A]["discharge_status"] == "referenced_not_listed"
    # recorded by the fixed name only: neither the old nor the new status is in the audit item
    raw = json.dumps(rev(fake_ddb, U5A, 1))
    assert "referenced_not_listed" not in raw and '"listed"' not in raw
    assert "status_changed" in REC.CHANGED_KEYS
    # and a change of status alone is an edit, with nothing else recorded as changed
    status, v = post(app, v, U5A, "edit", dict(confirm_all(v), discharge_status="listed"))
    assert status == 201 and v["units"][U5A]["state"] == {"action": "edited", "seq": 2}
    assert changed(fake_ddb, U5A, 2)["status_changed"] is False       # back to the generated status
    status, v = post(app, v, U5A, "edit", dict(confirm_all(v), discharge_status="referenced_not_listed"))
    assert changed(fake_ddb, U5A, 3) == {
        "kind": "reconciliation", "entries_before": 4, "entries_after": 4, "edited": [], "added": 0,
        "removed": [], "confirmed": [1, 2, 3], "status_changed": True}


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


def test_a_5a_edit_resets_accepted_b_even_when_its_render_does_not_change(gate, fake_ddb):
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
    assert v2["units"]["part_b"]["state"] is None
    assert v2["units"]["part_b"]["final_text"] is None
    assert v2["documents_open"]  # the pinned line alone needs no additional check
    # the reset document is reviewed again, at the next sequence number; the first record stays
    status, v3 = post(app, v2, "part_a", "accept")
    assert status == 201 and v3["units"]["part_a"]["state"] == {"action": "accepted_unchanged", "seq": 2}
    first, second = rev(fake_ddb, "part_a", 1), rev(fake_ddb, "part_a", 2)
    assert first["rev_generated_sha256"] == {"S": v["units"]["part_a"]["sha256"]}
    assert second["rev_generated_sha256"] == {"S": v2["units"]["part_a"]["sha256"]}


def test_removed_continuation_keeps_prose_checks_and_requires_fresh_gp_decision(gate, fake_ddb):
    comp = F.composition()
    gp = next(s for s in comp["sections"] if s["part"] == "part_b" and s["heading"] == "gp_actions")
    gp["text"] = "- Continue zyxoprine 10mg ON."
    app, _ = gate(composition_=comp)
    v = _b_decided(app, "accepted_unchanged")
    before = v["units"]["part_b"]
    change = confirm_all(v)
    old = change["entries"].pop(2)
    change["entries"].append(dict(old, entry_id=None, drug="quvalimab"))
    assert post(app, v, U5A, "edit", change)[0] == 201
    v = view(app)
    assert v["units"]["part_b"]["sha256"] == before["sha256"]
    assert v["units"]["part_b"]["state"] is v["units"]["part_b"]["final_text"] is None
    assert {"dose_outside_box", "drug_not_in_cited_facts"} <= {
        w["kind"] for w in v["warnings"] if w["part"] == "B" and w["heading"] == "gp_actions"}
    for doc in ("part_a", "part_c"):
        status, v = post(app, v, doc, "reject")
        assert status == 201 and not v["finalised"]
    assert not view(app)["units"]["part_b"]["can_release"]
    corrected = before["text"].replace(gp["text"], "- Review the updated medicines list.")
    status, v = post(app, v, "part_b", "edit", {"text": corrected})
    assert status == 201 and v["finalised"]
    assert "zyxoprine" not in view(app)["units"]["part_b"]["final_text"]
    assert rev(fake_ddb, "part_b", 2)["rev_final_sha256"]["S"] == sha(corrected)


@pytest.mark.parametrize("documented", [True, False])
def test_medicines_change_holds_nonempty_advice_but_keeps_its_text(gate, fake_ddb, documented):
    advice = "Continue zyxoprine 10mg ON."
    app, _ = gate(advice=advice if documented else False)
    v = through_steps(app)
    if not documented:
        _, v = post(app, v, U5B, "edit", {"advice": advice})
    _, v = post(app, v, "part_b", "accept")
    seq = v["units"][U5B]["state"]["seq"]
    _, same = post(app, v, U5A, "edit", confirm_all(v))
    assert same["units"][U5B] == v["units"][U5B]
    assert same["units"]["part_b"]["state"] == v["units"]["part_b"]["state"]
    edit = confirm_all(same)
    edit["entries"][2]["dose"] = "15mg"
    status, changed = post(app, same, U5A, "edit", edit)
    assert status == 201 and changed == view(app)
    assert changed["units"][U5B]["state"] is None and not changed["documents_open"]
    assert changed["units"][U5B]["advice_text"] == advice
    assert changed["units"]["part_b"]["state"] is None
    assert post(app, same, U5B, "accept")[1]["error"] == "stale"
    for doc in RR.DOCS:
        assert post(app, changed, doc, "accept")[1]["error"] == "unit_order"
    status, v = post(app, changed, U5B, "edit", {"advice": "Check the updated list."})
    assert status == 201 and v["documents_open"] and v["units"][U5B]["state"]["seq"] == seq + 1
    assert v["units"]["part_b"]["state"] is None
    for doc in RR.DOCS:
        _, v = post(app, v, doc, "accept")
    assert view(app)["finalised"]
    assert all(advice not in v["units"][d]["final_text"] for d in RR.DOCS)
    stored = _review(fake_ddb)
    stored["units"][U5B]["bound"] = v["units"][U5B]["sha256"]  # old, content-only binding
    _store_review(fake_ddb, stored)
    assert call(app, "GET")[:2] == (409, {"ok": False, "error": "not_reviewable"})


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
    assert post(app, v, "part_c", "accept") == (409, {"ok": False, "error": "finalised"})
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
    state["seqs"][U5B] = state["units"][U5B]["seq"] = 98          # a decision's number is its unit's counter
    _store_review(fake_ddb, state)                                  # ... and the revision moves with the counters
    assert res["review_rev"] == {"N": "98"}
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
    text = v["units"]["part_a"]["text"].replace("Cough and fever.", f"Cough and fever. {F.SENTINEL_LABEL}")
    status, v = post(app, v, "part_a", "edit", {"text": text})
    assert status == 201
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
                                {"contradiction": CONFLICT}, {"language": True},
                                {"contradiction": CONFLICT, "language": True, "advice": True}],
                         ids=["default", "advice", "unverified_section", "none_required", "not_documented",
                              "contradiction", "language", "all_blocks"])
def test_the_unedited_re_render_is_the_released_documents_byte_for_byte(kw):
    outcome, _notes, _trace = F.released(**kw)
    s = outcome.stored
    docs = {d: outcome.bundle[d] for d in RR.DOCS}
    out = RR.generated(docs, s["hashes"], s["units"], s["templates"], s["generated_on"])
    assert all(out[d] == outcome.bundle[d] for d in RR.DOCS)
    assert out["part_c"] == out["banner"] + "\n\n" + out["c_body"]
    assert out["warnings"] == outcome.bundle["warnings"]


SCRUBBED = {
    # Older drafts printed a quote over 200 characters or a malformed line ID before scrub.
    "long_quote": [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "r" * 201)],
    "malformed_line_id": [F._cite("L004", "ramipril 5mg OD"),
                          dict(F._cite("L005", "ramipril 2.5mg OD"), lines=["L5"])],
}


@pytest.mark.parametrize("name", sorted(SCRUBBED))
def test_when_the_stored_units_cannot_reproduce_the_documents_the_gate_fails_closed(gate, fake_ddb, name):
    app, outcome = gate(contradiction=SCRUBBED[name])
    # What is stored of the second line, read where it is stored (Codex re-check 3 on PR #34, finding 10, P3): "[L5]" is
    # how a document prints a line id, and the stored JSON writes it ["L5"], so a search of it for "[L5]" finds nothing.
    stored = outcome.stored["units"]["facts"]["contradictions"][0]["cites"][1]
    assert (stored["lines"], stored["quote"]) == ((["L005"], "") if name == "long_quote" else (["[withheld]"], ""))
    # ... and nowhere else in what is stored (Codex re-check 4 on PR #34, finding 6, P3: re-check 3 lost this half): a copy
    # in another field would be kept with the generation and seen by no check of the place above. Each is searched for as
    # the stored JSON writes it, and part of the quote is as much a leak as the whole.
    whole = json.dumps(outcome.stored["units"])
    assert ("r" * 100 if name == "long_quote" else '"L5"') not in whole
    printed = "r" * 201 if name == "long_quote" else "[L5]"
    assert printed not in view(app)["units"]["part_a"]["text"]
    # Recreate the earlier release with matching document hashes. Only a fresh render
    # from the stored units can detect the mismatch. New generations agree with scrub.
    row = F.res_row(fake_ddb)
    hashes = json.loads(row["output_sha256_json"]["S"])
    old = "- " + " / ".join(f'[{c["lines"][0]}] "{c["quote"]}"' for c in SCRUBBED[name])
    current = AS.contradictions(outcome.stored["units"]["facts"], [])[0]["line"]
    for doc in ("part_a", "part_b"):
        text = outcome.bundle[doc].replace(current, old)
        assert printed in text
        row[RR.DOC_ATTRIBUTE[doc]] = {"S": text}
        hashes[doc] = RR.sha256_text(text)
    row["output_sha256_json"] = {"S": json.dumps(hashes)}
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
    assert call(app, "POST", _valid(view(app)))[0] == 201        # the partner: the change is what was refused


@pytest.mark.parametrize("raw,status", [("{not json", 400), ("[1, 2]", 400), ("", 400),
                                        ('{"unit":"' + "x" * 200_001 + '"}', 413)])
def test_a_body_that_is_not_a_json_object_or_is_too_large(gate, raw, status):
    app, _ = gate()
    evt = http_api_event(F.USER, body=raw, method="POST", path="/x", path_params={"id": F.JOB})
    evt.update(F.contract_query(app))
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


# =================================================================================================
# Codex round 1 on PR #21 (4 Dec 2026). Each block states the CLASS it closes, then covers it.
# =================================================================================================

# --- finding 1 ----------------------------------------------------------------------------------
# CLASS: a document decision whose final text depended on step content that has since changed,
# where the document's own rendered hash cannot show it. Members: an EDITED document (its final
# text is not the rendered text) after ANY change to the content of 5a or 5b. Not members: a
# rejection or a document accepted unchanged outside B, and a
# step decision that changes no content (accepted again, rejected, or an edit equal to what is
# there).

PARACETAMOL_IN_B = "- Paracetamol 1g QDS — CONTINUED\n\nGP ACTIONS:"


def _b_decided(app, how):
    """Both step units decided, then PART B decided `how`. Returns the view."""
    v = through_steps(app)
    if how == "edited":           # the clinician types the continued medicine and its dose into the letter
        text = v["units"]["part_b"]["text"].replace("\nGP ACTIONS:", "\n" + PARACETAMOL_IN_B, 1)
        status, v = post(app, v, "part_b", "edit", {"text": text})
    else:
        status, v = post(app, v, "part_b", "accept" if how == "accepted_unchanged" else "reject")
    assert status == 201 and v["units"]["part_b"]["state"]["action"] == how
    return v


def _step_event(app, v, event):
    if event == "5a_dose_corrected":          # changes A and C; PART B's rendered text stays the same
        edit = confirm_all(v)
        edit["entries"][3]["dose"] = "500mg"
        return post(app, v, U5A, "edit", edit)
    if event == "5a_same_content_sent_again":
        return post(app, v, U5A, "edit", confirm_all(v))
    if event == "5a_accepted_again":
        return post(app, v, U5A, "accept")
    if event == "5b_accepted_again":
        return post(app, v, U5B, "accept")
    if event == "5b_rejected":
        return post(app, v, U5B, "reject")
    raise AssertionError(event)


def test_codex_case_a_dose_typed_into_part_b_does_not_survive_the_dose_being_corrected_in_5a(gate, fake_ddb):
    app, _ = gate()
    v = _b_decided(app, "edited")
    assert "Paracetamol 1g QDS" in v["units"]["part_b"]["final_text"]
    b_rendered = v["units"]["part_b"]["text"]
    status, v2 = _step_event(app, v, "5a_dose_corrected")
    assert status == 201
    assert v2["units"]["part_b"]["text"] == b_rendered and v2["units"]["part_b"]["sha256"] == v["units"]["part_b"]["sha256"]
    assert v2["units"]["part_b"]["state"] is None and v2["units"]["part_b"]["final_text"] is None
    assert v2["units"]["part_b"]["can_release"] is False
    # and it stays gone: on a fresh read, and the generation cannot flip without PART B decided again
    assert view(app)["units"]["part_b"]["state"] is None
    for doc in ("part_a", "part_c"):
        status, v2 = post(app, v2, doc, "accept")
        assert status == 201
    assert v2["finalised"] is False and F.gen_row(fake_ddb)["draft"] == {"BOOL": True}
    assert all(v2["units"][d]["can_release"] is False for d in RR.DOCS)
    assert "1g" not in json.dumps([v2["units"][d]["final_text"] for d in RR.DOCS])
    status, v3 = post(app, v2, "part_b", "accept")
    assert status == 201 and v3["finalised"] is True and v3["units"]["part_b"]["state"]["seq"] == 2


@pytest.mark.parametrize("how,event,kept", [
    ("edited", "5a_dose_corrected", False),
    ("edited", "5a_same_content_sent_again", True),
    ("edited", "5a_accepted_again", True),
    ("edited", "5b_accepted_again", True),
    ("edited", "5b_rejected", True),
    ("accepted_unchanged", "5a_dose_corrected", False),      # a count does not identify the medicines
    ("rejected", "5a_dose_corrected", True),
    ("accepted_unchanged", "5a_accepted_again", True),
])
def test_an_edited_document_is_dropped_by_any_step_content_change_and_only_by_that(
        gate, fake_ddb, how, event, kept):
    app, _ = gate()
    v = _b_decided(app, how)
    status, v2 = _step_event(app, v, event)
    assert status == 201
    assert (v2["units"]["part_b"]["state"] is not None) is kept
    assert (view(app)["units"]["part_b"]["state"] is not None) is kept


@pytest.mark.parametrize("doc", RR.DOCS)
def test_an_edited_document_is_dropped_when_5b_changes_and_so_is_every_other(gate, fake_ddb, doc):
    app, _ = gate()
    v = through_steps(app)
    text = v["units"][doc]["text"].replace("1 week", "7 days")
    status, v = post(app, v, doc, "edit", {"text": text})
    assert status == 201 and v["units"][doc]["state"]["action"] == "edited"
    status, v = post(app, v, U5B, "edit", {"advice": "Rest and drink plenty of fluids."})
    assert status == 201 and [v["units"][d]["state"] for d in RR.DOCS] == [None, None, None]


def test_a_stored_edited_decision_with_no_record_of_the_step_content_is_not_a_decision(gate, fake_ddb):
    """The rule is one function, applied on every read as well: an edited document whose
    record does not say which step content it was decided against fails closed.

    HOW it fails closed changed at Codex re-check 2 on PR #24 (P2 3; the author's ruling of 12
    Dec 2026). A decision that is well formed and whose hashes are behind is dropped with its
    text, as before. One that is NOT a decision as this function stores it — no `steps`, an
    action the record does not know — has a final text stored under it, and a text under
    nothing closes the review (409 not_reviewable). It used to be dropped silently too."""
    app, _ = gate()
    v = _b_decided(app, "edited")
    state = json.loads(F.res_row(fake_ddb)["review_json"]["S"])
    assert state["units"]["part_b"]["steps"] == [v["units"][U5A]["sha256"], v["units"][U5B]["sha256"]]
    behind = json.loads(json.dumps(state))
    behind["units"]["part_b"].update(steps=["0" * 64, state["units"]["part_b"]["steps"][1]])
    F.res_row(fake_ddb)["review_json"] = {"S": json.dumps(behind)}
    now = view(app)
    assert now["units"]["part_b"]["state"] is None and now["units"]["part_b"]["final_text"] is None
    for change in (lambda d: d.pop("steps"), lambda d: d.update(action="approved")):
        broken = json.loads(json.dumps(state))
        change(broken["units"]["part_b"])
        F.res_row(fake_ddb)["review_json"] = {"S": json.dumps(broken)}
        assert call(app, "GET")[:2] == (409, {"ok": False, "error": "not_reviewable"})


def test_a_stored_decision_whose_action_the_record_does_not_know_and_that_holds_no_text_is_dropped(gate, fake_ddb):
    """The other half of the rule above, which that test held before re-check 2 moved its case to
    the 409: `is_current` does not take an action the record does not know. Where no final text is
    stored under such a decision — a step unit's, or a document's with no text — it is dropped as
    not current, and the unit is undecided again. It is never held as a decision."""
    app, _ = gate()
    v = _b_decided(app, "edited")
    state = json.loads(F.res_row(fake_ddb)["review_json"]["S"])
    for unit in (U5A, U5B):
        broken = json.loads(json.dumps(state))
        broken["units"][unit]["action"] = "approved"
        F.res_row(fake_ddb)["review_json"] = {"S": json.dumps(broken)}
        now = view(app)
        assert now["units"][unit]["state"] is None
        other = U5B if unit == U5A else U5A
        assert now["units"][other]["state"] == v["units"][other]["state"]
    broken = json.loads(json.dumps(state))
    broken["units"]["part_b"]["action"] = "approved"
    del broken["finals"]["part_b"]
    F.res_row(fake_ddb)["review_json"] = {"S": json.dumps(broken)}
    now = view(app)
    assert now["units"]["part_b"]["state"] is None and now["units"]["part_b"]["final_text"] is None


# --- finding 2 ----------------------------------------------------------------------------------
# CLASS: a value the caller sent, repeated in a response body or a log line before the server has
# shown it to be the caller's own generation. Members: the id in the path — malformed, of the right
# shape but unknown, or another user's — on every method and on both endpoints; and the request id
# when it is not API Gateway's shape. After the GEN# row is read under the caller's key, the job
# id is the caller's own and a log may name it.

UNOWNED = {
    "words_and_a_date": f"{F.SENTINEL_LABEL} Zyxa Quvalim 01-02-1950",
    "digits": "7770001111",
    "right_shape_unknown": "ZYXQVVZYXQVVZYXQVVZYXQVVZY",
    "padded_real_id": f" {F.JOB} ",
    "path_tricks": "../../" + F.SENTINEL_LABEL,
}


def _echoes(value: str, responses, caplog) -> list[str]:
    found = [f"body of {r['statusCode']}" for r in responses if value.strip() in r["body"]]
    if value.strip() in caplog.text:
        found.append("log")
    return found


def _all_methods(app, job, user=F.USER):
    good = {"unit": U5B, "action": "accept", "review_rev": 0, "base_sha256": "0" * 64}
    return [call(app, "GET", job=job, user=user)[2], call(app, "POST", good, job=job, user=user)[2],
            call(app, "POST", {"unit": job}, job=job, user=user)[2], call(app, "PUT", job=job, user=user)[2]]


@pytest.mark.parametrize("name", sorted(UNOWNED))
def test_an_id_that_is_not_the_callers_generation_is_never_repeated_in_a_body_or_a_log(
        gate, fake_ddb, load_status, caplog, name):
    app, _ = gate()
    value = UNOWNED[name]
    with caplog.at_level("DEBUG"):
        responses = _all_methods(app, value)
        evt = http_api_event(F.USER, method="GET", path="/generations/{id}", path_params={"id": value})
        responses.append(load_status().lambda_handler(evt, None))
    assert _echoes(value, responses, caplog) == []
    assert [json.loads(r["body"]) for r in (responses[0], responses[1], responses[4])] == [GONE, GONE, GONE]
    assert REQUEST_ID in caplog.text and "review_refused" in caplog.text     # real refusal lines were read


def test_another_users_real_job_id_is_not_logged_or_returned_to_them(gate, fake_ddb, load_status, caplog):
    app, _ = gate()
    with caplog.at_level("DEBUG"):
        responses = _all_methods(app, F.JOB, user=F.OTHER_USER)
        evt = http_api_event(F.OTHER_USER, method="GET", path="/generations/{id}", path_params={"id": F.JOB})
        responses.append(load_status().lambda_handler(evt, None))
    assert _echoes(F.JOB, responses, caplog) == []


def test_the_echo_check_can_fire_positive_control(gate, fake_ddb, caplog, monkeypatch):
    app, _ = gate()
    value = UNOWNED["right_shape_unknown"]
    real_get = app._get_item

    def leaky_get(table, sub, sk):
        app.logger.info(json.dumps({"event": "lookup", "sk": sk}))       # a log line with the path value
        return real_get(table, sub, sk)
    monkeypatch.setattr(app, "_get_item", leaky_get)
    monkeypatch.setattr(app, "NOT_FOUND_BODY", dict(app.NOT_FOUND_BODY, job_id=value))   # and an echoing body
    with caplog.at_level("DEBUG"):
        responses = [call(app, "GET", job=value)[2]]
    assert _echoes(value, responses, caplog) == ["body of 404", "log"]


def test_once_the_generation_is_the_callers_own_a_refusal_log_names_it(gate, fake_ddb, caplog):
    app, _ = gate()
    v = view(app)
    with caplog.at_level("INFO"):
        caplog.clear()
        assert post(app, v, "part_a", "accept")[0] == 409                 # unit_order: after the load
        owned = [json.loads(r.getMessage()) for r in caplog.records if "review_refused" in r.getMessage()]
        caplog.clear()
        call(app, "POST", {"unit": "nonsense"})                           # 400: before the load
        not_yet = [json.loads(r.getMessage()) for r in caplog.records if "review_refused" in r.getMessage()]
    assert owned == [{"event": "review_refused", "request_id": REQUEST_ID, "job_id": F.JOB, "method": "POST",
                      "code": "unit_order", "latency_ms": owned[0]["latency_ms"]}]
    assert "job_id" not in not_yet[0] and not_yet[0]["request_id"] == REQUEST_ID


@pytest.mark.parametrize("rid", [f"{F.SENTINEL_LABEL} Zyxa Quvalim", "x" * 65, "", None, ["a"], {"a": 1}, 7])
def test_a_request_id_that_is_not_api_gateways_shape_is_not_logged(gate, fake_ddb, caplog, rid):
    app, _ = gate()
    with caplog.at_level("DEBUG"):
        call(app, "GET", job="not-a-ulid", request_id=rid)
        call(app, "GET", request_id=rid)
    assert '"request_id": "unavailable"' in caplog.text
    if isinstance(rid, str) and rid:
        assert rid not in caplog.text


def test_an_unexpected_method_is_logged_as_other_never_as_sent(gate, fake_ddb, caplog):
    app, _ = gate()
    with caplog.at_level("DEBUG"):
        status, body, _ = call(app, F.SENTINEL_LABEL)
    assert (status, body) == (405, {"ok": False, "error": "method_not_allowed"})
    assert F.SENTINEL_LABEL not in caplog.text and '"method": "other"' in caplog.text
    assert F.JOB not in caplog.text                 # refused before the generation was loaded


# --- finding 3 ----------------------------------------------------------------------------------
# CLASS: fixed safety text that code rendered into a document and that a whole-document edit
# removes or alters. Members ruled on (CSO, 4 Dec 2026): PART C's pinned seek-help line and its
# translation header; the contradictions block in PART A and in PART B; PART A's RESUSCITATION
# STATUS box. "Removed or altered" has three shapes: the block deleted, a word of it changed,
# text added to one of its lines. And the check is on the text that would be released: after
# the banner is removed.

def _all_blocks(gate):
    """A generation that renders every block in the class, with both step units decided."""
    app, _ = gate(contradiction=CONFLICT, language=True, advice=True, held=True, resus_documented=True)
    return app, through_steps(app)


ALL_BLOCKS = {
    "part_a": ["identifiers_line", "language_line", "contradictions", "resuscitation_status", "medications",
               "safety_net", "held_back"],
    "part_b": ["re_line", "contradictions", "resuscitation_status", "medications", "safety_net", "sign_off",
               "held_back"],
    "part_c": ["translation_header", "medications", "pinned_line", "safety_net"],
}
REQUIRED = [(doc, block) for doc, blocks in ALL_BLOCKS.items() for block in blocks]


def _block_lines(app, doc, block):
    """The lines the gate requires for one block, read from the gate itself. What those
    lines ARE is pinned separately, by test_each_required_block_is_the_text_code_rendered."""
    st = app._load(F.USER, F.JOB, {})
    return next(b["lines"] for b in st.render["required"][doc] if b["block"] == block)


def _names_of(v, doc):
    """The fixed words of the blocks the view says a document must keep, in the view's order. (Since W10 PR
    B2 each comes with its line range: tests/test_review_blocks.py.)"""
    return [b["block"] for b in v["units"][doc]["required_blocks"]]


def _told(v, doc, block):
    """The detail of a refusal that names one block (W10 PR B2): its fixed word and its place in the view's
    list. Every review here was changed (a marked medicine confirmed, at the least), so that is all a refusal
    says (ruling D; S9 and S10 are in tests/test_review_blocks.py)."""
    return {"block": block, "at": _names_of(v, doc).index(block)}


def test_the_view_names_the_blocks_each_document_must_keep(gate):
    app, v = _all_blocks(gate)
    assert {d: _names_of(v, d) for d in RR.DOCS} == ALL_BLOCKS
    assert set(b for blocks in ALL_BLOCKS.values() for b in blocks) == set(RR.BLOCK_NAMES)


def test_each_required_block_is_the_text_code_rendered(gate):
    """Written out by hand for the invented generation, so the list is not only what the
    code says it is. After both step units are decided: no mark is left on a medicine."""
    from pipeline import render as RN
    app, v = _all_blocks(gate)
    meds_a = ["MEDICATIONS:", "- Amoxicillin 500mg TDS — NEW", "- Ramipril 2.5mg OD — DECREASED (was 5mg)",
              "- Zyxoprine 10mg ON — CONTINUED", "- Paracetamol 1g QDS — CONTINUED"]
    advice_ab = ["SAFETY NET:", '- "return to A&E if breathing gets worse" [L007]', "", SN.AB_PINNED_LABEL,
                 SN.ADULT_LINE]
    conflict = [AS.CONFLICT_HEAD, '- [L004] "ramipril 5mg OD" / [L005] "ramipril 2.5mg OD"']
    resus = ["RESUSCITATION STATUS", "For resuscitation (documented)."]
    expected = {
        ("part_a", "identifiers_line"): ["PATIENT IDENTIFIERS: not extracted — confirm from the patient record"],
        ("part_a", "language_line"): [AS.LANGUAGE_LINE.format(ids="L008")],
        ("part_a", "contradictions"): conflict, ("part_b", "contradictions"): conflict,
        ("part_a", "resuscitation_status"): resus, ("part_b", "resuscitation_status"): resus,
        ("part_a", "medications"): meds_a,
        ("part_b", "medications"): ["MEDICATIONS:", "- Amoxicillin 500mg TDS — NEW",
                                    "- Ramipril 2.5mg OD — DECREASED (was 5mg)",
                                    "Continued unchanged: 2 medicines — full list in the discharge summary."],
        ("part_c", "medications"): ["Your medicines", "- Amoxicillin 500mg three times a day — new medicine",
                                    "- Ramipril 2.5mg once a day — dose lowered (was 5mg)",
                                    "- Zyxoprine 10mg at night — keep taking as before",
                                    "- Paracetamol 1g four times a day — keep taking as before"],
        ("part_a", "safety_net"): advice_ab, ("part_b", "safety_net"): advice_ab,
        ("part_c", "safety_net"): ["Advice and getting help", "return to A&E if breathing gets worse", "",
                                   SN.ADULT_LINE],
        ("part_c", "pinned_line"): [SN.ADULT_LINE],
        ("part_c", "translation_header"): [RN.TRANSLATION_HEADER["adult"]],
        ("part_a", "held_back"): ["TREATMENT:", AS.HELD_BACK_LINE],
        ("part_b", "held_back"): ["GP ACTIONS:", AS.HELD_BACK_LINE],
        ("part_b", "re_line"): ["Re: patient identifiers not extracted — confirm from the patient record"],
        ("part_b", "sign_off"): ["Yours sincerely,", "[Responsible clinician — name, grade, contact — to be completed]"],
    }
    assert set(expected) == set(REQUIRED)
    for (doc, block), lines in expected.items():
        assert _block_lines(app, doc, block) == lines, (doc, block)
        assert "\n".join(lines) in v["units"][doc]["text"]


def test_a_block_the_generated_document_does_not_have_is_not_required(gate, fake_ddb):
    app, _ = gate()                              # no conflict, no language need, nothing held, no box in B
    v = through_steps(app)
    assert {d: _names_of(v, d) for d in RR.DOCS} == {
        "part_a": ["identifiers_line", "resuscitation_status", "medications", "safety_net"],
        "part_b": ["re_line", "medications", "safety_net", "sign_off"],
        "part_c": ["medications", "pinned_line", "safety_net"]}
    status, v = post(app, v, "part_c", "edit", {"text": v["units"]["part_c"]["text"].replace("1 week", "7 days")})
    assert status == 201                         # no translation header was there to keep


@pytest.mark.parametrize("doc,block", REQUIRED)
@pytest.mark.parametrize("damage", ["deleted", "a_word_changed", "text_added_to_a_line",
                                    "text_added_before_its_first_line"])
def test_a_document_edit_that_removes_or_alters_a_required_block_is_refused(gate, fake_ddb, doc, block, damage):
    app, v = _all_blocks(gate)
    text, lines = v["units"][doc]["text"], _block_lines(app, doc, block)
    if (doc, block) == ("part_c", "safety_net"):
        lines = lines[:2]            # its heading and the advice; its last line is the pinned line,
    fixed = "\n".join(lines)        # which has its own name and is damaged in its own case
    assert text.count(fixed) == 1
    if damage == "deleted":
        edited = text.replace(fixed, "Removed by the editor.")
    elif damage == "a_word_changed":
        word = fixed.split()[-1]
        edited = text.replace(fixed, fixed[:fixed.rindex(word)] + "otherwise")
    elif damage == "text_added_to_a_line":
        edited = text.replace(fixed, fixed + " Unless told otherwise.")
    else:
        edited = text.replace(fixed, "Note: " + fixed)
    before = snapshot(fake_ddb)
    status, body = post(app, v, doc, "edit", {"text": edited})
    assert (status, body) == (422, {"ok": False, "error": "required_block_missing", "detail": _told(v, doc, block)})
    assert fake_ddb.items == before


def test_nothing_can_be_typed_into_the_lines_that_are_completed_in_the_record(gate, fake_ddb):
    """Plan decision j: the identifiers line and PART B's "Re:" line and sign-off are
    completed in the patient record. Refusing an edit here also keeps a patient
    identifier out of the text this system stores."""
    app, _ = gate()
    v = through_steps(app)
    a, b = v["units"]["part_a"]["text"], v["units"]["part_b"]["text"]
    typed = f"{F.SENTINEL_LABEL} Zyxa Quvalim 01-02-1950"
    for doc, edited, block in (
            ("part_a", a.replace("not extracted — confirm from the patient record", typed), "identifiers_line"),
            ("part_b", b.replace("Re: patient identifiers not extracted — confirm from the patient record",
                                 "Re: " + typed), "re_line"),
            ("part_b", b.replace("[Responsible clinician — name, grade, contact — to be completed]",
                                 "Dr Zyxa Quvalim, FY1, bleep 0000"), "sign_off")):
        status, body = post(app, v, doc, "edit", {"text": edited})
        assert (status, body["detail"]) == (422, _told(v, doc, block))
    assert F.SENTINEL_LABEL not in json.dumps(F.res_row(fake_ddb)) and "Quvalim" not in json.dumps(F.res_row(fake_ddb))


def test_the_marks_and_not_documented_in_prose_and_header_fields_can_be_edited(gate, fake_ddb):
    """Not in the class: these are what the review exists to resolve."""
    app, _ = gate(unverified_treatment=True)
    v = through_steps(app)
    a = v["units"]["part_a"]["text"]
    assert "Treated with an oral antibiotic.\n" + AS.UNVERIFIED_MARK in a
    edited = (a.replace("Treated with an oral antibiotic.\n" + AS.UNVERIFIED_MARK, "Treated with oral amoxicillin.")
              .replace("SPECIALTY: Not documented", "SPECIALTY: Respiratory medicine")
              .replace("ALLERGIES:\nNot documented", "ALLERGIES:\nNone known")
              .replace("AGE / SEX: 58-year-old woman", "AGE / SEX: 58F"))
    status, v2 = post(app, v, "part_a", "edit", {"text": edited})
    assert status == 201 and v2["units"]["part_a"]["final_text"] == edited
    assert changed(fake_ddb, "part_a", 1)["sections_changed"] == ["header", "treatment", "allergies"]


@pytest.mark.parametrize("status_word", ["not_documented", "referenced_not_listed"])
def test_part_c_cannot_be_final_while_5a_says_the_medicines_are_not_listed(gate, fake_ddb, status_word):
    """A consequence of the class: PART C's medicines box is rendered from 5a, and for
    these two statuses it is a note to the clinician ("add them before this leaflet is
    given"). It cannot be deleted from PART C and it cannot be released in it. The way
    through is 5a: list the medicines, or say none are required."""
    recon = F.reconciliation(status_word)
    recon["reconciliation"] = []
    app, _ = gate(recon=recon)
    v = view(app)
    _, v = post(app, v, U5A, "accept")
    status, v = post(app, v, U5B, "accept")
    assert status == 201 and v["documents_open"] is True
    c = v["units"]["part_c"]["text"]
    from pipeline import render as RN
    assert RN.STATUS_LINES[status_word] in c
    assert post(app, v, "part_c", "accept")[1]["error"] == "clinician_note_in_part_c"
    status, body = post(app, v, "part_c", "edit", {"text": c.replace(RN.STATUS_LINES[status_word], "None.")})
    assert (status, body["detail"]) == (422, _told(v, "part_c", "medications"))
    status, v = post(app, v, U5A, "edit", {"discharge_status": "none_required", "entries": []})
    assert status == 201
    status, v = post(app, v, "part_c", "accept")
    assert status == 201 and RN.REVIEW_STATUS_LINES["none_required"] in v["units"]["part_c"]["final_text"]


@pytest.mark.parametrize("doc", RR.DOCS)
def test_the_prose_around_the_required_blocks_can_still_be_edited(gate, fake_ddb, doc):
    app, v = _all_blocks(gate)
    text = v["units"][doc]["text"]
    edited = text.replace("1 week", "7 days") + "\nAdded by the reviewing clinician.\n"
    assert edited != text
    status, v2 = post(app, v, doc, "edit", {"text": edited})
    assert status == 201 and v2["units"][doc]["state"]["action"] == "edited"
    for d, block in REQUIRED:
        if d == doc:
            assert "\n".join(_block_lines(app, doc, block)) in v2["units"][doc]["final_text"]


@pytest.mark.parametrize("text", ["{banner}", "{banner}\n", "{banner}\n\n   \n", "{banner}\n\n\t\n"])
def test_a_part_c_edit_that_is_only_the_banner_is_not_a_blank_document(gate, fake_ddb, text):
    """The blank check runs on what would be released, after the banner is taken off."""
    app, _ = gate()
    v = through_steps(app)
    before = snapshot(fake_ddb)
    status, body = post(app, v, "part_c", "edit", {"text": text.format(banner=v["units"]["part_c"]["banner"])})
    assert (status, body["error"]) == (422, "edit_invalid")
    assert fake_ddb.items == before


def test_part_c_without_its_pinned_line_is_refused_even_when_nothing_else_is_wrong(gate, fake_ddb):
    app, _ = gate()
    v = through_steps(app)
    text = v["units"]["part_c"]["text"].replace(SN.ADULT_LINE, "Come back if you are worried.")
    status, body = post(app, v, "part_c", "edit", {"text": text})
    assert (status, body["detail"]) == (422, _told(v, "part_c", "pinned_line"))
    assert not any("#part_c#" in sk for sk in F.rev_rows(fake_ddb))


# --- finding 4 ----------------------------------------------------------------------------------
# CLASS: generated text presented beside a flag that reads as "reviewed", without saying the text
# is the unreviewed generated draft. Members: the status endpoint's `outputs` whenever it has
# them (before a review, and after one whatever was decided); the review view's `text`.

def test_after_a_flip_with_a_rejected_and_an_edited_document_the_status_endpoint_labels_its_outputs(
        gate, fake_ddb, load_status):
    app, outcome = gate()
    v = through_steps(app)
    _, v = post(app, v, "part_a", "reject")
    edited_b = v["units"]["part_b"]["text"].replace("1 week", f"3 days {F.SENTINEL_LABEL}")
    _, v = post(app, v, "part_b", "edit", {"text": edited_b})
    status, v = post(app, v, "part_c", "accept")
    assert status == 201 and v["finalised"] is True
    evt = http_api_event(F.USER, method="GET", path="/generations/{id}", path_params={"id": F.JOB})
    status_app = load_status()
    metadata = json.loads(status_app.lambda_handler(evt, None)["body"])
    assert metadata["draft"] is False and "outputs" not in metadata and "outputs_label" not in metadata
    evt.update(rawQueryString="include=unreviewed_generated_draft",
               queryStringParameters={"include": "unreviewed_generated_draft"})
    resp = status_app.lambda_handler(evt, None)
    body = json.loads(resp["body"])
    assert body["draft"] is False                                    # the row says reviewed ...
    assert body["outputs_label"] == "unreviewed_generated_draft"     # ... and the text says what it is
    assert body["review_path"] == f"/generations/{F.JOB}/review"
    assert body["outputs"] == {"summary": outcome.bundle["part_a"], "gp_letter": outcome.bundle["part_b"],
                               "patient": outcome.bundle["part_c"]}  # the worker's originals, as before
    assert F.SENTINEL_LABEL not in resp["body"]                      # never the edited text
    assert "final_text" not in resp["body"] and "can_release" not in resp["body"]


def test_every_document_text_in_the_review_view_carries_the_same_label(gate):
    app, _ = gate()
    for v in (view(app), finalise(app)):
        assert [v["units"][d]["text_label"] for d in RR.DOCS] == ["unreviewed_generated_draft"] * 3
    assert app.DRAFT_LABEL == "unreviewed_generated_draft"
    # one word on both endpoints
    assert 'OUTPUTS_LABEL = "unreviewed_generated_draft"' in (F.ROOT / "src" / "status" / "app.py").read_text()


# --- finding 5 ----------------------------------------------------------------------------------
# CLASS: a final 5a content whose discharge status and entries cannot both be true, reached by an
# edit OR by accepting what was generated. The table is every status against every kind of list.
# "Active" is any tag but stopped / withheld (5a's own rule).

def _entries(kind, v):
    rows = rows_of(v)
    if kind == "none":
        return []
    if kind == "not_active":
        return [dict(rows[1], tag="stopped"), dict(rows[2], tag="withheld")]
    if kind == "one_active":
        return [dict(rows[1], tag="stopped"), rows[0]]
    return rows


REFUSED_CELLS = {       # status -> the kinds of list it cannot stand with, and why (CSO, 4 Dec 2026)
    ("none_required", "one_active"): ("active_entry_under_no_list", [1]),
    ("none_required", "all_four"): ("active_entry_under_no_list", [0, 1, 2, 3]),
    ("not_documented", "one_active"): ("active_entry_under_no_list", [1]),
    ("not_documented", "all_four"): ("active_entry_under_no_list", [0, 1, 2, 3]),
    ("listed", "none"): ("listed_without_entries", []),       # an empty list under "listed" is ambiguous
}


@pytest.mark.parametrize("status_word", ["listed", "referenced_not_listed", "none_required", "not_documented"])
@pytest.mark.parametrize("kind", ["none", "not_active", "one_active", "all_four"])
def test_a_discharge_status_that_contradicts_its_list_is_refused(gate, fake_ddb, status_word, kind):
    """All sixteen cells. referenced_not_listed contradicts nothing, with entries or without."""
    app, _ = gate()
    v = view(app)
    rows = _entries(kind, v)
    before = snapshot(fake_ddb)
    status, body = post(app, v, U5A, "edit", {"discharge_status": status_word, "entries": rows})
    if (status_word, kind) in REFUSED_CELLS:
        reason, entries = REFUSED_CELLS[(status_word, kind)]
        assert (status, body) == (409, {"ok": False, "error": "status_contradicts_entries",
                                        "detail": {"reason": reason, "entries": entries}})
        assert fake_ddb.items == before
    else:
        assert status == 201, body
        raw = rev(fake_ddb, U5A, 1)["rev_changed"]["S"]
        assert json.loads(raw)["status_changed"] is (status_word != "listed")
        # the audit item says THAT the status changed, never which status
        assert not any(w in raw for w in ("none_required", "not_documented", "not_listed", '"listed"'))


@pytest.mark.parametrize("status_word,entries,detail", [
    ("none_required", 1, {"reason": "active_entry_under_no_list", "entries": [0]}),
    ("not_documented", 1, {"reason": "active_entry_under_no_list", "entries": [0]}),
    ("listed", 0, {"reason": "listed_without_entries", "entries": []}),
])
def test_a_generated_contradiction_cannot_be_accepted_as_it_stands(gate, fake_ddb, status_word, entries, detail):
    """The same class by the other door: nothing is marked, so only this rule stops the accept."""
    recon = F.reconciliation(status_word)
    recon["reconciliation"] = recon["reconciliation"][:entries]      # clean entries only (or none)
    app, outcome = gate(recon=recon)
    v = view(app)
    assert v["units"][U5A]["unresolved"] == []
    refused = (409, {"ok": False, "error": "status_contradicts_entries", "detail": detail})
    assert post(app, v, U5A, "accept") == refused
    assert post(app, v, U5A, "edit", confirm_all(v)) == refused      # sent back unchanged: still refused
    assert not F.rev_rows(fake_ddb)
    fixed = "listed" if entries else "none_required"
    status, v2 = post(app, v, U5A, "edit", dict(confirm_all(v), discharge_status=fixed))
    assert status == 201 and v2["units"][U5A]["state"] == {"action": "edited", "seq": 1}
    from pipeline import render as RN
    if entries:
        assert RN.STATUS_LINES[status_word] not in v2["units"]["part_c"]["text"]
    else:
        assert RN.REVIEW_STATUS_LINES["none_required"] in v2["units"]["part_c"]["text"]


def test_referenced_not_listed_with_entries_is_allowed_by_accept_too(gate, fake_ddb):
    recon = F.reconciliation("referenced_not_listed")
    recon["reconciliation"] = recon["reconciliation"][:1]
    app, _ = gate(recon=recon)
    status, v = post(app, view(app), U5A, "accept")
    assert status == 201 and v["units"][U5A]["state"]["action"] == "accepted_unchanged"


# --- finding 6 ----------------------------------------------------------------------------------
# CLASS: a write that fails for a reason a refresh cannot fix, reported as `stale`. Members: the
# RES# item passing DynamoDB's 400 KB (caught before the write by the combined size, and after it
# by the cancellation reason); and every cancellation this code does not recognise.

def test_the_combined_item_boundary_not_only_the_review_states_own_limit(gate, fake_ddb, monkeypatch):
    app, _ = gate()
    v = view(app)
    start, calls = snapshot(fake_ddb), len(fake_ddb.transact_calls)
    assert post(app, v, U5B, "accept")[0] == 201
    combined = app._item_bytes(F.res_row(fake_ddb))                  # the whole item, as written
    state_bytes = len(F.res_row(fake_ddb)["review_json"]["S"].encode())
    assert state_bytes < 2000 < combined < app.RESULTS_ITEM_MAX_BYTES   # the state is the small part

    def reset():
        fake_ddb.items.clear()
        fake_ddb.items.update(copy.deepcopy(start))
        del fake_ddb.transact_calls[calls:]
    reset()
    monkeypatch.setattr(app, "RESULTS_ITEM_MAX_BYTES", combined)          # exactly at the limit: written
    assert post(app, v, U5B, "accept")[0] == 201
    reset()
    monkeypatch.setattr(app, "RESULTS_ITEM_MAX_BYTES", combined - 1)      # one byte over: refused whole
    assert post(app, v, U5B, "accept") == (413, {"ok": False, "error": "review_state_too_large"})
    assert fake_ddb.items == start and len(fake_ddb.transact_calls) == calls


def test_a_large_worker_item_with_a_small_review_state_is_too_large_not_stale(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    F.res_row(fake_ddb)["warnings_json"] = {"S": json.dumps(["x" * 399_000])}
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "accept") == (413, {"ok": False, "error": "review_state_too_large"})
    assert fake_ddb.items == before and not fake_ddb.transact_calls


CCF, VAL, TXC = "ConditionalCheckFailed", "ValidationError", "TransactionConflict"


@pytest.mark.parametrize("codes,flipping,expected", [
    (["None", VAL], False, (413, "review_state_too_large")),
    ([CCF, VAL], False, (413, "review_state_too_large")),
    (["None", VAL, "None"], True, (413, "review_state_too_large")),
    ([VAL, "None"], False, (500, "review_write_failed")),          # not the item that can grow
    (["None", "None", VAL], True, (500, "review_write_failed")),
    (["None", CCF], False, (409, "stale")),
    ([CCF, CCF], False, (409, "stale")),                           # finding 7: stale takes precedence
    ([CCF, CCF, CCF], True, (409, "stale")),
    (["None", TXC], False, (409, "stale")),
    ([TXC, "None"], False, (409, "stale")),
    ([CCF, "None"], False, (409, "review_record_exists")),         # the isolated REV# collision
    ([CCF, "None", CCF], True, (500, "review_write_failed")),      # not isolated (PR A, follow-up 3; was record_exists)
    (["None", "None", CCF], True, (409, "finalised")),
    (["None", "None"], False, (500, "review_write_failed")),       # cancelled, for no reason given
    (["None", "ThrottlingError"], False, (500, "review_write_failed")),
    (["None", "ProvisionedThroughputExceeded"], False, (500, "review_write_failed")),
    (["None", "ItemCollectionSizeLimitExceeded"], False, (500, "review_write_failed")),
    (["None", "SomethingNew"], False, (500, "review_write_failed")),
    ([], False, (500, "review_write_failed")),
    (["None"], False, (500, "review_write_failed")),
    (["None", "None", "None"], False, (500, "review_write_failed")),   # more reasons than operations
    (["None", CCF], True, (500, "review_write_failed")),               # fewer
])
def test_a_cancelled_transaction_is_read_reason_by_reason_and_is_never_stale_by_default(
        load_review, codes, flipping, expected):
    app = load_review()
    refusal = app._cancelled([{"Code": c} for c in codes], flipping=flipping)
    assert (refusal.status, refusal.code) == expected
    for odd in (None, "x", [None, None], [{"Message": "no code"}, 7]):
        r = app._cancelled(odd, flipping=False)
        assert (r.status, r.code) == (500, "review_write_failed")


def test_dynamodbs_item_size_cancellation_answers_413_and_leaves_nothing(gate, fake_ddb, monkeypatch, caplog):
    app, _ = gate()
    v = view(app)

    def too_large(**kw):
        raise ClientError({"Error": {"Code": "TransactionCanceledException", "Message": "cancelled"},
                           "CancellationReasons": [
                               {"Code": "None"},
                               {"Code": "ValidationError",
                                "Message": "Item size to update has exceeded the maximum allowed size"}]}, "X")
    monkeypatch.setattr(fake_ddb, "transact_write_items", too_large)
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "accept") == (413, {"ok": False, "error": "review_state_too_large"})
    assert fake_ddb.items == before


# --- finding 7 ----------------------------------------------------------------------------------
# CLASS: a request that meets more than one refusal at once; the order decides what the client is
# told. Ruled: behind the stored revision -> stale, first, on the read path and on the cancelled
# write; `finalised` only for a request at the current (final) revision; `review_record_exists`
# only for a REV# collision on its own.

def test_an_identical_retry_is_stale_before_and_after_the_flip(gate, fake_ddb):
    app, _ = gate()
    v0 = view(app)
    status, v1 = post(app, v0, U5B, "accept")
    assert status == 201
    assert post(app, v0, U5B, "accept") == (409, {"ok": False, "error": "stale"})       # a mid-review retry
    _, v = post(app, v1, U5A, "edit", confirm_all(v1))
    for doc in ("part_a", "part_b"):
        _, v = post(app, v, doc, "accept")
    last = v
    status, final = post(app, last, "part_c", "accept")
    assert status == 201 and final["finalised"] is True
    before = snapshot(fake_ddb)
    assert post(app, last, "part_c", "accept") == (409, {"ok": False, "error": "stale"})    # the final one, retried
    assert post(app, final, "part_c", "accept") == (409, {"ok": False, "error": "finalised"})  # at the final revision
    assert post(app, final, "part_c", "accept", base_sha256="0" * 64) == (409, {"ok": False, "error": "finalised"})
    assert fake_ddb.items == before


def test_two_identical_submissions_at_once_the_loser_is_stale_not_record_exists(gate, fake_ddb, monkeypatch):
    app, _ = gate()
    v = view(app)
    key = (F.AUDIT, f"USER#{F.USER}", f"REV#{F.JOB}#{U5B}#01")

    def the_winner_lands_first():
        fake_ddb.items[key] = {"PK": {"S": key[1]}, "SK": {"S": key[2]}}
        F.res_row(fake_ddb)["review_rev"] = {"N": "1"}
    _before_the_write(fake_ddb, monkeypatch, the_winner_lands_first)
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "stale"})


# --- finding 8 ----------------------------------------------------------------------------------
# CLASS: a JSON value of the wrong type, anywhere in a request, reaching code that assumes a type.
# Members: every field of the 5a edit, the advice, a document's text, and the five top-level
# fields — each with an array, an object, a number, a boolean and null. None may be a 5xx.

WRONG = {"array": ["x"], "object": {"x": 1}, "number": 1.5, "boolean": True, "null": None, "string": "x"}
FIELDS_5A = {            # field -> the JSON types that are NOT valid for it
    "discharge_status": ("array", "object", "number", "boolean", "null", "string"),
    "entries": ("object", "number", "boolean", "null", "string"),
    "row": ("array", "number", "boolean", "null", "string"),
    "entry_id": ("array", "object", "number", "boolean", "string"),        # null means "added"
    "drug": ("array", "object", "number", "boolean", "null"),
    "tag": ("array", "object", "number", "boolean", "null", "string"),
    "dose": ("array", "object", "number", "boolean"),
    "route": ("array", "object", "number", "boolean"),
    "frequency": ("array", "object", "number", "boolean"),
    "previous_dose": ("array", "object", "number", "boolean"),
    "previous_frequency": ("array", "object", "number", "boolean"),
    "confirmed": ("array", "object", "number", "null", "string"),
}


@pytest.mark.parametrize("field,kind", [(f, k) for f, kinds in FIELDS_5A.items() for k in kinds])
def test_a_wrong_type_in_any_5a_field_is_422_edit_invalid_never_an_exception(gate, fake_ddb, field, kind):
    app, _ = gate()
    v = view(app)
    edit = confirm_all(v)
    if field in ("discharge_status", "entries"):
        edit[field] = WRONG[kind]
    elif field == "row":
        edit["entries"][1] = WRONG[kind]
    else:
        edit["entries"][1][field] = WRONG[kind]
    before = snapshot(fake_ddb)
    status, body = post(app, v, U5A, "edit", edit)
    assert (status, body["error"]) == (422, "edit_invalid"), (field, kind, body)
    assert fake_ddb.items == before


@pytest.mark.parametrize("unit,key", [(U5A, None), (U5B, "advice"), ("part_a", "text"), ("part_c", "text")])
@pytest.mark.parametrize("kind", ["array", "object", "number", "boolean", "null"])
def test_a_wrong_type_as_the_edit_or_inside_it_is_422_for_every_unit(gate, fake_ddb, unit, key, kind):
    app, _ = gate()
    v = through_steps(app) if unit.startswith("part_") else view(app)
    def send(edit):                              # `"edit": null` must be sent, not left out
        body = {"unit": unit, "action": "edit", "review_rev": v["review_rev"],
                "base_sha256": v["units"][unit]["sha256"], "edit": edit}
        status, out, _ = call(app, "POST", body)
        return status, out.get("error")
    before = snapshot(fake_ddb)
    assert send(WRONG[kind]) == (422, "edit_invalid")                    # as the edit itself
    if key is not None:
        assert send({key: WRONG[kind]}) == (422, "edit_invalid")         # and inside it
    assert fake_ddb.items == before


@pytest.mark.parametrize("field", ["unit", "action", "review_rev", "base_sha256"])
@pytest.mark.parametrize("kind", ["array", "object", "number", "boolean", "null"])
def test_a_wrong_type_in_a_top_level_field_is_400(gate, fake_ddb, field, kind):
    app, _ = gate()
    body = _valid(view(app))
    if field == "review_rev" and kind == "number":
        body[field] = 1.5
    body[field] = WRONG[kind]
    before = snapshot(fake_ddb)
    assert call(app, "POST", body)[:2] == (400, {"ok": False, "error": "bad_request"})
    assert fake_ddb.items == before


def test_anything_the_checks_miss_is_a_fixed_500_never_an_integration_failure(gate, fake_ddb, monkeypatch, caplog):
    """The backstop for the class: an exception no check foresaw becomes one fixed body, the
    log carries the exception's type and never its message, and nothing is written."""
    app, _ = gate()
    v = view(app)

    def boom(*a, **k):
        raise TypeError(f"unhashable type for {F.SENTINEL_LABEL}")
    monkeypatch.setattr(RR, "apply_5a_edit", boom)
    before = snapshot(fake_ddb)
    with caplog.at_level("DEBUG"):
        status, body, resp = call(app, "POST", {"unit": U5A, "action": "edit", "review_rev": 0,
                                                "base_sha256": v["units"][U5A]["sha256"], "edit": {}})
    assert (status, body) == (500, {"ok": False, "error": "review_error"})
    assert resp["headers"]["cache-control"] == "no-store"
    assert fake_ddb.items == before
    assert F.SENTINEL_LABEL not in caplog.text and '"type": "TypeError"' in caplog.text


# =================================================================================================
# W10 follow-ups, PR A (11 Dec 2026; ADR-013 "The review follow-ups, PR A"). Eight items owed by
# PR #21, PR #22 and PR #23, each as its class.
# =================================================================================================

# --- follow-up 1 ----------------------------------------------------------------------------------
# CLASS: a log line that carries an AWS error's free-form text. The review function never did; its
# lookup line now carries API Gateway's request id too, as the other two handlers' lines do.

AWS_FAILURES = {
    "client_error": (ClientError({"Error": {"Code": "ProvisionedThroughputExceededException",
                                            "Message": f"table busy for {F.SENTINEL_LABEL}"}}, "GetItem"),
                     "ProvisionedThroughputExceededException"),
    "botocore_error": (EndpointConnectionError(endpoint_url=f"https://dynamodb.invalid/{F.SENTINEL_LABEL}"),
                       "EndpointConnectionError"),
}


@pytest.mark.parametrize("kind", sorted(AWS_FAILURES))
@pytest.mark.parametrize("table,owned", [(F.AUDIT, False), (F.RESULTS, True)])
def test_a_failed_lookup_logs_the_request_id_and_the_code_and_the_job_only_once_it_is_the_callers(
        gate, fake_ddb, monkeypatch, caplog, kind, table, owned):
    app, _ = gate()
    exc, aws_code = AWS_FAILURES[kind]
    real = fake_ddb.get_item

    def get_item(**kw):
        if kw["TableName"] == table:
            raise exc
        return real(**kw)
    monkeypatch.setattr(fake_ddb, "get_item", get_item)
    with caplog.at_level("DEBUG"):
        caplog.clear()
        assert call(app, "GET")[:2] == (500, {"ok": False, "error": "lookup_failed"})
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.levelname == "ERROR"]
    expected = {"event": "review_lookup_failed", "request_id": REQUEST_ID, "aws_code": aws_code}
    if owned:
        expected["job_id"] = F.JOB
    assert lines == [expected]
    assert F.SENTINEL_LABEL not in caplog.text


# --- follow-up 3 ----------------------------------------------------------------------------------
# CLASS: a combination of cancellation reasons. Every one has exactly ONE answer, written here as a
# grid by hand (the author's table of 11 Dec 2026) and compared cell by cell with the code:
#   E  500 review_write_failed      S  409 stale       L  413 review_state_too_large
#   R  409 review_record_exists     F  409 finalised
# Rows are REV#'s code and columns RES#'s, each in the order None, CCF, VAL, TXC; one grid per
# GEN# code (GEN# reads None when the transaction is not flipping the row).

ORDER4 = ("None", CCF, VAL, TXC)
ANSWER = {"E": (500, "review_write_failed"), "S": (409, "stale"), "L": (413, "review_state_too_large"),
          "R": (409, "review_record_exists"), "F": (409, "finalised")}
GRID = {
    "None": ("E S L S",
             "R S L S",
             "E E E E",
             "S S L S"),
    CCF:    ("F S L S",
             "E S L S",
             "E E E E",
             "S S L S"),
    VAL:    ("E E E E",
             "E E E E",
             "E E E E",
             "E E E E"),
    TXC:    ("S S L S",
             "S S L S",
             "E E E E",
             "S S L S"),
}
CELLS = [(rev, res, gen) for gen in ORDER4 for rev in ORDER4 for res in ORDER4]


def _cell(rev, res, gen):
    return ANSWER[GRID[gen][ORDER4.index(rev)].split()[ORDER4.index(res)]]


def _reasons(*codes):
    return [{"Code": c} for c in codes]


@pytest.mark.parametrize("rev,res,gen", CELLS)
def test_every_combination_of_three_cancellation_reasons_has_the_answer_in_the_grid(load_review, rev, res, gen):
    refusal = load_review()._cancelled(_reasons(rev, res, gen), flipping=True)
    assert (refusal.status, refusal.code) == _cell(rev, res, gen)


@pytest.mark.parametrize("rev,res", [(rev, res) for rev in ORDER4 for res in ORDER4])
def test_every_combination_of_two_cancellation_reasons_has_the_answer_in_the_grid(load_review, rev, res):
    refusal = load_review()._cancelled(_reasons(rev, res), flipping=False)
    assert (refusal.status, refusal.code) == _cell(rev, res, "None")


def test_the_grid_says_what_the_author_ruled():
    answers = {c: _cell(*c) for c in CELLS}
    assert len(CELLS) == 64 and set(answers.values()) == set(ANSWER.values())
    by = lambda code: {c for c, a in answers.items() if a[1] == code}      # noqa: E731
    # review_record_exists only when REV# is the only operation that failed; finalised only GEN#.
    assert by("review_record_exists") == {(CCF, "None", "None")}
    assert by("finalised") == {("None", "None", CCF)}
    # 413 only when RES# is the only operation with a ValidationError.
    assert by("review_state_too_large") == {(rev, VAL, gen) for rev in ORDER4 for gen in ORDER4
                                            if VAL not in (rev, gen)}
    # A ValidationError on REV# or on GEN# is 500, whatever RES# says.
    assert all(answers[c] == ANSWER["E"] for c in CELLS if VAL in (c[0], c[2]))
    # stale: the RES# condition failed, or a conflict anywhere; never beside a ValidationError.
    assert by("stale") == {c for c in CELLS if VAL not in c and (c[1] == CCF or TXC in c)}
    assert answers[("None", "None", "None")] == ANSWER["E"] and answers[(CCF, "None", CCF)] == ANSWER["E"]


UNRECOGNISED = {"missing": {"Message": "no code"}, "null": {"Code": None}, "number": {"Code": 7},
                "empty": {"Code": ""}, "list": {"Code": [CCF]}, "unknown_word": {"Code": "ThrottlingError"},
                "lower_case": {"Code": "none"}, "not_an_object": CCF, "nothing": None}


@pytest.mark.parametrize("name", sorted(UNRECOGNISED))
@pytest.mark.parametrize("position", [0, 1, 2])
@pytest.mark.parametrize("others", ORDER4)
def test_a_reason_without_an_explicit_known_code_is_500_in_any_position_beside_anything(
        load_review, name, position, others):
    """Codex re-check 1: a missing Code used to be read as "this operation did not fail", so a
    reason with no code beside a failed RES# condition answered `stale`."""
    app = load_review()
    for flipping in (False, True):
        reasons = _reasons(*([others] * (3 if flipping else 2)))
        if position >= len(reasons):
            continue
        reasons[position] = UNRECOGNISED[name]
        refusal = app._cancelled(reasons, flipping=flipping)
        assert (refusal.status, refusal.code) == (500, "review_write_failed"), (reasons, flipping)


WRONG_COUNTS = [(False, 0), (False, 1), (False, 3), (False, 4), (True, 0), (True, 1), (True, 2), (True, 4)]


@pytest.mark.parametrize("flipping,count", WRONG_COUNTS)
def test_the_wrong_number_of_reasons_is_500_whatever_the_reasons_say(load_review, flipping, count):
    """CLASS: a list of reasons that is not one per operation (two, or three when the row is
    being flipped). Members: every wrong count from none to one too many, with EVERY combination
    of the four known codes, and with a reason whose code is missing or is not a string in each
    position. Each is 500 review_write_failed.

    Why every combination: the answer is read from a table by the codes that are there. A short
    list compares only its own codes and a long one only its first three, so without the count
    check many of these would be given the answer of a well-formed list (`[CCF, None, None]`
    when not flipping would be review_record_exists). A handful of rows can all be 500 by
    accident; that is how the mutation "the number of reasons is not checked" (PR #21's N33)
    survived until this test."""
    app = load_review()
    assert count != (3 if flipping else 2)
    combinations = list(itertools.product(ORDER4, repeat=count))
    assert len(combinations) == 4 ** count
    for codes in combinations:
        refusal = app._cancelled(_reasons(*codes), flipping=flipping)
        assert (refusal.status, refusal.code) == (500, "review_write_failed"), (codes, flipping)
    for position in range(count):                       # no reason to carry one when there are none
        for others in ORDER4:
            for name in ("missing", "number", "null"):
                reasons = _reasons(*([others] * count))
                reasons[position] = UNRECOGNISED[name]
                refusal = app._cancelled(reasons, flipping=flipping)
                assert (refusal.status, refusal.code) == (500, "review_write_failed"), (reasons, flipping)


def test_the_wrong_count_table_holds_lists_a_well_formed_reading_would_answer_otherwise():
    """The control for the table above: it is not 500 already. Read as a well-formed list (its
    first two or three codes), a third or more of the over-long lists have another answer."""
    for flipping, count in ((False, 3), (False, 4), (True, 4)):
        read_as = [_cell(c[0], c[1], c[2] if flipping else "None") for c in itertools.product(ORDER4, repeat=count)]
        assert sum(1 for a in read_as if a != ANSWER["E"]) * 3 >= len(read_as)
    assert _cell(CCF, "None", "None") == ANSWER["R"] and _cell("None", CCF, "None") == ANSWER["S"]


def test_a_rev_collision_beside_a_refused_flip_is_a_fixed_500_and_writes_nothing(gate, fake_ddb, monkeypatch):
    """Through the handler: the REV# item is there AND the row is already marked reviewed, with the
    revision as it was read. No refresh explains that, so the answer is not review_record_exists."""
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        _, v = post(app, v, doc, "accept")
    key = (F.AUDIT, f"USER#{F.USER}", f"REV#{F.JOB}#part_c#01")

    def both_at_once():
        fake_ddb.items[key] = {"PK": {"S": key[1]}, "SK": {"S": key[2]}}
        F.gen_row(fake_ddb)["draft"] = {"BOOL": False}
    _before_the_write(fake_ddb, monkeypatch, both_at_once)
    status, body = post(app, v, "part_c", "accept")
    assert (status, body) == (500, {"ok": False, "error": "review_write_failed"})
    assert "review_json" in F.res_row(fake_ddb) and F.res_row(fake_ddb)["review_rev"] == {"N": str(v["review_rev"])}


# --- follow-up 5 ----------------------------------------------------------------------------------
# CLASS: a regular-expression check of a caller-supplied value that `$` lets through with a final
# newline. Here: the id in the path, on both endpoints and every method. The fixed 404, before any
# read.

@pytest.mark.parametrize("job", [F.JOB + "\n", "ZYXQVVZYXQVVZYXQVVZYXQVVZY\n", F.JOB + "\r\n"])
def test_an_id_with_a_final_newline_is_the_fixed_404_before_any_read(gate, fake_ddb, load_status, caplog, job):
    app, _ = gate()
    reads = len(fake_ddb.get_calls)
    with caplog.at_level("DEBUG"):
        responses = _all_methods(app, job)
        evt = http_api_event(F.USER, method="GET", path="/generations/{id}", path_params={"id": job})
        responses.append(load_status().lambda_handler(evt, None))
    assert [(r["statusCode"], json.loads(r["body"])) for r in responses] == [(404, GONE)] * 5
    assert len(fake_ddb.get_calls) == reads
    assert _echoes(job, responses, caplog) == []


# --- follow-up 6 ----------------------------------------------------------------------------------
# CLASS: a view whose `advice_text` is not the advice its documents show (Codex re-check 3 on PR #22,
# finding 1; the author's ruling 1 of 6 Dec and answer 2 of 11 Dec 2026). The view is refused:
#   the draft's own 5b ............... 409 advice_not_readable
#   a stored 5b edit, on load ........ 409 not_reviewable
#   at an edit ....................... 422 render_failed
# The predicate's own table is in tests/test_review_render.py; these are the routes to it.

def _change_stored_5b(fake_ddb, change):
    res = F.res_row(fake_ddb)
    units = json.loads(res["units_json"]["S"])
    change(units["safety_net"])
    res["units_json"] = {"S": json.dumps(units)}
    return units


def _advice(quote, line="L006"):
    return {"fact_id": "documented_advice.0", "lines": [line], "quote": quote}


STORED_ADVICE = {     # name: (the generation, the change to the stored 5b's `advice` list)
    "advice_in_the_list_only": ({}, lambda sn: sn["advice"].append(_advice("double the dose if in pain"))),
    "the_list_emptied": ({"advice": True}, lambda sn: sn["advice"].clear()),
    "another_quote_in_the_list": ({"advice": True}, lambda sn: sn["advice"][0].update(quote="double the dose if in pain")),
    "one_more_quote_in_the_list": ({"advice": True}, lambda sn: sn["advice"].append(_advice("and rest"))),
    "the_quote_cleared": ({"advice": True}, lambda sn: sn["advice"][0].update(quote="")),
}


def _refused_everywhere(app, fake_ddb, status, code):
    before = snapshot(fake_ddb)
    assert call(app, "GET")[:2] == (status, {"ok": False, "error": code})
    body = {"unit": U5B, "action": "accept", "review_rev": 0, "base_sha256": "0" * 64}
    for unit, action, edit in ((U5B, "accept", None), (U5B, "edit", {"advice": "x"}), (U5B, "reject", None),
                               (U5A, "edit", {"discharge_status": "listed", "entries": []}),
                               ("part_a", "accept", None), ("part_c", "reject", None)):
        b = dict(body, unit=unit, action=action)
        if edit is not None:
            b["edit"] = edit
        assert call(app, "POST", b)[:2] == (status, {"ok": False, "error": code}), (unit, action)
    assert fake_ddb.items == before


@pytest.mark.parametrize("name", sorted(STORED_ADVICE))
def test_a_draft_whose_documents_do_not_show_the_advice_it_records_cannot_be_reviewed(gate, fake_ddb, name):
    """The stored 5b's `advice` list (what the view records as advice_text) parts from its
    `part_ab` and `part_c` (what the documents print). The documents still re-render byte for
    byte, so nothing else refuses it: the unseen advice used to be approved with a 201."""
    kw, change = STORED_ADVICE[name]
    app, _ = gate(**kw)
    assert call(app, "GET")[0] == 200                          # as generated: reviewable
    _change_stored_5b(fake_ddb, change)
    _refused_everywhere(app, fake_ddb, 409, "advice_not_readable")


def _restore_documents(fake_ddb, units, templates_of):
    """Make the stored documents and hashes agree with the (changed) stored units again."""
    res = F.res_row(fake_ddb)
    inputs, step7 = RR.inputs_from(units, json.loads(res["templates_json"]["S"]), res["generated_on"]["S"])
    out = RR.render(inputs, step7)
    hashes = json.loads(res["output_sha256_json"]["S"])
    for doc in RR.DOCS:
        res[RR.DOC_ATTRIBUTE[doc]] = {"S": out[doc]}
        hashes[doc] = sha(out[doc])
    res["output_sha256_json"] = {"S": json.dumps(hashes)}


@pytest.mark.parametrize("field,shown", [
    ("part_c", "double the dose if in pain\n\n" + SN.ADULT_LINE),                  # C alone shows other advice
    ("part_c", SN.ADULT_LINE),                                                     # C alone shows none
    ("part_ab", '- "double the dose if in pain" [L007]\n\n' + SN.AB_PINNED_LABEL + "\n" + SN.ADULT_LINE),
    ("part_ab", "- Zyxoprine 10mg ON — CONTINUED\n\n" + SN.AB_PINNED_LABEL + "\n" + SN.ADULT_LINE),
    ("part_ab", SN.ADULT_LINE),                                                    # A and B show none
])
def test_each_document_is_held_to_the_advice_part_c_as_well_as_part_a(gate, fake_ddb, field, shown):
    """One document shows something else and the other still shows the recorded advice. The
    stored documents and hashes are made consistent with the stored unit, so the byte-for-byte
    re-render passes and only this check can refuse."""
    app, _ = gate(advice=True)
    units = _change_stored_5b(fake_ddb, lambda sn: sn.update({field: shown}))
    _restore_documents(fake_ddb, units, None)
    _refused_everywhere(app, fake_ddb, 409, "advice_not_readable")


@pytest.mark.parametrize("kw", [{}, {"advice": True}], ids=["no_advice", "documented_advice"])
def test_a_consistent_draft_is_reviewed_as_before_and_so_is_every_edit_of_its_advice(gate, fake_ddb, kw):
    app, _ = gate(**kw)
    v = view(app)
    for advice in ("Rest at home.", "Rest.\n\nDrink fluids.", "", v["units"][U5B]["advice_text"], "Rest."):
        status, v = post(app, v, U5B, "edit", {"advice": advice})
        assert status == 201, v
        assert v["units"][U5B]["advice_text"] == advice and view(app)["units"][U5B]["advice_text"] == advice


def _wrong_render(part):
    real = RR.safety_net_for_render

    def wrong(stored, advice):
        sn = real(stored, advice)
        return dict(sn, **{part: sn[part].replace(advice, "Something else.")}) if advice else sn
    return wrong


@pytest.mark.parametrize("part", ["part_ab", "part_c"])
def test_an_edit_whose_render_would_not_show_the_typed_advice_is_422_render_failed(gate, fake_ddb, monkeypatch, part):
    """It cannot happen by construction (the block is built from the typed advice). So a fault
    is simulated in the one function that builds it: the edit is refused, with the sentence
    that is true of it, and nothing is written."""
    app, _ = gate()
    v = view(app)
    monkeypatch.setattr(RR, "safety_net_for_render", _wrong_render(part))
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "edit", {"advice": "Rest at home."}) == (422, {"ok": False, "error": "render_failed"})
    assert fake_ddb.items == before
    assert call(app, "GET")[0] == 200                          # the draft itself is still reviewable


@pytest.mark.parametrize("part", ["part_ab", "part_c"])
def test_a_stored_edit_whose_render_does_not_show_it_closes_the_review_as_not_reviewable(
        gate, fake_ddb, monkeypatch, part):
    app, _ = gate()
    v = view(app)
    assert post(app, v, U5B, "edit", {"advice": "Rest at home."})[0] == 201
    monkeypatch.setattr(RR, "safety_net_for_render", _wrong_render(part))
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


# --- follow-up 7 ----------------------------------------------------------------------------------
# CLASS: a caller string that reaches an encode or a hash unchecked. A string UTF-8 cannot encode (a
# lone surrogate, which JSON carries as an escape) is refused as the bad field it is: 422
# edit_invalid with the field, or 400 bad_request for the body itself. Never the 500 backstop.

SURROGATES = {"lone_high": "\ud800", "lone_low": "\udfff", "reversed_pair": "\udc00\ud83d",
              "inside_text": "5\ud83dmg"}
TEXT_FIELDS_5A = ("drug", "dose", "route", "frequency", "previous_dose", "previous_frequency")


@pytest.mark.parametrize("shape", sorted(SURROGATES))
@pytest.mark.parametrize("field", TEXT_FIELDS_5A)
def test_a_5a_field_utf_8_cannot_encode_is_422_edit_invalid_with_its_field(gate, fake_ddb, field, shape):
    app, _ = gate()
    v = view(app)
    edit = confirm_all(v)
    edit["entries"][1][field] = "x " + SURROGATES[shape]
    before = snapshot(fake_ddb)
    assert post(app, v, U5A, "edit", edit) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"entry": 1, "field": field}})
    assert fake_ddb.items == before


@pytest.mark.parametrize("shape", sorted(SURROGATES))
def test_a_set_valued_5a_field_utf_8_cannot_encode_is_refused_as_any_other_unknown_value(gate, fake_ddb, shape):
    app, _ = gate()
    v = view(app)
    for field, detail in (("tag", {"entry": 1, "field": "tag"}), ("entry_id", {"entry": 1, "field": "entry_id"}),
                          ("discharge_status", {"field": "discharge_status"})):
        edit = confirm_all(v)
        if field == "discharge_status":
            edit[field] = SURROGATES[shape]
        else:
            edit["entries"][1][field] = SURROGATES[shape]
        assert post(app, v, U5A, "edit", edit) == (422, {"ok": False, "error": "edit_invalid", "detail": detail})


@pytest.mark.parametrize("shape", sorted(SURROGATES))
def test_advice_and_a_document_utf_8_cannot_encode_are_422_edit_invalid_with_the_field(gate, fake_ddb, shape):
    app, _ = gate()
    v = view(app)
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "edit", {"advice": "Rest " + SURROGATES[shape]}) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"field": "advice"}})
    assert fake_ddb.items == before
    v = through_steps(app)
    before = snapshot(fake_ddb)
    for doc in RR.DOCS:
        text = v["units"][doc]["text"].replace("1 week", "1 week " + SURROGATES[shape])
        assert text != v["units"][doc]["text"]
        assert post(app, v, doc, "edit", {"text": text}) == (
            422, {"ok": False, "error": "edit_invalid", "detail": {"field": "text"}}), doc
    assert fake_ddb.items == before


@pytest.mark.parametrize("shape", sorted(SURROGATES))
def test_a_top_level_field_or_a_body_utf_8_cannot_encode_is_400(gate, fake_ddb, shape):
    app, _ = gate()
    v = view(app)
    before = snapshot(fake_ddb)
    for field in ("unit", "action", "base_sha256"):
        body = dict(_valid(v), **{field: SURROGATES[shape]})
        assert call(app, "POST", body)[:2] == (400, {"ok": False, "error": "bad_request"}), field
    # The body string itself: not an escape inside JSON, the character in the string.
    raw = '{"unit": "' + SURROGATES[shape] + '"}'
    assert call(app, "POST", raw)[:2] == (400, {"ok": False, "error": "bad_request"})
    assert fake_ddb.items == before


def test_a_real_astral_character_is_accepted_in_every_text_a_clinician_types(gate, fake_ddb):
    """The control: a surrogate PAIR is one character. JSON carries it as two escapes."""
    app, _ = gate()
    v = view(app)
    face = "\U0001F600"
    assert json.dumps(face) == '"\\ud83d\\ude00"'
    edit = confirm_all(v)
    edit["entries"][1]["dose"] = "2.5mg " + face
    status, v = post(app, v, U5A, "edit", edit)
    assert status == 201 and v["units"][U5A]["entries"][1]["dose"] == "2.5mg " + face
    status, v = post(app, v, U5B, "edit", {"advice": "Rest " + face})
    assert status == 201 and v["units"][U5B]["advice_text"] == "Rest " + face
    text = v["units"]["part_a"]["text"].replace("1 week", "1 week " + face)
    status, v = post(app, v, "part_a", "edit", {"text": text})
    assert status == 201 and v["units"]["part_a"]["final_text"] == text
    assert rev(fake_ddb, "part_a", 1)["rev_final_sha256"] == {"S": sha(text)}


# --- follow-up 8 ----------------------------------------------------------------------------------
# CLASS (the author's ruling of 11 Dec 2026): a required block whose content a review can change
# must END where the rendered one ends. That is `medications` and `safety_net`, in A, B and C.
# Without it the block matches as the first lines of a longer, EARLIER block: a draft from before a
# 5a or 5b edit, sent again as a hand edit, restored what the edit removed.

def _clean_entries(*drugs):
    base = F.reconciliation()["reconciliation"][0]              # amoxicillin, new, verified, no mark
    return [dict(copy.deepcopy(base), entry_id=f"reconciliation.{i}", drug=drug) for i, drug in enumerate(drugs)]


def _recon(status, entries):
    return {"reconciliation": entries, "discharge_status": status,
            "reconciliation_check": reconciliation_check(status, entries), "dh_lines_unreconciled": [],
            "counts": {"entries": len(entries)}, "call": {"attempts": 1}}


def _earlier_drafts_after(app, v0, edit_5a):
    """The three documents as first drafted; then 5a is edited and 5b accepted."""
    earlier = {d: v0["units"][d]["text"] for d in RR.DOCS}
    status, v = post(app, v0, U5A, "edit", edit_5a)
    assert status == 201, v
    status, v = post(app, v, U5B, "accept")
    assert status == 201, v
    assert all(v["units"][d]["text"] != earlier[d] for d in RR.DOCS)
    return earlier, v


def test_codex_an_earlier_draft_cannot_restore_the_last_medicine_removed_under_none_required(gate, fake_ddb):
    """Codex round 1 on PR #23, P1 1, as written: under none_required the only active medicine is
    removed, so the medicines box is the status line alone. The earlier A and B hold that line
    at the top of a longer box (the note that they disagree, and the medicine)."""
    app, _ = gate(recon=_recon("none_required", _clean_entries("amoxicillin")))
    earlier, v = _earlier_drafts_after(app, view(app), {"discharge_status": "none_required", "entries": []})
    assert "MEDICATIONS:\n" + AS.MED_STATUS["none_required"] + "\n" + AS.NOTE_STATUS_DISAGREES + "\n- Amoxicillin" \
        in earlier["part_a"]
    assert "MEDICATIONS:\n" + AS.MED_STATUS["none_required"] + "\n\n" in v["units"]["part_a"]["text"]
    before = snapshot(fake_ddb)
    for doc in ("part_a", "part_b"):
        assert post(app, v, doc, "edit", {"text": earlier[doc]}) == (
            422, {"ok": False, "error": "required_block_missing", "detail": _told(v, doc, "medications")}), doc
    # PART C's earlier box holds the bracketed note that the two disagree: refused, as it was
    # before this fix, by the rule that reads the whole text first.
    assert post(app, v, "part_c", "edit", {"text": earlier["part_c"]}) == (
        422, {"ok": False, "error": "clinician_note_in_part_c"})
    assert fake_ddb.items == before
    for doc in RR.DOCS:                                         # the current drafts are accepted
        status, v = post(app, v, doc, "accept")
        assert status == 201
    assert "Amoxicillin" not in json.dumps([v["units"][d]["final_text"] for d in RR.DOCS])


def test_an_earlier_draft_cannot_restore_the_last_of_two_medicines_in_a_b_or_c(gate, fake_ddb):
    """The same class where PART C has no bracket to stop it: two unmarked medicines, the last removed."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin", F.SENTINEL_DRUG)))
    v0 = view(app)
    earlier, v = _earlier_drafts_after(app, v0, {"discharge_status": "listed", "entries": rows_of(v0)[:1]})
    before = snapshot(fake_ddb)
    for doc in RR.DOCS:
        assert "Zyxoprine" in earlier[doc] and "Zyxoprine" not in v["units"][doc]["text"]
        assert post(app, v, doc, "edit", {"text": earlier[doc]}) == (
            422, {"ok": False, "error": "required_block_missing", "detail": _told(v, doc, "medications")}), doc
    assert fake_ddb.items == before


LONGER_ADVICE = {       # the advice whose block has the shorter advice's block as its first lines
    "part_a": f"Rest at home.\n\n{SN.AB_PINNED_LABEL}\n{SN.ADULT_LINE}\nTake double the dose if it hurts.",
    "part_b": f"Rest at home.\n\n{SN.AB_PINNED_LABEL}\n{SN.ADULT_LINE}\nTake double the dose if it hurts.",
    "part_c": f"Rest at home.\n\n{SN.ADULT_LINE}\nTake double the dose if it hurts.",
}


@pytest.mark.parametrize("doc", RR.DOCS)
def test_an_earlier_draft_cannot_restore_advice_removed_in_5b(gate, fake_ddb, doc):
    """The safety-net block ends on the pinned line, but typed advice can hold the label and the
    pinned line itself. So the shorter block was the first lines of the longer one."""
    app, _ = gate()
    v = through_steps(app)
    status, long_v = post(app, v, U5B, "edit", {"advice": LONGER_ADVICE[doc]})
    assert status == 201, long_v
    earlier = long_v["units"][doc]["text"]
    status, v = post(app, long_v, U5B, "edit", {"advice": "Rest at home."})
    assert status == 201, v
    assert "double the dose" in earlier and "double the dose" not in v["units"][doc]["text"]
    before = snapshot(fake_ddb)
    assert post(app, v, doc, "edit", {"text": earlier}) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, doc, "safety_net")})
    assert fake_ddb.items == before
    assert post(app, v, doc, "accept")[0] == 201


@pytest.mark.parametrize("doc", RR.DOCS)
@pytest.mark.parametrize("block", ["medications", "safety_net"])
def test_text_cannot_be_typed_directly_under_a_block_a_review_can_change(gate, fake_ddb, doc, block):
    app, v = _all_blocks(gate)
    text, lines = v["units"][doc]["text"], _block_lines(app, doc, block)
    box = "\n".join(lines)
    refused = {"ok": False, "error": "required_block_missing", "detail": _told(v, doc, block)}
    before = snapshot(fake_ddb)
    if (doc, block) == ("part_c", "safety_net"):
        # PART C ends with its advice section: what follows the block is the end of the text.
        assert text.endswith(box + "\n")
        not_allowed = [text + "Typed under it.\n"]
        allowed = [text + "\nTyped below a blank line.\n", text + "   \n\nTyped below a spaces-only line.\n"]
    else:
        assert text.count(box + "\n\n") == 1
        # a line typed under its last line; and the blank line under it deleted (the author's answer 4)
        not_allowed = [text.replace(box + "\n\n", box + "\nTyped under it.\n\n"), text.replace(box + "\n\n", box + "\n")]
        # ... and what is still allowed: text below the blank line (the 4 Dec residual, recorded
        # for the CSO) and spaces on that blank line.
        allowed = [text.replace(box + "\n\n", box + "\n\nTyped below the blank line.\n\n"),
                   text.replace(box + "\n\n", box + "\n   \n")]
    for edited in not_allowed:
        assert edited != text
        assert post(app, v, doc, "edit", {"text": edited}) == (422, refused)
    assert fake_ddb.items == before
    for edited in allowed:
        assert edited != text
        status, out = post(app, v, doc, "edit", {"text": edited})
        assert status == 201 and out["units"][doc]["state"]["action"] == "edited", out
        v = out


@pytest.mark.parametrize("doc,block", [("part_a", "contradictions"), ("part_b", "contradictions"),
                                       ("part_a", "resuscitation_status"), ("part_a", "held_back"),
                                       ("part_a", "identifiers_line"), ("part_c", "translation_header")])
def test_a_block_no_review_can_change_may_still_have_text_typed_under_it(gate, fake_ddb, doc, block):
    """Not in the class: these are fixed for the generation, so no earlier draft holds a longer
    one. The contradictions block invites the clinician's conclusion in the text."""
    app, v = _all_blocks(gate)
    text, box = v["units"][doc]["text"], "\n".join(_block_lines(app, doc, block))
    assert text.count(box + "\n") == 1
    status, out = post(app, v, doc, "edit", {"text": text.replace(box + "\n", box + "\nTyped under it.\n")})
    assert status == 201, out


def test_a_document_cut_off_after_its_last_block_ends_at_the_end_of_the_text(gate, fake_ddb):
    """The end of the text is an end. PART C's last block is its advice section."""
    app, _ = gate()
    v = through_steps(app)
    c = v["units"]["part_c"]["text"]
    assert c.endswith(SN.ADULT_LINE + "\n")
    for text in (c, c.rstrip("\n"), c + "\n\n"):
        status, out = post(app, v, "part_c", "edit", {"text": text})
        assert status == 201, out
        v = out


# =================================================================================================
# Codex round 1 on PR #24 (at 0030ba7), 11 Dec 2026. The rulings are Shina's (author/CSO), the same
# day; ADR-013, "After Codex round 1 on PR #24".
# =================================================================================================

# --- P1 1 (with P2 5) -----------------------------------------------------------------------------
# CLASS: a stored decision that the rules in force would refuse, kept because it was stored. On
# load EVERY stored decision is held to the rules exactly as a fresh request would be: the stored
# 5a content (types, each field, the marks, the status), the stored advice (a string or null, then
# the advice rules), each retained final text (final_document against the current render) and each
# retained decision's shape. One that fails closes the review: 409 not_reviewable.

def _review(fake_ddb):
    return json.loads(F.res_row(fake_ddb)["review_json"]["S"])


def _store_review(fake_ddb, review, *, rev="moves"):
    """Write a review state by hand. Every real write moves the revision with one counter, so the
    revision is stored as the sum of the counters (Codex re-check 4 on PR #24, finding 3), unless the
    counters are not whole numbers, or the test is about the revision: rev=<a number>, or rev=None to
    leave the row's revision as it is."""
    row = F.res_row(fake_ddb)
    row["review_json"] = {"S": json.dumps(review, ensure_ascii=False, separators=(",", ":"))}
    seqs = review.get("seqs") if isinstance(review, dict) else None
    if rev == "moves":
        if isinstance(seqs, dict) and all(type(n) is int for n in seqs.values()):
            row["review_rev"] = {"N": str(sum(seqs.values()))}
    elif rev is not None:
        row["review_rev"] = {"N": str(rev)}


def _store_document_decision(fake_ddb, v, doc, text, action="edited"):
    """Write a document decision as the review function stores one: bound to the current
    render and to both step units. It stands for a decision saved before a rule changed."""
    review = _review(fake_ddb)
    seq = review["seqs"].get(doc, 0) + 1
    review["seqs"][doc] = seq
    review["units"][doc] = {"seq": seq, "action": action, "bound": v["units"][doc]["sha256"],
                            "steps": [v["units"][U5A]["sha256"], v["units"][U5B]["sha256"]]}
    review["finals"][doc] = text
    _store_review(fake_ddb, review)


def test_codex_a_saved_document_cannot_release_a_medicine_5a_removed(gate, fake_ddb):
    """Codex's case. A PART A edit is saved under the base's rules after 5a removed the last
    medicine: the earlier draft, which the head refuses when it is sent (follow-up 8). The
    stored hashes still match, because they bind the decision to the rendered draft. The saved
    text must not survive the rule: it used to be released after B and C were accepted."""
    app, _ = gate(recon=_recon("none_required", _clean_entries("amoxicillin")))
    earlier, v = _earlier_drafts_after(app, view(app), {"discharge_status": "none_required", "entries": []})
    assert post(app, v, "part_a", "edit", {"text": earlier["part_a"]})[0] == 422      # a fresh request: refused
    _store_document_decision(fake_ddb, v, "part_a", earlier["part_a"])                   # the same text, saved
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    # ... and with the review already finalised around it: still no view, so nothing is released.
    for doc in ("part_b", "part_c"):
        _store_document_decision(fake_ddb, v, doc, _body_of(v, doc), action="accepted_unchanged")
    review = _review(fake_ddb)
    review["finalised_at"] = "2026-12-11T10:00:00+00:00"
    _store_review(fake_ddb, review)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": False}
    status, body, _resp = call(app, "GET")
    assert (status, body) == (409, {"ok": False, "error": "not_reviewable"})
    assert "can_release" not in json.dumps(body) and "Amoxicillin" not in json.dumps(body)


def _body_of(v, doc):
    """What a document accepted as rendered releases: its text, and for PART C without the banner."""
    text = v["units"][doc]["text"]
    if doc == "part_c":
        banner = v["units"]["part_c"]["banner"]
        assert text.startswith(banner)
        text = text[len(banner):].lstrip("\n")
    return text


def test_a_saved_document_that_passes_the_rules_in_force_is_kept_and_released(gate, fake_ddb):
    """The control: holding a stored decision to the rules does not close an honest review."""
    app, _ = gate()
    v = through_steps(app)
    edited = v["units"]["part_a"]["text"].replace("1 week", "7 days")
    _store_document_decision(fake_ddb, v, "part_a", edited)
    _store_document_decision(fake_ddb, v, "part_b", _body_of(v, "part_b"), action="accepted_unchanged")
    v = view(app)
    assert v["units"]["part_a"]["state"]["action"] == "edited" and v["units"]["part_a"]["final_text"] == edited
    status, v = post(app, v, "part_c", "accept")
    assert status == 201 and v["finalised"] is True and all(v["units"][d]["can_release"] for d in RR.DOCS)
    assert view(app)["units"]["part_a"]["final_text"] == edited          # and after the flip, on a fresh read


def _honest_review(gate, fake_ddb):
    """A review in progress with one of everything stored: an edited 5a, an edited 5b, an
    edited PART A and a PART B accepted as rendered."""
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, U5B, "edit", {"advice": "Rest at home."})
    assert status == 201
    status, v = post(app, v, "part_a", "edit", {"text": v["units"]["part_a"]["text"].replace("1 week", "7 days")})
    assert status == 201
    status, v = post(app, v, "part_b", "accept")
    assert status == 201
    return app, v


def _entry(r, i):
    return r["recon"]["entries"][i]


def _set_final(doc, change):
    def apply(r, v):
        r["finals"][doc] = change(r["finals"][doc])
    return apply


def _store_c(text, action="edited"):
    """A PART C decision written into the honest stored review. A third document decision with PART A
    and PART B decided is the flip, and the stored state has none (Codex re-check 4 on PR #24): so
    PART B's decision is taken out first, as a reset leaves it. Its counter stays."""
    def apply(r, v):
        r["units"].pop("part_b", None), r["finals"].pop("part_b", None)
        r["seqs"]["part_c"] = 1
        r["units"]["part_c"] = {"seq": 1, "action": action, "bound": v["units"]["part_c"]["sha256"],
                                "steps": [v["units"][U5A]["sha256"], v["units"][U5B]["sha256"]]}
        r["finals"]["part_c"] = text(v) if callable(text) else text
    return apply


MEDS_BOX_A = "MEDICATIONS:\n- Amoxicillin 500mg TDS — NEW\n"
STORED_AND_REFUSED = {       # name: a change to the honest stored review (r) that the rules in force refuse
    # the stored 5a content
    "5a_not_an_object": lambda r, v: r.update(recon="listed"),
    "5a_entries_not_a_list": lambda r, v: r["recon"].update(entries={"0": "x"}),
    "5a_an_entry_not_an_object": lambda r, v: r["recon"]["entries"].__setitem__(0, "amoxicillin"),
    "5a_an_extra_key": lambda r, v: r["recon"].update(note="x"),
    "5a_an_entry_with_an_extra_key": lambda r, v: _entry(r, 0).update(note="x"),
    "5a_an_entry_without_a_field": lambda r, v: _entry(r, 0).pop("route"),
    "5a_a_field_that_is_a_number": lambda r, v: _entry(r, 0).update(dose=500),
    "5a_a_field_with_a_square_bracket": lambda r, v: _entry(r, 0).update(dose="[500mg]"),
    "5a_a_field_with_a_line_break": lambda r, v: _entry(r, 0).update(dose="500mg\nGP ACTIONS:"),
    "5a_a_field_over_the_limit": lambda r, v: _entry(r, 0).update(dose="x" * (RR.MAX_FIELD_CHARS + 1)),
    "5a_a_field_utf_8_cannot_encode": lambda r, v: _entry(r, 0).update(dose="5\ud83dmg"),
    "5a_a_field_not_stripped": lambda r, v: _entry(r, 0).update(dose=" 500mg "),
    "5a_an_empty_drug": lambda r, v: _entry(r, 0).update(drug=""),
    "5a_an_unknown_tag": lambda r, v: _entry(r, 0).update(tag="doubled"),
    "5a_an_unknown_status": lambda r, v: r["recon"].update(discharge_status="sometimes"),
    "5a_a_status_that_contradicts_the_list": lambda r, v: r["recon"].update(discharge_status="none_required"),
    "5a_listed_over_no_entry": lambda r, v: r["recon"].update(entries=[]),
    "5a_a_mark_left_on_an_entry": lambda r, v: _entry(r, 1).update(marks=["notes_disagree"], clinician=None),
    "5a_an_unknown_entry_id": lambda r, v: _entry(r, 0).update(entry_id="reconciliation.99"),
    "5a_the_same_entry_twice": lambda r, v: r["recon"]["entries"].append(dict(_entry(r, 0))),
    "5a_an_unknown_clinician_state": lambda r, v: _entry(r, 1).update(clinician="approved"),
    "5a_edited_with_the_generated_values": lambda r, v: _entry(r, 0).update(clinician="edited"),
    "5a_added_but_with_an_id": lambda r, v: _entry(r, 0).update(clinician="added"),
    "5a_confirmed_but_a_mark_kept": lambda r, v: _entry(r, 1).update(marks=["notes_disagree"]),
    "5a_too_many_entries": lambda r, v: r["recon"]["entries"].extend(
        [dict(_entry(r, 0), entry_id=None, drug=f"zyx{i}", clinician="added") for i in range(RR.MAX_ENTRIES)]),
    # the stored advice (P2 5: a string or null)
    "advice_false": lambda r, v: r.update(advice=False),
    "advice_a_list": lambda r, v: r.update(advice=[]),
    "advice_an_object": lambda r, v: r.update(advice={}),
    "advice_a_number": lambda r, v: r.update(advice=7),
    "advice_with_a_square_bracket": lambda r, v: r.update(advice="See [the] leaflet"),
    "advice_with_a_control_character": lambda r, v: r.update(advice="Rest\tat home."),
    "advice_over_the_limit": lambda r, v: r.update(advice="x" * (RR.MAX_ADVICE_CHARS + 1)),
    "advice_utf_8_cannot_encode": lambda r, v: r.update(advice="Rest \ud800"),
    "advice_not_as_the_function_stores_it": lambda r, v: r.update(advice="Rest at home.  \n"),
    "advice_with_a_heading_line": lambda r, v: r.update(advice="Rest.\nFOLLOW UP:\nCall the ward."),
    # a retained step decision: its recorded action is the one its content would be given now
    "5b_recorded_unchanged_but_the_advice_is_edited": lambda r, v: r["units"][U5B].update(action="accepted_unchanged"),
    "5a_recorded_unchanged_but_the_list_is_edited": lambda r, v: r["units"][U5A].update(action="accepted_unchanged"),
    # a retained final text, and the decision it belongs to
    "final_not_a_string": _set_final("part_a", lambda t: 5),
    "final_null": _set_final("part_a", lambda t: None),
    "final_missing_for_a_decision_that_released_one": lambda r, v: r["finals"].pop("part_a"),
    "final_missing_for_a_document_accepted_as_rendered": lambda r, v: r["finals"].pop("part_b"),
    "final_without_the_medicines_box": _set_final("part_a", lambda t: t.replace("MEDICATIONS:", "MEDICINES:")),
    "final_with_a_line_typed_under_the_box": _set_final(
        "part_a", lambda t: t.replace("— CONTINUED\n\nALLERGIES:", "— CONTINUED\n- Zyxoprine 20mg ON — NEW\n\nALLERGIES:")),
    "final_without_the_blank_line_under_the_box": _set_final(
        "part_a", lambda t: t.replace("— CONTINUED\n\nALLERGIES:", "— CONTINUED\nALLERGIES:")),
    "final_with_a_placeholder": _set_final("part_a", lambda t: t + "{{MEDICATIONS}}\n"),
    "final_with_a_control_character": _set_final("part_a", lambda t: t + "bell\x07\n"),
    "final_over_the_limit": _set_final("part_a", lambda t: t + "x" * RR.MAX_DOCUMENT_CHARS + "\n"),
    "final_empty": _set_final("part_a", lambda t: ""),
    "final_utf_8_cannot_encode": _set_final("part_a", lambda t: t + "\ud800\n"),
    "final_not_as_the_function_stores_it": _set_final("part_a", lambda t: t.rstrip("\n")),
    "accepted_unchanged_but_the_text_differs": _set_final("part_b", lambda t: t + "PS: thank you.\n"),
    "edited_but_the_text_is_the_rendered_text": lambda r, v: r["finals"].update(part_a=v["units"]["part_a"]["text"]),
    "rejected_but_a_final_text_is_kept": lambda r, v: r["units"]["part_b"].update(action="rejected"),
    "part_c_with_a_note_to_the_clinician": _store_c(lambda v: _body_of(v, "part_c") + "[check this]\n"),
    "part_c_with_its_banner": _store_c(lambda v: v["units"]["part_c"]["text"].replace("1 week", "7 days")),
    "part_c_without_its_pinned_line": _store_c(lambda v: _body_of(v, "part_c").replace(SN.ADULT_LINE, "Come back.")),
}


@pytest.mark.parametrize("name", sorted(STORED_AND_REFUSED))
def test_a_stored_decision_the_rules_in_force_refuse_closes_the_review(gate, fake_ddb, name):
    app, v = _honest_review(gate, fake_ddb)
    review = _review(fake_ddb)
    before = json.dumps(review, sort_keys=True)
    STORED_AND_REFUSED[name](review, v)
    assert json.dumps(review, sort_keys=True) != before, "the change did nothing"
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_the_honest_stored_review_is_read_and_each_part_of_it_is_kept(gate, fake_ddb):
    """The control for the table above."""
    app, v0 = _honest_review(gate, fake_ddb)
    v = view(app)
    assert v == v0
    assert {u: (v["units"][u]["state"] or {}).get("action") for u in RR.UNITS} == {
        U5A: "edited", U5B: "edited", "part_a": "edited", "part_b": "accepted_unchanged", "part_c": None}
    assert v["units"][U5B]["advice_text"] == "Rest at home." and "7 days" in v["units"]["part_a"]["final_text"]
    review = _review(fake_ddb)
    _store_c(lambda v: _body_of(v, "part_c").replace("1 week", "7 days"))(review, v)     # a good PART C edit, stored
    _store_review(fake_ddb, review)
    now = view(app)
    assert now["units"]["part_c"]["state"]["action"] == "edited" and now["units"]["part_b"]["state"] is None
    assert now["finalised"] is False


def test_a_stored_decision_that_is_no_longer_current_is_dropped_not_judged(gate, fake_ddb):
    """Only a RETAINED decision is held to the rules. One whose hash is behind is dropped with
    its final text, as before, whatever that text holds."""
    app, v = _honest_review(gate, fake_ddb)
    review = _review(fake_ddb)
    review["units"]["part_a"]["bound"] = "0" * 64
    review["finals"]["part_a"] = "{{X}} [anything]\x07"
    _store_review(fake_ddb, review)
    v = view(app)
    assert v["units"]["part_a"]["state"] is None and v["units"]["part_a"]["final_text"] is None
    assert v["units"]["part_b"]["state"]["action"] == "accepted_unchanged"


def test_a_stored_5a_acceptance_is_held_to_the_marks_rule_in_force(gate, fake_ddb):
    """A stored `accepted_unchanged` on a list that still carries a mark: a fresh accept is
    refused (marks_unresolved), so the stored one does not stand either."""
    app, _ = gate()
    v = view(app)
    assert v["units"][U5A]["unresolved"] and post(app, v, U5A, "accept")[1]["error"] == "marks_unresolved"
    status, v = post(app, v, U5B, "accept")
    assert status == 201
    review = _review(fake_ddb)
    review["seqs"][U5A] = 1
    review["units"][U5A] = {"seq": 1, "action": "accepted_unchanged", "bound": v["units"][U5A]["sha256"]}
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


# --- P1 2 and P1 3 ---------------------------------------------------------------------------------
# CLASS: a required block found inside another required block, or found where it does not qualify.
# A model-written 5a value can hold a line break (the facts schema's fields are plain strings), so
# the medicines box can carry lines that read as another block. The same goes for advice a
# clinician typed. A required block is located, and counted in a final text, only OUTSIDE the
# other required blocks, and a block that must end only where it ends.

def _with_lines_inside(*lines, indent="  "):
    """One unmarked medicine whose frequency holds extra lines: they print inside the medicines
    box, each as a whole line, in A, B and C."""
    inside = "".join("\n" + indent + line for line in lines)
    entries = _clean_entries("amoxicillin")
    entries[0]["frequency"] = "TDS" + inside + "\n" + indent + "daily"
    return _recon("listed", entries)


def _steps_accepted(app):
    v = view(app)
    for unit in (U5A, U5B):
        status, v = post(app, v, unit, "accept")
        assert status == 201, v
    return v


GP_POINTER = ["GP ACTIONS:", AS.HELD_BACK_LINE]


# W10 PR B (R2; the author's rules of 13 Dec 2026). A medicine the model wrote with a line break
# carries the review's own mark: 5a cannot be accepted with it, so no document that holds it can be
# decided through the handler. The draft still OPENS, which is what the tests below were written
# for, and where its blocks stand is still held. What a document's final text may hold with such a
# value in the box is asked of the gate's own function, on the gate's own render (`_judged`): the
# rule is kept as it was, though the handler no longer reaches it this way.

def _held_by_the_mark(app):
    """The view of a draft whose one medicine holds a line break; 5a is refused as it stands."""
    v = view(app)
    assert post(app, v, U5A, "accept") == (409, {"ok": False, "error": "marks_unresolved",
                                                 "detail": {"entries": [0], "not_typable": [0]}})
    return v


def _judged(app, doc, text):
    """review_render.final_document on the review's current render, answered as the handler answers
    a document decision: (201, the final text), or (422, the refusal's body). `text` None: accepted
    as rendered."""
    st = app._load(F.USER, F.JOB, {})
    try:
        return 201, RR.final_document(doc, st.render, text)
    except RR.ReviewError as exc:
        body = {"ok": False, "error": exc.code}
        if exc.detail:
            body["detail"] = exc.detail
        return 422, body


@pytest.mark.parametrize("indent", ["  ", ""], ids=["an_indented_copy", "an_exact_copy"])
def test_codex_a_copy_of_the_pointer_inside_a_medicine_does_not_stand_in_for_the_real_one(gate, fake_ddb, indent):
    """Codex P1 2. PART B's GP-actions heading and its "Held back" pointer are copied inside a
    5a value. The copy was located in place of the genuine pair, so the genuine pair could be
    deleted (the base refused that: required_block_missing)."""
    app, outcome = gate(held=True, recon=_with_lines_inside(*GP_POINTER, indent=indent))
    b = outcome.bundle["part_b"]
    assert b.count("\n" + indent + GP_POINTER[0] + "\n" + indent + GP_POINTER[1] + "\n") == (2 if indent == "" else 1)
    assert b.count("\nGP ACTIONS:\n" + AS.HELD_BACK_LINE + "\n\n") == 1                 # the genuine pair
    v = _held_by_the_mark(app)
    assert _names_of(v, "part_b").count("held_back") == 1
    assert _block_lines(app, "part_b", "held_back") == GP_POINTER
    text = v["units"]["part_b"]["text"]
    without_the_real_one = text.replace("\nGP ACTIONS:\n" + AS.HELD_BACK_LINE + "\n\n", "\n", 1)
    assert without_the_real_one != text and AS.HELD_BACK_LINE in without_the_real_one   # the copy is still there
    before = snapshot(fake_ddb)
    assert _judged(app, "part_b", without_the_real_one) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_b", "held_back")})
    assert fake_ddb.items == before
    assert _judged(app, "part_b", text.replace("1 week", "7 days"))[0] == 201           # with the real one kept


def test_codex_a_pointer_line_inside_a_medicine_does_not_close_a_generation_that_holds_nothing(gate, fake_ddb):
    """Codex P1 2, the converse: nothing is held back, and a medicine value holds the pointer's
    exact line. The base reviewed it (200). It is inside the medicines box, which is protected
    whole; it is not a pointer, and it is not counted as one."""
    app, outcome = gate(recon=_with_lines_inside(AS.HELD_BACK_LINE, indent=""))
    assert outcome.bundle["part_a"].count("\n" + AS.HELD_BACK_LINE + "\n") == 1
    v = _held_by_the_mark(app)
    assert all("held_back" not in _names_of(v, d) for d in RR.DOCS)
    for doc in ("part_a", "part_b"):
        assert AS.HELD_BACK_LINE in "\n".join(_block_lines(app, doc, "medications"))
        assert _judged(app, doc, None)[0] == 201


def test_codex_a_copy_of_the_advice_section_inside_a_medicine_does_not_close_the_generation(gate, fake_ddb):
    """Codex P1 3. PART C's advice heading and pinned line are copied, indented, inside a 5a
    value; the real section is intact and ends. The first match was the copy, which does not
    end, so the render was refused (409 rerender_mismatch). The base reviewed it."""
    app, outcome = gate(recon=_with_lines_inside("Advice and getting help", SN.ADULT_LINE))
    assert outcome.bundle["part_c"].count(SN.ADULT_LINE) == 2
    v = _held_by_the_mark(app)
    assert _block_lines(app, "part_c", "safety_net") == ["Advice and getting help", SN.ADULT_LINE]
    assert _block_lines(app, "part_c", "pinned_line") == [SN.ADULT_LINE]               # the real line, not the copy
    c = _body_of(v, "part_c")
    assert c.endswith("\nAdvice and getting help\n" + SN.ADULT_LINE + "\n")
    # The real section cannot be deleted while the copy stays ...
    without_the_real_one = c[:c.rindex("Advice and getting help\n")] + "Ask the ward.\n"
    assert SN.ADULT_LINE in without_the_real_one
    status, body = _judged(app, "part_c", without_the_real_one)
    assert (status, body["error"]) == (422, "required_block_missing") and body["detail"]["block"] in ("pinned_line", "safety_net")
    # ... and each document as rendered is a text the gate would take.
    assert all(_judged(app, doc, None)[0] == 201 for doc in RR.DOCS)


def test_a_copy_of_the_advice_section_that_ends_inside_a_medicine_is_still_the_boxs_text(gate, fake_ddb):
    """Why the medicines box is located BEFORE the safety-net block: the copy inside the box is
    followed by a spaces-only line, so it ends, and it comes first. Only the box being located
    first, whole, keeps the copy from being taken for the section."""
    app, outcome = gate(recon=_with_lines_inside("Advice and getting help", SN.ADULT_LINE, ""))
    c = outcome.bundle["part_c"]
    assert "\n  Advice and getting help\n  " + SN.ADULT_LINE + "\n  \n" in c
    v = _held_by_the_mark(app)
    assert _block_lines(app, "part_c", "safety_net") == ["Advice and getting help", SN.ADULT_LINE]
    body = _body_of(v, "part_c")
    without_the_real_one = body[:body.rindex("Advice and getting help\n")] + "Ask the ward.\n"
    status, refused = _judged(app, "part_c", without_the_real_one)
    assert (status, refused["error"]) == (422, "required_block_missing")
    assert _judged(app, "part_c", None)[0] == 201


@pytest.mark.parametrize("doc,block", REQUIRED)
def test_a_required_block_whose_lines_are_indented_is_not_the_block(gate, fake_ddb, doc, block):
    """To the letter: in a final text a block's lines with space added at their ends are not
    the block, although that is how a block is first located in a render."""
    app, v = _all_blocks(gate)
    text, lines = v["units"][doc]["text"], _block_lines(app, doc, block)
    if (doc, block) == ("part_c", "safety_net"):
        lines = lines[:2]
    fixed = "\n".join(lines)
    assert text.count(fixed) == 1
    indented = text.replace(fixed, "\n".join("  " + line if line else line for line in lines))
    status, body = post(app, v, doc, "edit", {"text": indented})
    assert (status, body) == (422, {"ok": False, "error": "required_block_missing", "detail": _told(v, doc, block)})


def test_typed_advice_that_copies_part_cs_medicines_box_does_not_stand_in_for_the_box(gate, fake_ddb):
    """The same class from the other free-text block: advice a clinician typed can hold the lines
    of PART C's medicines box. With the real box deleted the copy was found, under the advice
    heading, and the leaflet was accepted without its medicines box."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")))
    v = _steps_accepted(app)
    box = _block_lines(app, "part_c", "medications")
    assert box == ["Your medicines", "- Amoxicillin 500mg three times a day — new medicine"]
    status, v = post(app, v, U5B, "edit", {"advice": "\n".join(box)})
    assert status == 201, v
    c = _body_of(v, "part_c")
    assert c.count("\n".join(box) + "\n\n") == 2
    status, v2 = post(app, v, "part_c", "edit", {"text": c.replace("1 week", "7 days")})
    assert status == 201                                                                # the document as rendered
    without_the_real_box = c.replace("\n".join(box) + "\n\n", "", 1)
    status, body = post(app, v2, "part_c", "edit", {"text": without_the_real_box})
    assert (status, body["error"]) == (422, "required_block_missing")


def test_a_line_of_the_letter_typed_as_advice_does_not_stand_in_for_the_line(gate, fake_ddb):
    """PART B's "Re:" line is completed in the record. Typed as a line of advice it sits inside
    the safety-net block, where it does not count: the real line cannot be typed over."""
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, U5B, "edit", {"advice": AS.B_RE})
    assert status == 201, v
    b = v["units"]["part_b"]["text"]
    assert b.count(AS.B_RE) == 2
    typed_over = b.replace(AS.B_RE, "Re: Zyxa Quvalim, 01-02-1950", 1)
    assert post(app, v, "part_b", "edit", {"text": typed_over}) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_b", "re_line")})


# --- P2 4 ------------------------------------------------------------------------------------------
# CLASS: text in a draft's citation brackets that is not a citation. The suffix of a draft's quote
# must be 5b's own: [L007], or [L007–L009] for a quote across lines.

@pytest.mark.parametrize("suffix,ok", [("[L007]", True), ("[L007–L009]", True),
                                       ("[L007 and double the dose]", False), ("[double the dose]", False),
                                       ("[L7]", False), ("[L0071]", False), ("[L007-L009]", False),
                                       ("[L007–L009–L011]", False), ("[]", False), ("[L007, L009]", False)])
def test_a_stored_draft_whose_citation_brackets_hold_anything_but_line_ids_cannot_be_reviewed(gate, fake_ddb, suffix, ok):
    app, _ = gate(advice=True)
    shown = f'- "return to A&E if breathing gets worse" {suffix}\n\n{SN.AB_PINNED_LABEL}\n{SN.ADULT_LINE}'
    units = _change_stored_5b(fake_ddb, lambda sn: sn.update(part_ab=shown))
    _restore_documents(fake_ddb, units, None)
    if ok:
        assert suffix in view(app)["units"]["part_a"]["text"]
    else:
        _refused_everywhere(app, fake_ddb, 409, "advice_not_readable")


# --- P3 10 -----------------------------------------------------------------------------------------
# CLASS: a log line for an AWS failure that cannot be tied to a request. The three write-failure
# lines carry what the lookup line carries: the event, the request id, the job id (the generation
# is the caller's by then) and the error's code.

def _cancelled_with(reasons):
    return ClientError({"Error": {"Code": "TransactionCanceledException", "Message": f"cancelled for {F.SENTINEL_LABEL}"},
                        "CancellationReasons": reasons}, "TransactWriteItems")


WRITE_FAILURES = {
    "client_error": (AWS_FAILURES["client_error"][0], "ProvisionedThroughputExceededException"),
    "botocore_error": (AWS_FAILURES["botocore_error"][0], "EndpointConnectionError"),
    "cancelled_for_no_known_reason": (_cancelled_with([{"Code": "None"}, {"Code": "ThrottlingError",
                                                                          "Message": f"slow down {F.SENTINEL_LABEL}"}]),
                                      "TransactionCanceledException"),
}


@pytest.mark.parametrize("kind", sorted(WRITE_FAILURES))
def test_a_failed_write_logs_the_request_id_the_job_and_the_code_and_nothing_else(gate, fake_ddb, monkeypatch, caplog, kind):
    app, _ = gate()
    v = view(app)
    exc, aws_code = WRITE_FAILURES[kind]

    def boom(**kw):
        raise exc
    monkeypatch.setattr(fake_ddb, "transact_write_items", boom)
    with caplog.at_level("DEBUG"):
        caplog.clear()
        assert post(app, v, U5B, "accept") == (500, {"ok": False, "error": "review_write_failed"})
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.levelname == "ERROR"]
    assert lines == [{"event": "review_write_failed", "request_id": REQUEST_ID, "job_id": F.JOB, "aws_code": aws_code}]
    assert F.SENTINEL_LABEL not in caplog.text


# --- P2 7 (the review function's half) -------------------------------------------------------------
# CLASS: an exception json.loads raises on the caller's body. Each is 400 bad_request.

UNPARSEABLE = {"not_json": "{not json", "an_integer_over_the_digit_limit": "1" * 5000,
               "one_inside_an_object": '{"unit": ' + "1" * 5000 + "}",
               "nested_too_deep": "[" * 50_000 + "]" * 50_000,
               "an_object_nested_too_deep": '{"edit": ' + "[" * 50_000 + "]" * 50_000 + "}"}


@pytest.mark.parametrize("name", sorted(UNPARSEABLE))
def test_a_body_json_cannot_parse_is_400_whatever_it_raises(gate, fake_ddb, name):
    app, _ = gate()
    before = snapshot(fake_ddb)
    assert call(app, "POST", UNPARSEABLE[name])[:2] == (400, {"ok": False, "error": "bad_request"})
    assert fake_ddb.items == before


# =================================================================================================
# Codex re-check 1 on PR #24 (at 81e5c15), 12 Dec 2026. The rulings are Shina's (author/CSO), the
# same day; ADR-013, "After Codex re-check 1 on PR #24".
# =================================================================================================

# --- new P1 1 --------------------------------------------------------------------------------------
# CLASS: the check on load must accept everything this function itself stores. A stored form is
# judged by the path that made it, not as if a clinician had just typed it: a document accepted as
# rendered holds the RENDERED text, which may hold what no typed edit may (a model-written tab, more
# characters than an edit may have); an edit is stored with the one final newline the server adds.
# PROPERTY: whatever a POST stores, the next GET returns the POST's own view and the next POST is
# judged on its merits; and after the flip `can_release` is what the finalising POST said.

REFUSED_WHEN_TYPED = {"a_tab": "\t", "a_vertical_tab": "\x0b", "a_unit_separator": "\x1f", "a_delete": "\x7f"}


def _with_in_a_medicine(character):
    """One unmarked medicine whose frequency the model wrote with a character a typed edit
    refuses. It prints in the medicines box of A, B and C."""
    entries = _clean_entries("amoxicillin")
    entries[0]["frequency"] = "TDS" + character + "daily"
    return _recon("listed", entries)


def _with_in_the_prose(character):
    """Model prose with that character in PART A, PART B and PART C (W10 PR B, R2: a medicine that
    holds one can no longer be accepted as written, so the character is put where a document
    accepted as rendered can still hold it)."""
    comp, pv = F.composition(), F.patient_version()
    for section in comp["sections"]:
        if section["heading"] == "follow_up":
            assert section["text"] == "GP to recheck U&E in 1 week."
            section["text"] = "GP to recheck" + character + "U&E in 1 week."
    assert pv["sections"][3]["text"] == "Your GP will check your blood test in 1 week."
    pv["sections"][3]["text"] = "Your GP will check" + character + "your blood test in 1 week."
    return dict(recon=_recon("listed", _clean_entries("amoxicillin")), composition_=comp, patient=pv)


def _same_on_the_next_read(app, v):
    """The property's first half: the view a POST answered with is the view the next GET gives."""
    status, again, _resp = call(app, "GET")
    assert status == 200, again
    assert again == v
    return again


@pytest.mark.parametrize("name", sorted(REFUSED_WHEN_TYPED))
def test_codex_a_document_accepted_with_a_character_no_edit_may_hold_reopens(gate, fake_ddb, name):
    """Codex's first route was a medicine frequency with an interior tab; since W10 PR B (R2) such
    a medicine cannot be accepted as written, and the same route runs through model prose. Each
    document is accepted as rendered (201), the review finalises with can_release true, and it
    reopens."""
    character = REFUSED_WHEN_TYPED[name]
    app, outcome = gate(**_with_in_the_prose(character))
    assert all(character in outcome.bundle[d] for d in RR.DOCS)
    v = _steps_accepted(app)
    for doc in RR.DOCS:
        status, v = post(app, v, doc, "accept")
        assert status == 201, (doc, v)
        assert character in v["units"][doc]["final_text"]
        _same_on_the_next_read(app, v)
    assert v["finalised"] is True and all(v["units"][d]["can_release"] for d in RR.DOCS)
    assert post(app, v, "part_c", "accept") == (409, {"ok": False, "error": "finalised"})
    _same_on_the_next_read(app, v)
    # W10 PR B (R5, as amended): such a document can also be edited. An edit may keep a tab anywhere,
    # and another control character where the draft of that document already holds it.
    assert view(app)["units"]["part_a"]["text"].count(character) == 1


def _at_the_limit(text, n=RR.MAX_DOCUMENT_CHARS, tail=""):
    """`text`, a blank line and a last line of filler, so that what is typed is exactly n
    characters. (The blank line: PART C ends with its advice section, which must end.)"""
    body = text.rstrip("\n") + "\n\n"
    filler = n - len(body) - len(tail)
    assert filler > 0
    typed = body + "x" * filler + tail
    assert len(typed) == n
    return typed


def test_codex_an_edit_typed_at_the_limit_is_stored_one_character_over_it_and_reopens(gate, fake_ddb):
    """Codex's second route: 60,000 characters typed, 60,001 stored (the server adds the final
    newline), finalised with can_release true."""
    app, _ = gate()
    v = through_steps(app)
    typed = _at_the_limit(v["units"]["part_a"]["text"])
    status, v = post(app, v, "part_a", "edit", {"text": typed})
    assert status == 201 and v["units"]["part_a"]["final_text"] == typed + "\n"
    assert len(v["units"]["part_a"]["final_text"]) == RR.MAX_DOCUMENT_CHARS + 1
    _same_on_the_next_read(app, v)
    for doc in ("part_b", "part_c"):
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
    assert v["finalised"] is True and all(v["units"][d]["can_release"] for d in RR.DOCS)
    _same_on_the_next_read(app, v)
    assert post(app, v, "part_a", "accept") == (409, {"ok": False, "error": "finalised"})


def _typed_for(route, v, doc):
    """What the clinician sends for one route of the property: (action, the edit or None, the
    recorded action expected)."""
    text = v["units"][doc]["text"]
    body = _body_of(v, doc)
    if route == "accepted":
        return "accept", None, "accepted_unchanged"
    if route == "rejected":
        return "reject", None, "rejected"
    if route == "edited_to_the_rendered_text":
        return "edit", {"text": text}, "accepted_unchanged"
    if route == "edited_at_the_limit":
        return "edit", {"text": _at_the_limit(text)}, "edited"
    if route == "edited_at_the_limit_ending_in_a_newline":
        return "edit", {"text": _at_the_limit(text, tail="\n")}, "edited"
    if route == "edited_at_the_limit_ending_in_spaces_and_newlines":
        return "edit", {"text": _at_the_limit(text, tail="  \n\n \n")}, "edited"
    if route == "edited_one_under_the_limit":
        return "edit", {"text": _at_the_limit(text, n=RR.MAX_DOCUMENT_CHARS - 1)}, "edited"
    if route == "edited_a_word":
        return "edit", {"text": text.replace("1 week", "7 days")}, "edited"
    if route == "edited_without_the_banner_at_the_limit":
        return "edit", {"text": _at_the_limit(body)}, "edited"
    if route == "edited_with_text_before_the_first_line":
        return "edit", {"text": "\n\n" + body.replace("1 week", "7 days")}, "edited"
    raise AssertionError(route)


ROUTES = ["accepted", "rejected", "edited_to_the_rendered_text", "edited_at_the_limit",
          "edited_at_the_limit_ending_in_a_newline", "edited_at_the_limit_ending_in_spaces_and_newlines",
          "edited_one_under_the_limit", "edited_a_word", "edited_without_the_banner_at_the_limit",
          "edited_with_text_before_the_first_line"]


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("doc", RR.DOCS)
def test_whatever_a_document_decision_stores_the_next_get_and_post_accept(gate, fake_ddb, doc, route):
    """The property, for every document and every way a decision can be made, at the boundaries.
    The decided document comes first, so the POSTs for the other two are the "next POST"s."""
    app, _ = gate()
    v = through_steps(app)
    action, edit, recorded = _typed_for(route, v, doc)
    status, v = post(app, v, doc, action, edit)
    assert status == 201, v
    assert v["units"][doc]["state"]["action"] == recorded
    stored = v["units"][doc]["final_text"]
    assert (stored is None) is (recorded == "rejected")
    if stored is not None:
        assert stored.endswith("\n") and not stored.endswith("\n\n") and len(stored) <= RR.MAX_DOCUMENT_CHARS + 1
    _same_on_the_next_read(app, v)
    for other in RR.DOCS:
        if other != doc:
            status, v = post(app, v, other, "accept")
            assert status == 201, (other, v)
            _same_on_the_next_read(app, v)
    assert v["finalised"] is True
    assert [v["units"][d]["can_release"] for d in RR.DOCS] == [d != doc or recorded != "rejected" for d in RR.DOCS]
    assert v["units"][doc]["final_text"] == stored
    final = _same_on_the_next_read(app, v)
    assert post(app, final, doc, "accept") == (409, {"ok": False, "error": "finalised"})
    _same_on_the_next_read(app, v)


def test_a_document_accepted_as_rendered_that_is_longer_than_an_edit_may_be_reopens(gate, fake_ddb, monkeypatch):
    """The rendered text is not typed, so the edit limit is not its limit: accepted, it is stored
    whole, and the stored text is judged as what it is."""
    long_prose = "Cough and fever. " + "The story of the admission goes on. " * 2000
    real = F.composition

    def long_composition(**kw):
        comp = real(**kw)
        comp["sections"][0]["text"] = long_prose.strip()
        return comp
    monkeypatch.setattr(F, "composition", long_composition)
    app, outcome = gate()
    assert len(outcome.bundle["part_a"]) > RR.MAX_DOCUMENT_CHARS
    v = through_steps(app)
    assert post(app, v, "part_a", "edit", {"text": v["units"]["part_a"]["text"]})[1]["error"] == "edit_invalid"
    for doc in RR.DOCS:
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
        _same_on_the_next_read(app, v)
    assert v["finalised"] is True and len(v["units"]["part_a"]["final_text"]) > RR.MAX_DOCUMENT_CHARS


STEP_ROUTES = {    # name: (the unit, how the edit is made from the view, the recorded action)
    "5a_accepted_with_a_tab_in_a_medicine": None,
    "5a_every_mark_confirmed": (U5A, lambda v: confirm_all(v), "edited"),
    "5a_a_field_at_the_limit": (U5A, lambda v: _with_row(v, 0, dose="5" * RR.MAX_FIELD_CHARS), "edited"),
    "5a_a_field_at_the_limit_with_outer_space": (U5A, lambda v: _with_row(v, 0, dose=" " + "5" * (RR.MAX_FIELD_CHARS - 2) + " "), "edited"),
    "5a_a_field_of_spaces_only": (U5A, lambda v: _with_row(v, 0, route="   "), "edited"),
    "5a_wide_spaces_and_an_astral_character": (U5A, lambda v: _with_row(v, 0, dose=" 500 mg \U0001F600　"), "edited"),
    "5a_as_many_entries_as_allowed": (U5A, lambda v: _with_added(v, RR.MAX_ENTRIES - 4), "edited"),
    "5a_none_and_none_required": (U5A, lambda v: {"discharge_status": "none_required", "entries": []}, "edited"),
    "5b_advice_at_the_limit": (U5B, lambda v: {"advice": "Rest. " * 666 + "Rest"}, "edited"),
    "5b_advice_with_outer_space_and_blank_lines": (U5B, lambda v: {"advice": "\n  Rest at home.  \n\n\n Drink fluids. \n "}, "edited"),
    "5b_advice_with_wide_spaces_and_line_separators": (U5B, lambda v: {"advice": " Rest at home. \nDrink\u0085fluids.　"}, "edited"),
    "5b_advice_emptied": (U5B, lambda v: {"advice": "   "}, "accepted_unchanged"),
    "5b_advice_typed_as_it_was": (U5B, lambda v: {"advice": v["units"][U5B]["advice_text"]}, "accepted_unchanged"),
}


def _with_row(v, i, **values):
    edit = confirm_all(v)
    edit["entries"][i].update(values)
    return edit


def _with_added(v, n):
    edit = confirm_all(v)
    edit["entries"] += [{"entry_id": None, "drug": f"zyx{i}", "tag": "new", "dose": None, "route": None, "frequency": None,
                         "previous_dose": None, "previous_frequency": None} for i in range(n)]
    return edit


@pytest.mark.parametrize("name", sorted(n for n in STEP_ROUTES if STEP_ROUTES[n] is not None))
def test_whatever_a_step_edit_stores_the_next_get_and_post_accept(gate, fake_ddb, name):
    """The same property for the two step units: is there a value apply_5a_edit or clean_advice
    stores that the load refuses? Each boundary is stored by a POST and read back."""
    unit, make, recorded = STEP_ROUTES[name]
    assert len("Rest. " * 666 + "Rest") == RR.MAX_ADVICE_CHARS
    app, _ = gate()
    v = view(app)
    if unit == U5B:
        status, v = post(app, v, U5A, "edit", confirm_all(v))
        assert status == 201
    status, v = post(app, v, unit, "edit", make(v))
    assert status == 201, v
    assert v["units"][unit]["state"]["action"] == recorded
    v = _same_on_the_next_read(app, v)
    other = U5B if unit == U5A else U5A
    status, v = post(app, v, other, "accept")
    assert status == 201, v
    _same_on_the_next_read(app, v)
    for doc in RR.DOCS:
        action = "reject" if "[" in v["units"][doc]["text"].split("\n\n", 1)[-1] and doc == "part_c" else "accept"
        status, v = post(app, v, doc, action)
        assert status == 201, (doc, v)
        _same_on_the_next_read(app, v)
    assert v["finalised"] is True


def test_a_medicine_the_model_wrote_with_a_tab_cannot_be_accepted_in_5a_nor_sent_back_in_an_edit(gate, fake_ddb):
    """Why no stored 5a edit can hold such a value: every row of an edit goes through the typed
    rules, the unchanged ones too, so the edit is refused and nothing is stored. And since W10
    PR B (R2) the entry cannot be accepted as written either: it carries the review's own mark,
    and is changed or removed (tests/test_review_values.py has the class)."""
    app, _ = gate(recon=_with_in_a_medicine("\t"))
    v = view(app)
    before = snapshot(fake_ddb)
    status, body = post(app, v, U5A, "edit", confirm_all(v))
    assert (status, body) == (422, {"ok": False, "error": "edit_invalid", "detail": {"entry": 0, "field": "frequency"}})
    assert post(app, v, U5A, "accept") == (409, {"ok": False, "error": "marks_unresolved",
                                                 "detail": {"entries": [0], "not_typable": [0]}})
    assert fake_ddb.items == before
    edit = confirm_all(v)
    edit["entries"][0]["frequency"] = "TDS daily"
    status, v = post(app, v, U5A, "edit", edit)
    assert status == 201
    _same_on_the_next_read(app, v)


def test_a_stored_acceptance_of_a_part_c_that_holds_a_note_to_the_clinician_closes_the_review(gate, fake_ddb):
    """Judging an accepted text by its path keeps that path's checks. PART C cannot be accepted
    while it holds a note to the clinician (here: no medicines are recorded). So a stored
    accepted_unchanged for it, with the rendered text to the letter, is not a decision this
    function stores."""
    app, _ = gate(recon=_recon("not_documented", []))
    v = _steps_accepted(app)
    assert "[" in _body_of(v, "part_c")
    assert post(app, v, "part_c", "accept") == (422, {"ok": False, "error": "clinician_note_in_part_c"})
    _store_document_decision(fake_ddb, v, "part_c", _body_of(v, "part_c"), action="accepted_unchanged")
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


# --- new P1 2 --------------------------------------------------------------------------------------
# CLASS (as ruled at re-check 1): a text refused although an arrangement exists that gives every
# required block a qualifying place with no two places overlapping.
# AFTER RE-CHECK 2 (the author's ruling of 12 Dec 2026): that rule, and its search, are gone. A final
# text keeps the blocks IN THE ORDER THEY WERE RENDERED. So Codex's re-check 1 case has two halves
# now: with the quotation in the advice and the sections as rendered, the text is accepted, as
# before; with the advice section MOVED above the box it is refused. The sentence shown is today's
# ("... is missing or changed ..."); the word "moved" is carried to PR B's wording review.

def _advice_that_quotes_the_box(gate):
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")))
    v = _steps_accepted(app)
    box = _block_lines(app, "part_c", "medications")
    status, v = post(app, v, U5B, "edit", {"advice": "\n".join(box)})
    assert status == 201, v
    c = _body_of(v, "part_c")
    box_text, section = "\n".join(box) + "\n\n", "\n".join(_block_lines(app, "part_c", "safety_net")) + "\n"
    assert c.count(box_text) == 2 and c.endswith(section)
    head, rest = c[:c.index(box_text)], c[c.index(box_text):-len(section)]
    assert head + rest + section == c
    moved = head + section + "\n" + rest.rstrip("\n") + "\n"          # the whole advice section above the real box
    assert moved != c and sorted(moved.split("\n")) == sorted(c.split("\n"))
    return app, v, c, moved, box_text, section


def test_codex_typed_advice_that_quotes_the_box_is_accepted_with_the_two_sections_as_rendered(gate, fake_ddb):
    """Codex's re-check 1 case, the half that still holds. Both sections are there, whole and
    apart, each ending as it must, in the order rendered; the quotation of the box is inside the
    advice section and is the section's text."""
    app, v, c, _moved, _box, _section = _advice_that_quotes_the_box(gate)
    text = c.replace("1 week", "7 days")
    status, v = post(app, v, "part_c", "edit", {"text": text})
    assert status == 201, v
    assert v["units"]["part_c"]["final_text"] == text
    _same_on_the_next_read(app, v)


def test_with_the_advice_section_moved_above_the_box_the_text_is_refused(gate, fake_ddb):
    """The other half, INVERTED by the ruling of 12 Dec 2026: cfb55a0 accepted this text (201).
    A protected block moved out of its rendered order is refused. The block named is the one
    that no longer follows the block rendered before it: the advice section."""
    app, v, c, moved, _box, _section = _advice_that_quotes_the_box(gate)
    before = snapshot(fake_ddb)
    assert post(app, v, "part_c", "edit", {"text": moved}) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_c", "safety_net")})
    assert fake_ddb.items == before
    status, v = post(app, v, "part_c", "accept")                       # as rendered, it is accepted
    assert status == 201, v


@pytest.mark.parametrize("order", ["as_rendered", "advice_section_moved_above_the_box"])
def test_with_the_real_box_deleted_the_quotation_in_the_advice_is_still_not_the_box(gate, fake_ddb, order):
    app, v, c, moved, box_text, _section = _advice_that_quotes_the_box(gate)
    text = c if order == "as_rendered" else moved
    without_the_box = text[:text.rindex(box_text)] + text[text.rindex(box_text) + len(box_text):] if order != "as_rendered" \
        else text.replace(box_text, "", 1)
    assert without_the_box.count(box_text) == 1                          # the quotation, inside the advice
    before = snapshot(fake_ddb)
    assert post(app, v, "part_c", "edit", {"text": without_the_box}) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_c", "medications")})
    assert fake_ddb.items == before


def test_a_decision_saved_with_the_two_sections_moved_closes_the_review_the_version_boundary(gate, fake_ddb):
    """THE VERSION BOUNDARY (the author's ruling of 12 Dec 2026; ADR-013). cfb55a0 stored this
    decision and reopened it. A final text with its protected blocks out of the rendered order
    is not one this function stores any more, so the stored decision closes the review, as
    every stored text the rules refuse does: 409 not_reviewable. Nothing is live before W11."""
    app, v, _c, moved, _box, _section = _advice_that_quotes_the_box(gate)
    _store_document_decision(fake_ddb, v, "part_c", moved)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


# --- new P2 3 --------------------------------------------------------------------------------------
# CLASS: a final text stored where none belongs. A `finals` entry is allowed only under a
# document's key, with a decision for that document that is not a rejection. Anything else closes
# the review: a step unit's key, a key that is no unit, a document with no decision.

def _reject_step(unit):
    def apply(r, v):
        r["units"][unit] = {"seq": r["seqs"].get(unit, 0) + 1, "action": "rejected", "bound": v["units"][unit]["sha256"]}
        r["seqs"][unit] = r["units"][unit]["seq"]
        r["finals"][unit] = "A final text where none belongs.\n"
    return apply


FINALS_WHERE_NONE_BELONGS = {
    "under_a_rejected_5a": _reject_step(U5A),                          # Codex's two cases
    "under_a_rejected_5b": _reject_step(U5B),
    "under_a_decided_5a": lambda r, v: r["finals"].update({U5A: "x\n"}),
    "under_a_decided_5b": lambda r, v: r["finals"].update({U5B: "x\n"}),
    "under_a_key_that_is_no_unit": lambda r, v: r["finals"].update(part_d="x\n"),
    "under_an_empty_key": lambda r, v: r["finals"].update({"": "x\n"}),
    "under_a_document_with_no_decision": lambda r, v: r["finals"].update(part_c=_body_of(v, "part_c")),
    "finals_is_a_list": lambda r, v: r.update(finals=[]),
    "finals_is_null": lambda r, v: r.update(finals=None),
    # Codex re-check 2, P2 3. CLASS: a final text under a document key whose decision is not a
    # decision as this function stores one — {seq, action, bound, steps}, each of its kind. Codex's
    # three rows first: null, an empty object, a scalar. (PART C has no decision in this review; PART
    # B has one, accepted as rendered, with its text.)
    "under_a_document_whose_decision_is_null": lambda r, v: _under_part_c(r, v, None),
    "under_a_document_whose_decision_is_an_empty_object": lambda r, v: _under_part_c(r, v, {}),
    "under_a_document_whose_decision_is_a_string": lambda r, v: _under_part_c(r, v, "accepted_unchanged"),
    "under_a_document_whose_decision_is_a_number": lambda r, v: _under_part_c(r, v, 1),
    "under_a_document_whose_decision_is_true": lambda r, v: _under_part_c(r, v, True),
    "under_a_document_whose_decision_is_a_list": lambda r, v: _under_part_c(r, v, []),
    "under_a_decision_with_no_action": lambda r, v: r["units"]["part_b"].pop("action"),
    "under_a_decision_with_no_seq": lambda r, v: r["units"]["part_b"].pop("seq"),
    "under_a_decision_with_no_bound": lambda r, v: r["units"]["part_b"].pop("bound"),
    "under_a_decision_with_no_steps": lambda r, v: r["units"]["part_b"].pop("steps"),
    "under_a_decision_with_one_field_more": lambda r, v: r["units"]["part_b"].update(note="x"),
    "under_a_decision_whose_action_the_record_does_not_know": lambda r, v: r["units"]["part_b"].update(action="approved"),
    "under_a_decision_whose_action_is_null": lambda r, v: r["units"]["part_b"].update(action=None),
    "under_a_decision_whose_seq_is_0": lambda r, v: r["units"]["part_b"].update(seq=0),
    "under_a_decision_whose_seq_is_true": lambda r, v: r["units"]["part_b"].update(seq=True),
    "under_a_decision_whose_seq_is_a_string": lambda r, v: r["units"]["part_b"].update(seq="1"),
    "under_a_decision_whose_bound_is_no_hash": lambda r, v: r["units"]["part_b"].update(bound="x"),
    "under_a_decision_whose_bound_is_null": lambda r, v: r["units"]["part_b"].update(bound=None),
    "under_a_decision_whose_steps_are_one_hash": lambda r, v: r["units"]["part_b"].update(steps=["0" * 64]),
    "under_a_decision_whose_steps_are_no_hashes": lambda r, v: r["units"]["part_b"].update(steps=["x", "y"]),
    "under_a_decision_whose_steps_are_a_string": lambda r, v: r["units"]["part_b"].update(steps="0" * 64),
    "under_a_decision_whose_steps_are_an_object_keyed_by_two_hashes": lambda r, v: r["units"]["part_b"].update(
        steps={h: 1 for h in r["units"]["part_b"]["steps"]}),
    "under_a_decision_whose_steps_are_three_hashes": lambda r, v: r["units"]["part_b"].update(
        steps=r["units"]["part_b"]["steps"] + ["0" * 64]),
    "under_a_decision_whose_bound_is_in_capitals": lambda r, v: r["units"]["part_b"].update(
        bound=r["units"]["part_b"]["bound"].upper() if r["units"]["part_b"]["bound"].upper() != r["units"]["part_b"]["bound"] else "A" * 64),
    # A step unit's own decision has no `steps`; one dressed as a document's decision is still a step's.
    "under_a_step_whose_decision_has_a_documents_fields": lambda r, v: (
        r["units"][U5B].update(steps=[v["units"][U5A]["sha256"], v["units"][U5B]["sha256"]]), r["finals"].update({U5B: "x\n"})),
}


def _under_part_c(review, v, decision):
    review["units"]["part_c"] = decision
    review["finals"]["part_c"] = _body_of(v, "part_c")


@pytest.mark.parametrize("name", sorted(FINALS_WHERE_NONE_BELONGS))
def test_a_final_text_stored_where_none_belongs_closes_the_review(gate, fake_ddb, name):
    app, v = _honest_review(gate, fake_ddb)
    review = _review(fake_ddb)
    FINALS_WHERE_NONE_BELONGS[name](review, v)
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


GOOD_DECISION = {"seq": 1, "action": "edited", "bound": "a" * 64, "steps": ["b" * 64, "c" * 64]}
NOT_A_DECISION = {
    "null": None, "an_empty_object": {}, "a_string": "edited", "a_number": 1, "true": True, "a_list": [GOOD_DECISION],
    "no_seq": {k: v for k, v in GOOD_DECISION.items() if k != "seq"},
    "no_action": {k: v for k, v in GOOD_DECISION.items() if k != "action"},
    "no_bound": {k: v for k, v in GOOD_DECISION.items() if k != "bound"},
    "no_steps": {k: v for k, v in GOOD_DECISION.items() if k != "steps"},
    "one_field_more": dict(GOOD_DECISION, note="x"),
    "seq_0": dict(GOOD_DECISION, seq=0), "seq_below_0": dict(GOOD_DECISION, seq=-1), "seq_true": dict(GOOD_DECISION, seq=True),
    "seq_a_string": dict(GOOD_DECISION, seq="1"), "seq_a_fraction": dict(GOOD_DECISION, seq=1.0), "seq_null": dict(GOOD_DECISION, seq=None),
    # Codex re-check 3, P2: the writer stops at REC.MAX_SEQ (99)
    "seq_100": dict(GOOD_DECISION, seq=100), "seq_101": dict(GOOD_DECISION, seq=101), "seq_far_over": dict(GOOD_DECISION, seq=10 ** 9),
    "an_action_the_record_does_not_know": dict(GOOD_DECISION, action="approved"), "action_null": dict(GOOD_DECISION, action=None),
    "action_a_list": dict(GOOD_DECISION, action=["edited"]),
    "bound_short": dict(GOOD_DECISION, bound="a" * 63), "bound_long": dict(GOOD_DECISION, bound="a" * 65),
    "bound_not_hex": dict(GOOD_DECISION, bound="g" * 64), "bound_in_capitals": dict(GOOD_DECISION, bound="A" * 64),
    "bound_null": dict(GOOD_DECISION, bound=None), "bound_a_number": dict(GOOD_DECISION, bound=5),
    "steps_one_hash": dict(GOOD_DECISION, steps=["b" * 64]), "steps_three_hashes": dict(GOOD_DECISION, steps=["b" * 64] * 3),
    "steps_empty": dict(GOOD_DECISION, steps=[]), "steps_not_hashes": dict(GOOD_DECISION, steps=["b" * 64, "x"]),
    "steps_a_number_among_them": dict(GOOD_DECISION, steps=["b" * 64, 5]),
    "steps_a_string": dict(GOOD_DECISION, steps="b" * 64), "steps_null": dict(GOOD_DECISION, steps=None),
    "steps_an_object_keyed_by_two_hashes": dict(GOOD_DECISION, steps={"b" * 64: 1, "c" * 64: 2}),
}


def test_the_shape_of_a_document_decision_is_what_this_function_stores(gate, fake_ddb):
    app, _ = gate()
    for action in ("accepted_unchanged", "edited", "rejected"):
        assert app._is_document_decision(dict(GOOD_DECISION, action=action)) is True
    assert app._is_document_decision(dict(GOOD_DECISION, seq=7)) is True
    assert REC.MAX_SEQ == 99 and app._is_document_decision(dict(GOOD_DECISION, seq=99)) is True      # the last the writer stores
    for name, value in NOT_A_DECISION.items():
        assert app._is_document_decision(value) is False, name
    # ... and it is the shape of the decisions a real review stores for its documents.
    v = through_steps(app)
    for doc, action in (("part_a", "accept"), ("part_b", "reject")):
        status, v = post(app, v, doc, action)
        assert status == 201, v
    stored = _review(fake_ddb)["units"]
    assert app._is_document_decision(stored["part_a"]) and app._is_document_decision(stored["part_b"])
    assert not app._is_document_decision(stored[U5A]) and not app._is_document_decision(stored[U5B])    # a step's has no `steps`


GOOD_STEP_DECISION = {"seq": 1, "action": "edited", "bound": "a" * 64}
NOT_A_STEP_DECISION = {       # Codex re-check 3, P2: a step unit's decision as stored is exactly seq, action and bound
    "null": None, "an_empty_object": {}, "a_string": "edited", "a_number": 1, "true": True, "a_list": [GOOD_STEP_DECISION],
    "a_documents_decision": dict(GOOD_DECISION),
    "no_seq": {k: v for k, v in GOOD_STEP_DECISION.items() if k != "seq"},
    "no_action": {k: v for k, v in GOOD_STEP_DECISION.items() if k != "action"},
    "no_bound": {k: v for k, v in GOOD_STEP_DECISION.items() if k != "bound"},
    "one_field_more": dict(GOOD_STEP_DECISION, note="x"),
    "seq_0": dict(GOOD_STEP_DECISION, seq=0), "seq_below_0": dict(GOOD_STEP_DECISION, seq=-1), "seq_100": dict(GOOD_STEP_DECISION, seq=100),
    "seq_true": dict(GOOD_STEP_DECISION, seq=True), "seq_a_string": dict(GOOD_STEP_DECISION, seq="1"),
    "seq_a_fraction": dict(GOOD_STEP_DECISION, seq=1.0), "seq_null": dict(GOOD_STEP_DECISION, seq=None),
    "an_action_the_record_does_not_know": dict(GOOD_STEP_DECISION, action="approved"), "action_null": dict(GOOD_STEP_DECISION, action=None),
    "bound_short": dict(GOOD_STEP_DECISION, bound="a" * 63), "bound_in_capitals": dict(GOOD_STEP_DECISION, bound="A" * 64),
    "bound_null": dict(GOOD_STEP_DECISION, bound=None), "bound_a_number": dict(GOOD_STEP_DECISION, bound=5),
}


def test_the_shape_of_a_step_units_decision_is_what_this_function_stores(gate, fake_ddb):
    app, _ = gate()
    for action in ("accepted_unchanged", "edited", "rejected"):
        assert app._is_step_decision(dict(GOOD_STEP_DECISION, action=action)) is True
    assert app._is_step_decision(dict(GOOD_STEP_DECISION, seq=99)) is True
    for name, value in NOT_A_STEP_DECISION.items():
        assert app._is_step_decision(value) is False, name
    v = through_steps(app)
    status, v = post(app, v, U5B, "reject")
    assert status == 201, v
    stored = _review(fake_ddb)["units"]
    assert app._is_step_decision(stored[U5A]) and app._is_step_decision(stored[U5B])
    assert stored[U5B]["action"] == "rejected" and not app._is_document_decision(stored[U5A])


def test_a_final_text_under_a_document_whose_decision_is_no_longer_current_is_dropped_with_it(gate, fake_ddb):
    """Not in the class, and unchanged: the function itself leaves this state behind when a deploy
    changes a render. The decision is dropped with its text and is not judged (round 1's ruling)."""
    app, v = _honest_review(gate, fake_ddb)
    review = _review(fake_ddb)
    review["units"]["part_b"]["bound"] = "0" * 64
    _store_review(fake_ddb, review)
    v = view(app)
    assert v["units"]["part_b"]["state"] is None and v["units"]["part_b"]["final_text"] is None
    assert v["units"]["part_a"]["state"]["action"] == "edited"


# =====================================================================================================
# Codex re-check 2 on PR #24 (at cfb55a0), 12 Dec 2026. The tripwire set at re-check 1 fired.
# =====================================================================================================

# --- new P1 1 ----------------------------------------------------------------------------------------
# CLASS: a required block SEARCHED FOR in the rendered text, and found where it is not. Codex's case is
# PART C's pinned line. Typed advice quotes the pinned sentence on a line of its own, indented; the
# search took the quotation for the pinned line, although the real one is the last line of the section.
# Then PART C could not be accepted as rendered (422), and a review saved by the head before reopened
# as 409. The class is closed by design, not by a better search: a block stands where the code that
# laid the document out says it put it, and the pinned line IS the last line of the advice section.
# The table: every way typed advice can hold a pinned sentence before the real one.

QUOTES_THE_PINNED_SENTENCE = {
    "indented_on_a_line_of_its_own": "Rest.\n " + SN.ADULT_LINE,                       # Codex's case
    "indented_by_three_with_advice_after": "Rest.\n   " + SN.ADULT_LINE + "\nDrink water.",
    "to_the_letter_on_a_line_of_its_own": "Rest.\n" + SN.ADULT_LINE,
    "to_the_letter_then_more_advice": SN.ADULT_LINE + "\nRest.",
    "twice_indented": "Rest.\n " + SN.ADULT_LINE + "\n  " + SN.ADULT_LINE + "\nDrink water.",
    "inside_a_sentence": "Remember: " + SN.ADULT_LINE,
    "the_other_audiences_sentence_indented": "Rest.\n " + SN.PAEDIATRIC_LINE,
    "under_the_sections_own_heading": "Rest.\nAdvice and getting help\n" + SN.ADULT_LINE,
}


def _required(app, doc, block):
    st = app._load(F.USER, F.JOB, {})
    return next(b for b in st.render["required"][doc] if b["block"] == block)


@pytest.mark.parametrize("name", sorted(QUOTES_THE_PINNED_SENTENCE))
def test_codex_typed_advice_that_quotes_the_pinned_sentence_leaves_the_real_line_pinned(gate, fake_ddb, name):
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, U5B, "edit", {"advice": QUOTES_THE_PINNED_SENTENCE[name]})
    assert status == 201, v
    c = _body_of(v, "part_c")
    assert c.endswith("\n\n" + SN.ADULT_LINE + "\n")
    # The pinned line the gate holds is the LAST line of the advice section: the real one.
    lines = c.split("\n")
    pinned, section = _required(app, "part_c", "pinned_line"), _required(app, "part_c", "safety_net")
    assert pinned["lines"] == [SN.ADULT_LINE]
    assert pinned["start"] == section["start"] + len(section["lines"]) - 1 == len(lines) - 2
    assert section["lines"][0] == "Advice and getting help" and lines[section["start"] - 1] == ""
    _same_on_the_next_read(app, v)
    # The real line cannot be typed over while the quotation stays ...
    typed_over = c[:-len(SN.ADULT_LINE) - 1] + "Come back if you are worried.\n"
    assert typed_over.count(SN.ADULT_LINE) == c.count(SN.ADULT_LINE) - 1
    before = snapshot(fake_ddb)
    assert post(app, v, "part_c", "edit", {"text": typed_over}) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_c", "pinned_line")})
    assert fake_ddb.items == before
    # ... an edit that leaves the blocks alone is taken ...
    assert post(app, v, "part_c", "edit", {"text": c.replace("1 week", "7 days")})[0] == (201 if "1 week" in c else 422)
    v = view(app)
    # ... and PART C is accepted as rendered, and the review reopens (Codex: 422, then 409).
    status, v = post(app, v, "part_c", "accept")
    assert status == 201, v
    assert v["units"]["part_c"]["state"]["action"] == "accepted_unchanged" and v["units"]["part_c"]["final_text"] == c
    _same_on_the_next_read(app, v)


@pytest.mark.parametrize("name", sorted(QUOTES_THE_PINNED_SENTENCE))
def test_codex_a_review_saved_by_the_head_before_reopens_when_the_advice_quotes_the_pinned_sentence(gate, fake_ddb, name):
    """81e5c15 stored PART C accepted as rendered. cfb55a0 answered 409 not_reviewable for that
    review on every route, before and after the flip."""
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, U5B, "edit", {"advice": QUOTES_THE_PINNED_SENTENCE[name]})
    assert status == 201, v
    c = _body_of(v, "part_c")
    _store_document_decision(fake_ddb, v, "part_c", c, action="accepted_unchanged")
    v = view(app)
    assert v["units"]["part_c"]["state"]["action"] == "accepted_unchanged" and v["units"]["part_c"]["final_text"] == c
    for doc in ("part_a", "part_b"):
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
    assert v["finalised"] is True and v["units"]["part_c"]["can_release"] is True
    _same_on_the_next_read(app, v)


# --- new P2 2 ----------------------------------------------------------------------------------------
# Codex: the pair of blocks the body called hypothetical is reachable. A model-written medicine holds a
# line break, and its last lines read as the FIRST lines of PART C's advice section. Nothing is claimed
# about such a pair any more: the rule is the order. The two stand apart, in order, as rendered; a text
# in which the box's last lines are made to serve as the section's first lines is refused.

def _a_box_that_ends_as_the_section_begins(gate):
    app, _ = gate(recon=_with_lines_inside("Advice and getting help", "Rest at home.", indent=""))
    v = _held_by_the_mark(app)
    status, v = post(app, v, U5B, "edit", {"advice": "Rest at home.\ndaily — new medicine"})
    return app, status, v


def test_codex_a_medicine_whose_last_lines_read_as_the_first_lines_of_the_advice_section(gate, fake_ddb):
    app, status, v = _a_box_that_ends_as_the_section_begins(gate)
    assert status == 201, v
    box, section = _required(app, "part_c", "medications"), _required(app, "part_c", "safety_net")
    shared = next(n for n in range(len(section["lines"]) - 1, 0, -1) if box["lines"][-n:] == section["lines"][:n])
    assert shared >= 2                                                 # the box ends as the section begins
    c = _body_of(v, "part_c")
    lines = c.split("\n")
    box_end, section_end = box["start"] + len(box["lines"]), section["start"] + len(section["lines"])
    assert lines[box["start"]:box_end] == box["lines"] and lines[section["start"]:section_end] == section["lines"]
    assert box_end < section["start"]                                  # apart, and in order, as rendered
    # As rendered: accepted, with or without an edit to the prose.
    assert "1 week" in c and _judged(app, "part_c", c.replace("1 week", "7 days"))[0] == 201
    # Overlapping — everything between the two deleted, and the box's last lines made to serve as the
    # section's first lines. Each block still reads whole, to the letter, and ends: refused all the same.
    fused_lines = lines[:box_end] + section["lines"][shared:] + lines[section_end:]
    fused = "\n".join(fused_lines)
    at = box_end - shared
    assert fused_lines[at:at + len(section["lines"])] == section["lines"] and fused_lines[box["start"]:box_end] == box["lines"]
    before = snapshot(fake_ddb)
    assert _judged(app, "part_c", fused) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_c", "safety_net")})
    assert fake_ddb.items == before
    assert _judged(app, "part_c", None)[0] == 201


# =====================================================================================================
# Codex re-check 3 on PR #24 (at 1218ca6), 12 Dec 2026. The author's rulings of the same day, about 14:55.
# =====================================================================================================

# --- P1 ----------------------------------------------------------------------------------------------
# CLASS: the `pinned_line` clause of `missing_block` counted a place of the advice section's OTHER lines
# (every line but its last, the pinned line) wherever they stood — inside another protected block
# included. Step 1 of the naming rule already refuses that kind of place ("no place of its own"). Codex's
# case: a medicine whose frequency holds the line "Advice and getting help"; with no advice the section is
# that heading and the pinned line; the clinician deletes only the real heading. The refusal named
# `pinned_line`, and the SPA said the standard seek-help line was missing or changed. It stood, unchanged,
# at the end of the document.
# THE RULE: `pinned_line` is named only when the advice section is the block to name, stands nowhere
# whole, and its other lines stand at a place of their own — not inside a place where another required
# block stands. Otherwise the advice section is named.

HEADING_C = "Advice and getting help"
OTHER_WORDS = "Come back if you are worried."
CHANGES_TO_THE_SECTION = {   # name: (PART C's lines, the section's first line, the line after its last) -> the text; the block named
    "only_the_real_heading_deleted": (lambda L, s, e: L[:s] + L[s + 1:], "safety_net"),                    # Codex's case
    "the_real_heading_typed_over": (lambda L, s, e: L[:s] + ["Advice"] + L[s + 1:], "safety_net"),
    "the_whole_section_deleted": (lambda L, s, e: L[:s] + L[e:], "safety_net"),
    "the_heading_deleted_and_the_pinned_line_typed_over": (
        lambda L, s, e: L[:s] + L[s + 1:e - 1] + [OTHER_WORDS] + L[e:], "safety_net"),
    # The controls: the pinned line is what changed, and the section's other lines stand where they stood.
    "only_the_pinned_line_typed_over": (lambda L, s, e: L[:e - 1] + [OTHER_WORDS] + L[e:], "pinned_line"),
    "the_pinned_line_deleted": (lambda L, s, e: L[:e - 1] + L[e:], "pinned_line"),
    "the_pinned_line_alone_moved_out_of_its_section": (lambda L, s, e: [L[e - 1], ""] + L[:e - 1] + L[e:], "pinned_line"),
}


@pytest.mark.parametrize("copy_inside", [True, False], ids=["a_copy_inside_the_medicine", "no_copy"])
@pytest.mark.parametrize("advice", [None, "Rest at home."], ids=["no_advice", "with_advice"])
@pytest.mark.parametrize("name", sorted(CHANGES_TO_THE_SECTION))
def test_codex_a_copy_of_the_sections_other_lines_inside_a_medicine_does_not_change_the_block_named(
        gate, fake_ddb, name, advice, copy_inside):
    """The block a refusal names is the same with the copy inside the medicine and without it. With
    the copy, and only the real heading deleted, 1218ca6 named the pinned line (Codex: base, 81e5c15
    and cfb55a0 named the advice section)."""
    others = [HEADING_C] + ([advice, ""] if advice else [])          # the section's lines, less its last
    app, _ = gate(recon=_with_lines_inside(*(others if copy_inside else ["with food"]), indent=""))
    v = _held_by_the_mark(app)
    if advice:
        status, v = post(app, v, U5B, "edit", {"advice": advice})
        assert status == 201, v
    box, section = _required(app, "part_c", "medications"), _required(app, "part_c", "safety_net")
    assert section["lines"] == others + [SN.ADULT_LINE]
    held_in_the_box = any(box["lines"][k:k + len(others)] == others for k in range(len(box["lines"])))
    assert held_in_the_box is copy_inside
    lines = _body_of(v, "part_c").split("\n")
    s, e = section["start"], section["start"] + len(section["lines"])
    assert lines[s:e] == section["lines"] and lines[e:] == [""] and box["start"] + len(box["lines"]) < s
    change, named = CHANGES_TO_THE_SECTION[name]
    text = "\n".join(change(lines, s, e))
    if name == "only_the_real_heading_deleted":      # the pinned sentence is there, once, unchanged, at the end
        assert text.count(SN.ADULT_LINE) == 1 and text.rstrip("\n").endswith("\n" + SN.ADULT_LINE)
        assert text.count(HEADING_C) == (1 if copy_inside else 0)
    before = snapshot(fake_ddb)
    assert _judged(app, "part_c", text) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_c", named)})
    assert fake_ddb.items == before
    assert _judged(app, "part_c", None)[0] == 201                     # and as rendered it is a text the gate takes


# The author's ruling of 12 Dec 2026, about 15:55 (decision 1): "not inside" did not close the class. With the
# medicine of re-check 2's P2 2 — its last lines read as the advice section's first lines — the section's
# other lines stand on the box's last lines and the blank line under it: a place that SHARES lines with the
# box and is not inside it. With only the real heading deleted, `pinned_line` was still named. THE RULE NOW:
# the other lines must stand at a place that shares no line with any place where another required block
# stands. Naming the whole section is never untrue, so the stricter check can only fall back to the true name.

@pytest.mark.parametrize("name", sorted(CHANGES_TO_THE_SECTION))
def test_the_sections_other_lines_on_lines_shared_with_the_medicines_box_do_not_change_the_block_named(gate, fake_ddb, name):
    app, status, v = _a_box_that_ends_as_the_section_begins(gate)
    assert status == 201, v
    box, section = _required(app, "part_c", "medications"), _required(app, "part_c", "safety_net")
    others = section["lines"][:-1]
    lines = _body_of(v, "part_c").split("\n")
    s, e = section["start"], section["start"] + len(section["lines"])
    box_end = box["start"] + len(box["lines"])
    # The other lines stand twice: where the section is, and on the box's last lines and the line under it.
    at = [k for k in range(len(lines)) if lines[k:k + len(others)] == others]
    assert at == [box_end - (len(others) - 1), s] and at[0] > box["start"] and at[0] + len(others) == box_end + 1
    assert not any(box["lines"][k:k + len(others)] == others for k in range(len(box["lines"])))     # not INSIDE the box
    change, named = CHANGES_TO_THE_SECTION[name]
    text = "\n".join(change(lines, s, e))
    if name == "only_the_real_heading_deleted":
        assert text.count(SN.ADULT_LINE) == 1 and text.rstrip("\n").endswith("\n" + SN.ADULT_LINE)
    before = snapshot(fake_ddb)
    assert _judged(app, "part_c", text) == (
        422, {"ok": False, "error": "required_block_missing", "detail": _told(v, "part_c", named)})
    assert fake_ddb.items == before
    assert _judged(app, "part_c", None)[0] == 201                     # and as rendered it is a text the gate takes


# --- P2 ----------------------------------------------------------------------------------------------
# CLASS: what the reader accepts must be exactly what the writer can store. Codex's case: a stored PART A
# decision numbered 100, with its counter at 100, was read back and survived finalisation, although the
# writer stops at REC.MAX_SEQ (99: `review_limit`, and review_record.sort_key refuses the key). What the
# writer stores about sequence, and so what is held on every load:
#   - a counter (`seqs`) per unit that has ever been decided: a whole number from 1 to 99, under a unit's key;
#   - a decision's `seq` is its unit's counter (both are set by the same write; a decision is only ever
#     replaced or dropped, never left behind a later one);
#   - a decision is an object of exactly seq, action and bound — and steps, for a document.
# The counters, and a decision that a final text is stored under, are held before anything is dropped;
# every decision that is KEPT is held after. A refusal closes the review: 409 not_reviewable, every route.

def _one_of_each(gate, fake_ddb):
    """5a edited (1), 5b edited (2), PART A edited with its text (1), PART B accepted with its text (1)."""
    app, v = _honest_review(gate, fake_ddb)
    assert _review(fake_ddb)["seqs"] == {U5A: 1, U5B: 2, "part_a": 1, "part_b": 1}
    return app, v


def _with_a_rejection(gate, fake_ddb):
    """Both steps decided and PART B rejected: a document decision with no final text."""
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, "part_b", "reject")
    assert status == 201 and "part_b" not in _review(fake_ddb)["finals"]
    return app, v


def _with_a_rejected_step(gate, fake_ddb):
    """5a edited and 5b rejected: a step unit's decision that is kept and is a rejection."""
    app, _ = gate()
    v = view(app)
    status, v = post(app, v, U5A, "edit", confirm_all(v))
    assert status == 201, v
    status, v = post(app, v, U5B, "reject")
    assert status == 201 and _review(fake_ddb)["units"][U5B]["action"] == "rejected"
    return app, v


def _numbered(unit, n, *, stale=False):
    def apply(r, v):
        r["units"][unit]["seq"] = r["seqs"][unit] = n
        if stale:
            r["units"][unit]["bound"] = "0" * 64
    return apply


def _stale(unit, then):
    def apply(r, v):
        r["units"][unit]["bound"] = "0" * 64
        then(r, v)
    return apply


DECIDED = (U5A, U5B, "part_a", "part_b")
SEQUENCE_REFUSED = {      # name: (the review it starts from, the change to what is stored)
    # Codex's case, for each kind of decision: numbered 100, the counter with it.
    **{f"{u}_numbered_100": (_one_of_each, _numbered(u, 100)) for u in DECIDED},
    "part_a_numbered_101": (_one_of_each, _numbered("part_a", 101)),
    "a_rejected_document_numbered_100": (_with_a_rejection, _numbered("part_b", 100)),
    # ... and stale: refused before it is dropped.
    **{f"a_stale_{u}_numbered_100": (_one_of_each, _numbered(u, 100, stale=True)) for u in DECIDED},
    # The counter alone, for a unit with no decision.
    "a_counter_of_100": (_one_of_each, lambda r, v: r["seqs"].update(part_c=100)),
    "a_counter_of_0": (_one_of_each, lambda r, v: r["seqs"].update(part_c=0)),
    "a_counter_below_0": (_one_of_each, lambda r, v: r["seqs"].update(part_c=-1)),
    "a_counter_that_is_true": (_one_of_each, lambda r, v: r["seqs"].update(part_c=True)),
    "a_counter_that_is_a_string": (_one_of_each, lambda r, v: r["seqs"].update(part_c="1")),
    "a_counter_that_is_a_fraction": (_one_of_each, lambda r, v: r["seqs"].update(part_c=1.0)),
    "a_counter_that_is_null": (_one_of_each, lambda r, v: r["seqs"].update(part_c=None)),
    "a_counter_that_is_a_list": (_one_of_each, lambda r, v: r["seqs"].update(part_c=[1])),
    "a_counter_under_a_key_that_is_no_unit": (_one_of_each, lambda r, v: r["seqs"].update(part_d=1)),
    "the_counters_are_a_list": (_one_of_each, lambda r, v: r.update(seqs=[])),
    "the_counters_are_null": (_one_of_each, lambda r, v: r.update(seqs=None)),
    "the_counters_are_a_string": (_one_of_each, lambda r, v: r.update(seqs="part_a")),
    "no_counters": (_one_of_each, lambda r, v: r.pop("seqs")),
    # A decision's number is its unit's counter.
    **{f"{u}_behind_its_counter": (_one_of_each, lambda r, v, u=u: r["seqs"].update({u: r["seqs"][u] + 1})) for u in DECIDED},
    **{f"{u}_ahead_of_its_counter": (_one_of_each, lambda r, v, u=u: r["units"][u].update(seq=r["seqs"][u] + 1)) for u in DECIDED},
    **{f"{u}_with_no_counter": (_one_of_each, lambda r, v, u=u: r["seqs"].pop(u)) for u in DECIDED},
    "a_rejected_document_behind_its_counter": (_with_a_rejection, lambda r, v: r["seqs"].update(part_b=2)),
    "a_stale_part_a_behind_its_counter": (_one_of_each, _stale("part_a", lambda r, v: r["seqs"].update(part_a=2))),
    "a_stale_part_b_ahead_of_its_counter": (_one_of_each, _stale("part_b", lambda r, v: r["units"]["part_b"].update(seq=2))),
    # A number that only EQUALS the counter: true is 1 and 2.0 is 2, and neither is a number the writer stores.
    "5a_numbered_true": (_one_of_each, lambda r, v: r["units"][U5A].update(seq=True)),
    "5b_numbered_2_point_0": (_one_of_each, lambda r, v: r["units"][U5B].update(seq=2.0)),
    "a_rejected_document_numbered_true": (_with_a_rejection, lambda r, v: r["units"]["part_b"].update(seq=True)),
    # A decision that is kept is a decision as stored: a step unit's has exactly seq, action and bound ...
    "5a_with_one_field_more": (_one_of_each, lambda r, v: r["units"][U5A].update(note="x")),
    "5b_with_a_documents_steps": (_one_of_each, lambda r, v: r["units"][U5B].update(
        steps=[v["units"][U5A]["sha256"], v["units"][U5B]["sha256"]])),
    "5a_with_no_seq": (_one_of_each, lambda r, v: r["units"][U5A].pop("seq")),
    "5b_with_no_seq_and_no_counter": (_one_of_each, lambda r, v: (r["units"][U5B].pop("seq"), r["seqs"].pop(U5B))),
    "5a_numbered_with_a_string": (_one_of_each, lambda r, v: r["units"][U5A].update(seq="1")),
    "5b_numbered_null": (_one_of_each, lambda r, v: r["units"][U5B].update(seq=None)),
    # ... a rejected step unit's too ...
    "a_rejected_5b_with_one_field_more": (_with_a_rejected_step, lambda r, v: r["units"][U5B].update(note="x")),
    "a_rejected_5b_behind_its_counter": (_with_a_rejected_step, lambda r, v: r["seqs"].update({U5B: 2})),
    "a_rejected_5b_numbered_100": (_with_a_rejected_step, _numbered(U5B, 100)),
    "a_rejected_5b_numbered_true": (_with_a_rejected_step, lambda r, v: r["units"][U5B].update(seq=True)),
    # ... and a document's with no final text (a rejection) has its steps as well.
    "a_rejected_document_with_no_steps": (_with_a_rejection, lambda r, v: r["units"]["part_b"].pop("steps")),
    "a_rejected_document_whose_steps_are_no_hashes": (_with_a_rejection, lambda r, v: r["units"]["part_b"].update(steps=["x", "y"])),
    "a_rejected_document_whose_steps_are_one_hash": (_with_a_rejection, lambda r, v: r["units"]["part_b"].update(steps=["0" * 64])),
    "a_rejected_document_with_one_field_more": (_with_a_rejection, lambda r, v: r["units"]["part_b"].update(note="x")),
    "a_rejected_document_with_no_seq": (_with_a_rejection, lambda r, v: r["units"]["part_b"].pop("seq")),
}


@pytest.mark.parametrize("name", sorted(SEQUENCE_REFUSED))
def test_codex_a_stored_number_or_decision_the_writer_cannot_store_closes_the_review(gate, fake_ddb, name):
    start, change = SEQUENCE_REFUSED[name]
    app, v = start(gate, fake_ddb)
    review = _review(fake_ddb)
    change(review, v)
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


@pytest.mark.parametrize("unit", DECIDED)
def test_a_current_decision_numbered_99_is_kept_and_its_unit_cannot_be_decided_again(gate, fake_ddb, unit):
    """99 is the last number the writer stores: read back, it stands. The next would be 100: review_limit."""
    app, v0 = _one_of_each(gate, fake_ddb)
    review = _review(fake_ddb)
    _numbered(unit, 99)(review, v0)
    _store_review(fake_ddb, review)
    v = view(app)
    assert v["units"][unit]["state"] == {"action": v0["units"][unit]["state"]["action"], "seq": 99}
    assert {u: v["units"][u]["state"] for u in RR.UNITS if u != unit} == {u: v0["units"][u]["state"] for u in RR.UNITS if u != unit}
    before = snapshot(fake_ddb)
    assert post(app, v, unit, "accept") == (409, {"ok": False, "error": "review_limit"})
    assert fake_ddb.items == before


@pytest.mark.parametrize("doc", ["part_a", "part_b"])
def test_a_stale_decision_numbered_99_is_dropped_with_its_text_as_before(gate, fake_ddb, doc):
    app, v0 = _one_of_each(gate, fake_ddb)
    review = _review(fake_ddb)
    _numbered(doc, 99, stale=True)(review, v0)
    _store_review(fake_ddb, review)
    v = view(app)
    assert v["units"][doc]["state"] is None and v["units"][doc]["final_text"] is None
    other = "part_b" if doc == "part_a" else "part_a"
    assert v["units"][other]["state"] == v0["units"][other]["state"]
    assert post(app, v, doc, "accept") == (409, {"ok": False, "error": "review_limit"})      # its counter is still 99


def test_a_counter_of_99_for_a_unit_with_no_decision_is_kept(gate, fake_ddb):
    app, v0 = _one_of_each(gate, fake_ddb)
    review = _review(fake_ddb)
    review["seqs"]["part_c"] = 99
    _store_review(fake_ddb, review)                                 # the revision moves with the counters
    v = view(app)
    assert v["review_rev"] == v0["review_rev"] + 99 and dict(v, review_rev=v0["review_rev"]) == v0
    assert post(app, v, "part_c", "accept") == (409, {"ok": False, "error": "review_limit"})


@pytest.mark.parametrize("number,finalises", [(99, True), (100, False), (101, False)])
def test_codex_a_stored_part_a_numbered_past_the_limit_cannot_reach_finalisation(gate, fake_ddb, number, finalises):
    """Codex's path: PART A accepted and stored with its number and counter; the documents left are then
    accepted. With 100 and with 101 this finished with 201 and can_release."""
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, "part_a", "accept")
    assert status == 201, v
    review = _review(fake_ddb)
    _numbered("part_a", number)(review, v)
    _store_review(fake_ddb, review)
    if not finalises:
        _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
        # ... and with the review already marked finalised around it: no view, so nothing to release.
        review["finalised_at"] = "2026-12-12T15:00:00+00:00"
        _store_review(fake_ddb, review)
        F.gen_row(fake_ddb)["draft"] = {"BOOL": False}
        status, body, _resp = call(app, "GET")
        assert (status, body) == (409, {"ok": False, "error": "not_reviewable"}) and "can_release" not in json.dumps(body)
        return
    v = view(app)
    for doc in ("part_b", "part_c"):
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
    assert v["finalised"] is True and v["units"]["part_a"]["state"] == {"action": "accepted_unchanged", "seq": 99}
    assert all(v["units"][d]["can_release"] for d in RR.DOCS)
    _same_on_the_next_read(app, v)


def test_a_stale_decision_with_no_text_is_dropped_whatever_its_number_and_its_counter_is_still_held(gate, fake_ddb):
    """Unchanged (round 1's ruling): a decision that is no longer current and has no final text is
    dropped, not judged — it is not accepted. Its unit's COUNTER is never dropped, so it is held."""
    app, v0 = _with_a_rejection(gate, fake_ddb)
    review = _review(fake_ddb)
    review["units"]["part_b"].update(bound="0" * 64, seq=7)          # stale, and not its counter (1)
    _store_review(fake_ddb, review)
    v = view(app)
    assert v["units"]["part_b"]["state"] is None and v["units"][U5A]["state"] == v0["units"][U5A]["state"]
    review["seqs"]["part_b"] = 100
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_every_review_state_the_function_stores_is_read_back_by_the_stricter_reader(gate, fake_ddb):
    """The other direction of the class: the new checks refuse nothing this function stores. A long
    review — every unit decided, edited, rejected and reset, a document dropped by a step edit — is
    read back after every write, and what is stored keeps each decision's number at its counter."""
    app, _ = gate()
    v = view(app)
    script = [(U5A, "edit", "confirm"), (U5B, "accept", None), ("part_a", "accept", None), ("part_b", "reject", None),
              (U5B, "edit", {"advice": "Rest at home."}), ("part_a", "edit", "prose"), ("part_b", "accept", None),
              (U5B, "reject", None), (U5B, "edit", {"advice": "Rest."}), (U5A, "edit", "confirm"),
              ("part_a", "reject", None), ("part_a", "accept", None), ("part_b", "edit", "prose"),
              (U5B, "edit", {"advice": ""}), ("part_b", "accept", None), ("part_a", "accept", None), ("part_c", "accept", None)]
    for unit, action, edit in script:
        if edit == "confirm":
            edit = confirm_all(v)
        elif edit == "prose":
            edit = {"text": v["units"][unit]["text"].replace("1 week", "7 days")}
        status, v = post(app, v, unit, action, edit)
        assert status == 201, (unit, action, v)
        stored = _review(fake_ddb)
        assert all(d["seq"] == stored["seqs"][u] for u, d in stored["units"].items()), stored
        assert all(type(n) is int and 1 <= n <= REC.MAX_SEQ and u in RR.UNITS for u, n in stored["seqs"].items())
        assert all((app._is_document_decision if u in RR.DOCS else app._is_step_decision)(d) for u, d in stored["units"].items())
        _same_on_the_next_read(app, v)
    assert v["finalised"] is True and _review(fake_ddb)["seqs"] == {U5A: 2, U5B: 5, "part_a": 5, "part_b": 4, "part_c": 1}


# --- P2, the rest of the class (the author's rulings of 12 Dec 2026, about 15:55: decisions 4 and 5) ------
# Found by the table of what the writer stores against what the reader checks. Each is the same class as
# the sequence number, and each closes the review: 409 not_reviewable on every route.
#   finalised_at   null, or exactly what the flip writes: the time of the write, as `_now_iso` prints it.
#                  And then the flip's conditions hold of the stored state AS STORED, before anything is
#                  dropped: both step units decided and not rejected, all three documents decided, one
#                  of them not rejected. ("x" used to make the view say `finalised`, with `can_release`
#                  for PART A and PART B, while PART C was undecided and the audit row still a draft.)
#   the state      has exactly its seven keys.
#   recon, advice  null, or an edit that is NOT the draft: the writer stores null for one that is.

FLIP_TIME = "2026-12-12T15:00:00+00:00"


def _finalised_review(gate, fake_ddb, actions=("accept", "accept", "accept")):
    """A finalised review exactly as the function stores it."""
    app, _ = gate()
    v = finalise(app, actions)
    assert v["finalised"] is True and _review(fake_ddb)["finalised_at"] == v["finalised_at"]
    return app, v


def _with_all_three_rejected(gate, fake_ddb):
    app, _ = gate()
    v = finalise(app, ("reject", "reject", "reject"))
    assert v["finalised"] is False
    return app, v


def _with_documents_decided_and_a_step_rejected(gate, fake_ddb):
    """All three documents decided — the last one written here — and 5b rejected."""
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
    status, v = post(app, v, U5B, "reject")
    assert status == 201 and v["finalised"] is False
    _store_document_decision(fake_ddb, v, "part_c", _body_of(v, "part_c"), action="accepted_unchanged")
    return app, view(app)


def _at(value):
    return lambda r, v: r.update(finalised_at=value)


FINALISED_AT_REFUSED = {      # name: (the review it starts from, the change to what is stored)
    # On a review in progress (PART C undecided): no value but null. The first three are the author's.
    "x": (_one_of_each, _at("x")),
    "5": (_one_of_each, _at(5)),
    "true": (_one_of_each, _at(True)),
    "false": (_one_of_each, _at(False)),
    "0": (_one_of_each, _at(0)),
    "an_empty_string": (_one_of_each, _at("")),
    "a_list": (_one_of_each, _at([FLIP_TIME])),
    "an_object": (_one_of_each, _at({"at": FLIP_TIME})),
    # A well-formed time, and the flip's conditions unmet in what is stored.
    "a_time_with_a_document_undecided": (_one_of_each, _at(FLIP_TIME)),
    "a_time_with_all_three_documents_rejected": (_with_all_three_rejected, _at(FLIP_TIME)),
    "a_time_with_a_step_unit_rejected": (_with_documents_decided_and_a_step_rejected, _at(FLIP_TIME)),
    "a_time_with_a_step_unit_undecided": (_finalised_review, lambda r, v: (r["units"].pop(U5A), r["seqs"].pop(U5A))),
    "a_time_with_a_document_gone_from_what_is_stored": (_finalised_review, lambda r, v: (
        r["units"].pop("part_b"), r["seqs"].pop("part_b"), r["finals"].pop("part_b"))),
    "a_time_with_no_decisions_at_all": (_finalised_review, lambda r, v: r.update(units={}, seqs={}, finals={})),
    # The conditions met, and a value the flip does not write.
    "not_a_time": (_finalised_review, _at("x")),
    "a_number": (_finalised_review, _at(1765551600)),
    "true_on_a_finished_review": (_finalised_review, _at(True)),
    "a_time_ending_in_z": (_finalised_review, _at("2026-12-12T15:00:00Z")),
    "a_time_in_another_zone": (_finalised_review, _at("2026-12-12T16:00:00+01:00")),
    "a_time_with_no_zone": (_finalised_review, _at("2026-12-12T15:00:00")),
    "a_time_with_minus_zero": (_finalised_review, _at("2026-12-12T15:00:00-00:00")),
    "a_time_with_a_space_for_the_t": (_finalised_review, _at("2026-12-12 15:00:00+00:00")),
    "a_time_with_one_decimal": (_finalised_review, _at("2026-12-12T15:00:00.5+00:00")),
    "a_date_alone": (_finalised_review, _at("2026-12-12")),
    "a_time_that_is_no_time": (_finalised_review, _at("2026-13-45T25:61:61+00:00")),
    "a_time_with_space_around_it": (_finalised_review, _at(" " + FLIP_TIME)),
    "a_time_and_a_line_after_it": (_finalised_review, _at(FLIP_TIME + "\n")),
}


@pytest.mark.parametrize("marked_reviewed", [False, True], ids=["the_row_a_draft", "the_row_marked_reviewed"])
@pytest.mark.parametrize("name", sorted(FINALISED_AT_REFUSED))
def test_a_stored_finalised_at_that_the_flip_could_not_have_written_closes_the_review(gate, fake_ddb, name, marked_reviewed):
    start, change = FINALISED_AT_REFUSED[name]
    app, v = start(gate, fake_ddb)
    review = _review(fake_ddb)
    change(review, v)
    _store_review(fake_ddb, review)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": not marked_reviewed}
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_the_authors_case_a_stored_x_no_longer_finalises_a_review_in_progress(gate, fake_ddb):
    """Before: GET 200, `finalised` true and `can_release` true for PART A and PART B, with PART C
    undecided and the audit row still a draft."""
    app, v = _one_of_each(gate, fake_ddb)
    assert v["units"]["part_c"]["state"] is None and F.gen_row(fake_ddb)["draft"] == {"BOOL": True}
    review = _review(fake_ddb)
    review["finalised_at"] = "x"
    _store_review(fake_ddb, review)
    status, body, _resp = call(app, "GET")
    assert (status, body) == (409, {"ok": False, "error": "not_reviewable"})
    assert "can_release" not in json.dumps(body) and "finalised" not in json.dumps(body)


@pytest.mark.parametrize("actions", [("accept", "accept", "accept"), ("accept", "reject", "edit"), ("reject", "reject", "accept")])
def test_a_finalised_review_as_the_function_stores_it_reopens(gate, fake_ddb, actions):
    """The other direction: the flip's own state is read back, whatever the three decisions were."""
    app, _ = gate()
    v = through_steps(app)
    for doc, action in zip(RR.DOCS, actions):
        edit = {"text": v["units"][doc]["text"].replace("1 week", "7 days")} if action == "edit" else None
        status, v = post(app, v, doc, action, edit)
        assert status == 201, v
    stored = _review(fake_ddb)["finalised_at"]
    assert v["finalised"] is True and stored == v["finalised_at"] == F.gen_row(fake_ddb)["reviewed_at"]["S"]
    assert app._is_flip_time(stored) is True
    again = _same_on_the_next_read(app, v)
    assert [again["units"][d]["can_release"] for d in RR.DOCS] == [a != "reject" for a in actions]
    assert post(app, again, "part_a", "accept") == (409, {"ok": False, "error": "finalised"})


@pytest.mark.parametrize("stamp,ok", [
    ("2026-12-12T15:00:00+00:00", True),             # the clock on a whole second: isoformat prints no fraction
    ("2026-12-12T15:00:00.000001+00:00", True),
    ("2026-12-12T15:00:00.123456+00:00", True),
    ("2026-12-12T15:00:00.123+00:00", False),        # isoformat prints six decimals or none
    ("2026-12-12T15:00:00.000000+00:00", False),
    ("2026-12-12T15:00:00Z", False), ("2026-12-12T15:00:00", False), ("2026-12-12T16:00:00+01:00", False),
    ("2026-12-12T15:00:00-00:00", False), ("20261212T150000+00:00", False), ("x", False), ("", False),
    (None, False), (True, False), (5, False), (1765551600.0, False), ([], False), ({}, False),
])
def test_a_flip_time_is_a_string_that_is_a_utc_times_own_isoformat(gate, fake_ddb, stamp, ok):
    app, _ = gate()
    assert app._is_flip_time(stamp) is ok
    assert app._is_flip_time(app._now_iso()) is True


def test_a_review_finalised_and_then_overtaken_by_a_changed_render_still_reopens(gate, fake_ddb):
    """The flip's conditions are judged on what is STORED, before anything is dropped. A decision
    that a later deploy puts out of date is dropped as before, and the finalised review still opens."""
    app, v = _finalised_review(gate, fake_ddb)
    review = _review(fake_ddb)
    review["units"]["part_b"]["bound"] = "0" * 64
    _store_review(fake_ddb, review)
    now = view(app)
    assert now["finalised"] is True and now["finalised_at"] == v["finalised_at"]
    assert now["units"]["part_b"]["state"] is None and now["units"]["part_b"]["can_release"] is False
    assert now["units"]["part_a"]["can_release"] is True and now["units"]["part_c"]["can_release"] is True


STATE_KEYS = ("v", "recon", "advice", "seqs", "units", "finals", "finalised_at")
STATE_KEYS_REFUSED = {
    "one_key_more": lambda r, v: r.update(note="anything at all"),
    "one_key_more_that_is_null": lambda r, v: r.update(note=None),
    "an_empty_key_more": lambda r, v: r.update({"": 1}),
    "a_key_in_capitals_beside_its_own": lambda r, v: r.update(Units={}),
    **{f"without_{key}": (lambda r, v, key=key: r.pop(key)) for key in STATE_KEYS},
}


@pytest.mark.parametrize("name", sorted(STATE_KEYS_REFUSED))
def test_a_stored_state_that_has_not_exactly_its_seven_keys_closes_the_review(gate, fake_ddb, name):
    app, v = _one_of_each(gate, fake_ddb)
    review = _review(fake_ddb)
    assert sorted(review) == sorted(STATE_KEYS) == sorted(app._empty_review())
    STATE_KEYS_REFUSED[name](review, v)
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_a_stored_5a_edit_that_is_the_draft_closes_the_review_and_the_writer_stores_null_for_one(gate, fake_ddb):
    """The writer does not store an edit that changes nothing: it stores null and records the unit
    as accepted unchanged. So a stored 5a edit equal to the draft is a state it cannot store."""
    app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")))          # no mark: the draft can be sent back as it is
    v = view(app)
    status, v = post(app, v, U5A, "edit", {"discharge_status": v["units"][U5A]["discharge_status"], "entries": [
        dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"]) for e in v["units"][U5A]["entries"]]})
    assert status == 201 and v["units"][U5A]["state"]["action"] == "accepted_unchanged" and v["units"][U5A]["edited"] is False
    review = _review(fake_ddb)
    assert review["recon"] is None                                                 # the writer: null
    draft = app._load(F.USER, F.JOB, {}).gen_5a
    review["recon"] = copy.deepcopy(draft)                                         # the same content, stored as an edit
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    review["recon"] = dict(copy.deepcopy(draft), entries=[dict(draft["entries"][0], dose="750mg", clinician="edited")])
    _store_review(fake_ddb, review)
    assert call(app, "GET")[0] == 200                                              # a real edit, hand-stored: read


@pytest.mark.parametrize("documented", [True, False], ids=["a_draft_with_advice", "a_draft_with_none"])
def test_stored_advice_that_is_the_draft_closes_the_review_and_the_writer_stores_null_for_it(gate, fake_ddb, documented):
    app, _ = gate(advice=documented)
    v = through_steps(app)
    draft = v["units"][U5B]["advice_text"]
    assert bool(draft) is documented
    status, v = post(app, v, U5B, "edit", {"advice": draft})
    assert status == 201 and v["units"][U5B]["state"]["action"] == "accepted_unchanged" and v["units"][U5B]["edited"] is False
    review = _review(fake_ddb)
    assert review["advice"] is None                                                # the writer: null
    review["advice"] = draft                                                       # the same advice, stored as an edit
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    review["advice"] = "Rest at home for two days."
    _store_review(fake_ddb, review)
    assert call(app, "GET")[0] == 200                                              # a real edit, hand-stored: read


# =====================================================================================================
# Codex re-check 4 on PR #24 (at c9aeb03), 12 Dec 2026. The author's ruling of the same day, about 17:15.
# =====================================================================================================
# No finding blocked the merge; each needs stored state that no request can produce. But together they
# showed that "what the reader accepts is exactly what the writer can store" was too strong: the reader
# checked fields and some pairs, not every relation the writer keeps.
# THE CLASS: the stored state AS A WHOLE must be one the writer's history can produce.
# THE INVARIANTS, from the write paths (`_post`, `_decide_step`, `_decide_document`, a reset in
# `drop_stale`, the flip). `_the_invariants_written_out` below says each again, without the code under test:
#   version     v is the whole number 1 (not true, not 1.0)
#   keys        the state has exactly its seven keys
#   counters    each counter is under a unit's key and is a whole number from 1 to 99
#   revision    the counters add up to the row's revision: every write raises one counter and the revision
#   order       a counter for a document means a counter for both step units (a document is decided only
#               when both are decided, and a counter is never removed)
#   edit        a stored 5a edit means a 5a counter; stored advice means a 5b counter
#   edit_then_rejection       a stored edit, and the unit's stored decision is a rejection: the edit was a
#               decision of its own, so the unit's counter is at least 2 (PR #24 re-check 5; W10 PR B2)
#   document_then_rejection   a document's counter, and a step unit's stored decision is a rejection: the
#               document was decided while that unit was not rejected, so its counter is at least 2 (the same)
#   decision    every decision is under a unit's key, has exactly its unit's fields, and is numbered by
#               its unit's counter
#   final_text  a final text stands under a document's decision that is not a rejection, and every such
#               decision has one, whether or not its hashes have gone stale (the second half for a stale
#               decision: PR #24 re-check 5; the author's ruling 4 of 14 Dec 2026)
#   finalised   finalised_at is not null exactly when all five units hold a decision and the flip's
#               conditions hold of them

INVARIANTS = ("version", "keys", "counters", "revision", "order", "edit", "edit_then_rejection",
              "document_then_rejection", "decision", "final_text", "finalised")


def _stored(fake_ddb):
    row = F.res_row(fake_ddb)
    return json.loads(row["review_json"]["S"]), (int(row["review_rev"]["N"]) if "review_rev" in row else 0)


def _the_invariants_written_out(review, rev):
    """The names of the invariants a stored state breaks, in the order above. Written out here on the
    stored JSON itself; it calls nothing of the review function."""
    broken = set()
    if not (type(review.get("v")) is int and review["v"] == 1):
        broken.add("version")
    if sorted(review) != sorted(STATE_KEYS):
        broken.add("keys")
        return [name for name in INVARIANTS if name in broken]
    seqs, units, finals = review["seqs"], review["units"], review["finals"]
    whole = all(type(n) is int for n in seqs.values())
    if not all(u in RR.UNITS and type(n) is int and 1 <= n <= 99 for u, n in seqs.items()):
        broken.add("counters")
    if not whole or sum(seqs.values()) != rev:
        broken.add("revision")
    if any(d in seqs for d in RR.DOCS) and not (U5A in seqs and U5B in seqs):
        broken.add("order")
    if (review["recon"] is not None and U5A not in seqs) or (review["advice"] is not None and U5B not in seqs):
        broken.add("edit")
    rejected = [u for u in (U5A, U5B) if isinstance(units.get(u), dict) and units[u].get("action") == "rejected"]
    if any(u in rejected and seqs.get(u, 0) < 2 for u, edit in ((U5A, review["recon"]), (U5B, review["advice"])) if edit is not None):
        broken.add("edit_then_rejection")
    if any(d in seqs for d in RR.DOCS) and any(seqs.get(u, 0) < 2 for u in rejected):
        broken.add("document_then_rejection")

    def decision(u):
        d = units.get(u)
        fields = {"seq", "action", "bound"} | ({"steps"} if u in RR.DOCS else set())
        return (isinstance(d, dict) and set(d) == fields and type(d["seq"]) is int and d["seq"] == seqs.get(u)
                and d["action"] in ("accepted_unchanged", "edited", "rejected"))
    if any(u not in RR.UNITS or not decision(u) for u in units):
        broken.add("decision")
    for key in set(finals) | set(RR.DOCS):
        d = units.get(key) if key in RR.DOCS else None
        deserves = isinstance(d, dict) and d.get("action") in ("accepted_unchanged", "edited")
        if isinstance(finals.get(key), str) != deserves:
            broken.add("final_text")
    flipped = (all(decision(u) for u in RR.UNITS)
               and all(units[u]["action"] != "rejected" for u in (U5A, U5B))
               and any(units[d]["action"] != "rejected" for d in RR.DOCS))
    if (review["finalised_at"] is not None) != flipped:
        broken.add("finalised")
    return [name for name in INVARIANTS if name in broken]


def _a_and_b_accepted(gate, fake_ddb):
    """Both steps decided, PART A and PART B accepted, PART C undecided: Codex's starting point."""
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
    return app, v


def _part_a_reset_by_a_5b_edit(gate, fake_ddb):
    """Both steps decided, PART A accepted, then 5b edited so that PART A resets: its counter stays."""
    app, _ = gate()
    v = through_steps(app)
    status, v = post(app, v, "part_a", "accept")
    assert status == 201, v
    status, v = post(app, v, U5B, "edit", {"advice": "Rest at home."})
    assert status == 201 and v["units"]["part_a"]["state"] is None and v["review_rev"] == 4
    assert _review(fake_ddb)["seqs"] == {U5A: 1, U5B: 2, "part_a": 1}
    return app, v


def _only_5a_decided(gate, fake_ddb):
    app, _ = gate()
    v = view(app)
    status, v = post(app, v, U5A, "edit", confirm_all(v))
    assert status == 201 and _review(fake_ddb)["seqs"] == {U5A: 1}
    return app, v


def _a_5a_edit_and_then_5b(gate, fake_ddb):
    """5a edited (a stored edit) and 5b accepted."""
    app, _ = gate()
    v = through_steps(app)
    assert _review(fake_ddb)["recon"] is not None and _review(fake_ddb)["seqs"] == {U5A: 1, U5B: 1}
    return app, v


def _finalised_two_rejected(gate, fake_ddb):
    return _finalised_review(gate, fake_ddb, ("reject", "reject", "accept"))


def _edited_then_rejected(unit):
    """A step unit edited (its first decision) and then rejected (its second): the edit stays stored."""
    def start(gate, fake_ddb):
        app, _ = gate()
        v = view(app)
        status, v = post(app, v, unit, "edit", confirm_all(v) if unit == U5A else {"advice": "Rest at home."})
        assert status == 201, v
        status, v = post(app, v, unit, "reject")
        stored = _review(fake_ddb)
        assert status == 201 and stored["seqs"] == {unit: 2} and stored["recon" if unit == U5A else "advice"] is not None
        return app, v
    return start


def _a_document_then_a_rejection(unit):
    """Both step units accepted as drafted (no edit is stored), PART A accepted, then one of them rejected."""
    def start(gate, fake_ddb):
        app, _ = gate(recon=_recon("listed", _clean_entries("amoxicillin")))
        v = _steps_accepted(app)
        for u, action in (("part_a", "accept"), (unit, "reject")):
            status, v = post(app, v, u, action)
            assert status == 201, v
        stored = _review(fake_ddb)
        assert stored["seqs"] == {U5A: 1, U5B: 1, "part_a": 1, unit: 2} and stored["recon"] is stored["advice"] is None
        assert v["units"]["part_a"]["state"]["action"] == "accepted_unchanged"      # the document's decision stands
        return app, v
    return start


def _once(unit, *, stale=False):
    """The unit's rejection stored as its first decision."""
    def apply(r, v):
        r["seqs"][unit] = r["units"][unit]["seq"] = 1
        if stale:
            r["units"][unit]["bound"] = "0" * 64
    return apply


def _text_gone(doc, text=None, *, stale=True):
    def apply(r, v):
        if stale:
            r["units"][doc]["bound"] = "0" * 64
        r["finals"].pop(doc)
        if text is not None:
            r["finals"].update({doc: None if text == "null" else text})
    return apply


KEEP = None      # leave the row's revision as it is
STATE_NO_HISTORY_PRODUCES = {     # name: (the review it starts from, the change, the revision stored, the invariants it breaks)
    # Codex's five triggers.
    # 1. A placeholder satisfies the finalisation check.
    "codex_1_finalised_at_and_part_c_is_true": (
        _a_and_b_accepted, lambda r, v: (r.update(finalised_at=FLIP_TIME), r["units"].update(part_c=True)), "moves", ["decision", "finalised"]),
    "codex_1_finalised_at_and_part_c_is_an_object_with_an_invented_action": (
        _a_and_b_accepted, lambda r, v: (r.update(finalised_at=FLIP_TIME), r["units"].update(part_c={"action": "approved"})), "moves", ["decision", "finalised"]),
    "codex_1_finalised_at_and_part_c_has_an_action_and_nothing_else": (
        _a_and_b_accepted, lambda r, v: (r.update(finalised_at=FLIP_TIME), r["units"].update(part_c={"action": "rejected"})), "moves", ["decision", "finalised"]),
    "codex_1_finalised_at_and_a_step_unit_is_true": (
        _finalised_review, lambda r, v: r["units"].update({U5A: True}), "moves", ["decision", "finalised"]),
    # Each of the five is held before anything is dropped: a decision that is out of date AND not as stored
    # would otherwise be dropped unseen, and the review read as finalised.
    "a_finalised_review_whose_step_decision_is_out_of_date_and_has_a_field_more": (
        _finalised_review, lambda r, v: r["units"][U5B].update(bound="1" * 64, note="x"), "moves", ["decision", "finalised"]),
    "a_finalised_review_whose_rejected_document_is_out_of_date_and_not_numbered_by_its_counter": (
        _finalised_two_rejected, lambda r, v: (r["units"]["part_a"].update(bound="0" * 64), r["seqs"].update(part_a=2)), "moves", ["decision", "finalised"]),
    "finalised_at_and_a_rejection_of_part_c_that_is_not_numbered_by_its_counter": (
        _a_and_b_accepted, lambda r, v: (r.update(finalised_at=FLIP_TIME), r["seqs"].update(part_c=2), r["units"].update(part_c={
            "seq": 1, "action": "rejected", "bound": v["units"]["part_c"]["sha256"], "steps": [v["units"][U5A]["sha256"], v["units"][U5B]["sha256"]]})),
        "moves", ["decision", "finalised"]),
    # 2. The converse: all five decided, the flip's conditions met, and no finalised_at.
    "codex_2_a_finalised_review_with_finalised_at_null": (_finalised_review, lambda r, v: r.update(finalised_at=None), "moves", ["finalised"]),
    "codex_2_the_same_with_two_documents_rejected": (_finalised_two_rejected, lambda r, v: r.update(finalised_at=None), "moves", ["finalised"]),
    # 3. Counters that contradict the revision.
    "codex_3_a_reset_documents_counter_removed": (_part_a_reset_by_a_5b_edit, lambda r, v: r["seqs"].pop("part_a"), KEEP, ["revision"]),
    "codex_3_a_counter_of_99_added_after_two_decisions": (_a_5a_edit_and_then_5b, lambda r, v: r["seqs"].update({U5B: 99}) or r["units"][U5B].update(seq=99), KEEP, ["revision"]),
    "the_revision_one_ahead_of_the_counters": (_one_of_each, lambda r, v: None, 6, ["revision"]),
    "the_revision_one_behind_the_counters": (_one_of_each, lambda r, v: None, 4, ["revision"]),
    "the_revision_0_with_decisions_stored": (_one_of_each, lambda r, v: None, 0, ["revision"]),
    # 4. A stored edit with no decision history for its unit.
    "codex_4_stored_advice_and_no_5b_counter": (_only_5a_decided, lambda r, v: r.update(advice="Rest at home for two days."), "moves", ["edit"]),
    "codex_4_a_stored_5a_edit_and_no_5a_counter": (
        _a_5a_edit_and_then_5b, lambda r, v: (r["units"].pop(U5A), r["seqs"].pop(U5A)), "moves", ["edit"]),
    # 5. The state version.
    "codex_5_the_version_is_true": (_one_of_each, lambda r, v: r.update(v=True), "moves", ["version"]),
    "codex_5_the_version_is_1_point_0": (_one_of_each, lambda r, v: r.update(v=1.0), "moves", ["version"]),
    # The other invariants the write paths keep: one state for each, breaking it and nothing else.
    "a_documents_counter_and_no_counter_for_a_step_unit": (
        _with_a_rejection, lambda r, v: (r["units"].pop(U5B), r["seqs"].pop(U5B)), "moves", ["order"]),
    "a_rejection_out_of_date_with_a_final_text_under_it": (
        _with_a_rejection, lambda r, v: (r["units"]["part_b"].update(bound="0" * 64), r["finals"].update(part_b="A text.\n")), "moves", ["final_text"]),
    # PR #24, Codex re-check 5 (recorded by the closing rule of 12 Dec 2026; put in W10 PR B2 by the author).
    # 1. A first decision that is a rejection, beside a stored edit.
    **{f"recheck5_1_a_first_rejection_beside_a_stored_edit_{name}{how}": (_edited_then_rejected(unit), _once(unit, stale=bool(how)), "moves",
                                                                          ["edit_then_rejection"])
       for name, unit in (("5a", U5A), ("5b", U5B)) for how in ("", "_out_of_date")},
    # 2. A document decided, and a step unit whose only decision is a rejection.
    **{f"recheck5_2_a_document_decided_and_{name}_only_ever_rejected{how}": (_a_document_then_a_rejection(unit), _once(unit, stale=bool(how)), "moves",
                                                                            ["document_then_rejection"])
       for name, unit in (("5a", U5A), ("5b", U5B)) for how in ("", "_out_of_date")},
    # 3. A decision that is not a rejection, out of date, with no final text (ruling 4 of 14 Dec 2026: in a
    #    review still in progress too, not only a finalised one).
    "recheck5_3_a_finalised_review_an_accepted_document_out_of_date_and_its_text_gone": (_finalised_review, _text_gone("part_b"), "moves", ["final_text"]),
    "recheck5_3_the_same_in_a_review_in_progress": (_one_of_each, _text_gone("part_b"), "moves", ["final_text"]),
    "recheck5_3_an_edited_document_out_of_date_and_its_text_gone": (_one_of_each, _text_gone("part_a"), "moves", ["final_text"]),
    "recheck5_3_an_accepted_document_out_of_date_and_its_text_null": (_one_of_each, _text_gone("part_b", "null"), "moves", ["final_text"]),
    "an_accepted_document_that_is_current_and_its_text_gone": (_one_of_each, _text_gone("part_b", stale=False), "moves", ["final_text"]),
    "a_counter_of_100_and_the_revision_with_it": (_one_of_each, lambda r, v: r["seqs"].update(part_c=100), "moves", ["counters"]),
    "a_step_units_decision_with_one_field_more": (_one_of_each, lambda r, v: r["units"][U5A].update(note="x"), "moves", ["decision"]),
    "one_key_more_in_the_state": (_one_of_each, lambda r, v: r.update(note=1), "moves", ["keys"]),
    "finalised_at_with_a_document_undecided": (_a_and_b_accepted, lambda r, v: r.update(finalised_at=FLIP_TIME), "moves", ["finalised"]),
}


@pytest.mark.parametrize("marked_reviewed", [False, True], ids=["the_row_a_draft", "the_row_marked_reviewed"])
@pytest.mark.parametrize("name", sorted(STATE_NO_HISTORY_PRODUCES))
def test_codex_a_stored_state_no_history_of_writes_can_produce_closes_the_review(gate, fake_ddb, name, marked_reviewed):
    start, change, rev, breaks = STATE_NO_HISTORY_PRODUCES[name]
    app, v = start(gate, fake_ddb)
    review, rev_before = _stored(fake_ddb)
    assert _the_invariants_written_out(review, rev_before) == []             # as the function stored it: every invariant holds
    change(review, v)
    _store_review(fake_ddb, review, rev=rev)
    assert _the_invariants_written_out(*_stored(fake_ddb)) == breaks        # it breaks what the row says, and nothing else
    F.gen_row(fake_ddb)["draft"] = {"BOOL": not marked_reviewed}
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")


def test_codex_a_review_state_with_no_revision_and_a_revision_with_no_review_state(gate, fake_ddb):
    """The writer sets the two attributes in one update. One without the other: closed."""
    app, v = _one_of_each(gate, fake_ddb)
    row = F.res_row(fake_ddb)
    kept = dict(row)
    del row["review_rev"]
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    row.update(kept)
    del row["review_json"]
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    # An empty state, as a review that was never written, stored with no revision or with revision 0: the
    # first write stores revision 1. (With a revision of 0 on the row, every later write would be refused.)
    row["review_json"] = {"S": json.dumps(app._empty_review())}
    del row["review_rev"]
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    row["review_rev"] = {"N": "0"}
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    del row["review_json"]                                       # a revision of 0 and no state: the same
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    row.update(kept)
    assert view(app) == v


@pytest.mark.parametrize("value", [True, 1.0, "1", [1], None, 2, 0])
def test_the_state_version_is_the_whole_number_1(gate, fake_ddb, value):
    app, v = _one_of_each(gate, fake_ddb)
    review = _review(fake_ddb)
    review["v"] = value
    _store_review(fake_ddb, review)
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
    review["v"] = 1
    _store_review(fake_ddb, review)
    assert view(app) == v


def test_codex_2_before_the_check_a_finalised_review_with_no_time_could_be_finalised_again(gate, fake_ddb):
    """Codex's consequence, held closed: with finalised_at taken out and the audit row a draft, another
    decision used to be recorded (201) and the review finalised a second time."""
    app, v = _finalised_review(gate, fake_ddb)
    review = _review(fake_ddb)
    review["finalised_at"] = None
    _store_review(fake_ddb, review)
    F.gen_row(fake_ddb)["draft"] = {"BOOL": True}
    before = snapshot(fake_ddb)
    assert call(app, "POST", {"unit": "part_c", "action": "accept", "review_rev": v["review_rev"],
                              "base_sha256": v["units"]["part_c"]["sha256"]})[:2] == (409, {"ok": False, "error": "not_reviewable"})
    assert fake_ddb.items == before


def test_a_properly_finalised_review_whose_decisions_went_out_of_date_still_reopens(gate, fake_ddb):
    """Kept (the ruling): the five decisions are held AS STORED — each its unit's shape, numbered by its
    counter — and their hashes may have gone stale since. Here a later render has put two of them out of
    date, a step unit's and a document's; they are dropped as before and the review still opens."""
    app, v = _finalised_review(gate, fake_ddb)
    review = _review(fake_ddb)
    review["units"]["part_b"]["bound"] = "0" * 64
    review["units"][U5B]["bound"] = "1" * 64
    _store_review(fake_ddb, review)
    assert _the_invariants_written_out(*_stored(fake_ddb)) == []
    now = view(app)
    assert now["finalised"] is True and now["finalised_at"] == v["finalised_at"]
    assert now["units"]["part_b"]["state"] is None and now["units"][U5B]["state"] is None
    assert now["units"]["part_a"]["can_release"] is True and now["units"]["part_b"]["can_release"] is False


def _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, v):
    assert _the_invariants_written_out(*_stored(fake_ddb)) == [], _stored(fake_ddb)
    assert _stored(fake_ddb)[1] == v["review_rev"]
    return _same_on_the_next_read(app, v)


@pytest.mark.parametrize("script", [
    ((U5A, "edit"), (U5A, "reject")),                                                  # row 1: two decisions, and it opens
    ((U5B, "edit"), (U5B, "reject")),
    ((U5B, "reject"), (U5B, "edit"), (U5B, "reject")),
    ((U5B, "reject"),),                                                                # a first rejection, and no edit stored
    ((U5A, "edit"), (U5B, "accept"), ("part_a", "accept"), (U5B, "reject")),           # row 2: rejected AFTER the document
    ((U5A, "edit"), (U5B, "accept"), ("part_a", "accept"), (U5A, "reject")),
    ((U5B, "reject"), (U5B, "accept"), (U5A, "edit"), ("part_b", "reject"), (U5B, "reject")),
    ((U5A, "edit"), (U5B, "accept"), ("part_a", "accept"), ("part_b", "reject"), ("part_c", "reject")),     # finalised
], ids=lambda script: "-".join(f"{action}_{unit}" for unit, action in script))
def test_the_neighbours_of_the_three_rows_that_the_writer_does_produce_still_open(gate, fake_ddb, script):
    """No false 409 (PR #24, re-check 5; W10 PR B2): each is one decision away from a state a row refuses."""
    app, _ = gate()
    v = view(app)
    for unit, action in script:
        edit = None if action != "edit" else confirm_all(v) if unit == U5A else {"advice": "Rest at home."}
        status, v = post(app, v, unit, action, edit)
        assert status == 201, (unit, action, v)
        v = _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, v)


@pytest.mark.parametrize("start", [_one_of_each, _finalised_review], ids=["in_progress", "finalised"])
@pytest.mark.parametrize("doc", ["part_a", "part_b"])
def test_a_document_out_of_date_WITH_its_text_opens_and_is_dropped_as_before(gate, fake_ddb, doc, start):
    """The neighbour of row 3 (ruling 4 of 14 Dec 2026). The row narrows the rule that a decision out of date
    is dropped without being judged: one that is not a rejection must have its text. The writer stores the two
    in one write and the reader drops the two together, so a real one always does."""
    app, _before = start(gate, fake_ddb)
    review = _review(fake_ddb)
    review["units"][doc]["bound"] = "0" * 64
    _store_review(fake_ddb, review)
    assert _the_invariants_written_out(*_stored(fake_ddb)) == []
    now = view(app)
    assert now["units"][doc]["state"] is None and now["units"][doc]["final_text"] is None and now["units"][doc]["can_release"] is False


def test_every_state_that_thirty_random_reviews_go_through_is_read_back(gate, fake_ddb):
    """Real writes only: thirty reviews, most of them from where both step units are decided, of twelve
    random decisions each. Whatever the writer stores, every invariant holds of it and the reader opens it."""
    import random
    rng, kinds = random.Random(1412), {"rejected with an edit stored": 0, "a step rejected after a document": 0, "refused": 0}
    for n in range(30):
        fake_ddb.items.clear()
        app, _ = gate()
        v = through_steps(app) if n % 3 else view(app)
        for _step in range(12):
            unit = rng.choice((U5A, U5A, U5B, U5B, *RR.DOCS))
            action = rng.choice(("accept", "accept", "edit", "reject"))
            edit = None
            if action == "edit":
                edit = confirm_all(v) if unit == U5A else {"advice": rng.choice(("Rest at home.", "Drink water.", ""))} if unit == U5B \
                    else {"text": v["units"][unit]["text"].replace("1 week", "7 days")}
            status, out = post(app, v, unit, action, edit)
            if status != 201:                                    # (a mark unresolved, the order, the review complete)
                assert out["error"] in ("marks_unresolved", "unit_order", "finalised", "clinician_note_in_part_c"), out
                kinds["refused"] += 1
                continue
            v = _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, out)
            stored = _review(fake_ddb)
            rejected = [u for u in (U5A, U5B) if stored["units"].get(u, {}).get("action") == "rejected"]
            kinds["rejected with an edit stored"] += any(stored["recon" if u == U5A else "advice"] is not None for u in rejected)
            kinds["a step rejected after a document"] += bool(rejected) and any(d in stored["seqs"] for d in RR.DOCS)
    assert min(kinds.values()) >= 10, kinds


def test_every_invariant_holds_after_every_write_of_a_real_review_and_each_state_is_read_back(gate, fake_ddb):
    """The other direction of the class, for the whole state: no check refuses a state the writer
    produces. Every unit decided, edited, rejected and reset; a document dropped by a step edit and
    decided again; then finalised and reopened."""
    app, _ = gate()
    v = view(app)
    script = [(U5A, "edit", "confirm"), (U5B, "accept", None), ("part_a", "accept", None), ("part_b", "reject", None),
              (U5B, "edit", {"advice": "Rest at home."}), ("part_a", "edit", "prose"), ("part_b", "accept", None),
              (U5B, "reject", None), (U5B, "edit", {"advice": "Rest."}), (U5A, "edit", "confirm"),
              (U5A, "reject", None), (U5A, "edit", "confirm"), ("part_c", "reject", None),
              ("part_a", "reject", None), ("part_b", "reject", None),                      # all three rejected: no flip
              (U5B, "edit", {"advice": ""}), ("part_b", "edit", "prose"), ("part_a", "reject", None),
              (U5B, "reject", None), (U5B, "accept", None), ("part_c", "accept", None)]
    for n, (unit, action, edit) in enumerate(script, 1):
        if edit == "confirm":
            edit = confirm_all(v)
        elif edit == "prose":
            edit = {"text": v["units"][unit]["text"].replace("1 week", "7 days")}
        status, v = post(app, v, unit, action, edit)
        assert status == 201 and v["review_rev"] == n, (n, unit, action, v)
        assert v["finalised"] is (n == len(script)), n
        v = _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, v)
    assert len(script) == 21 and v["finalised"] is True and [v["units"][d]["can_release"] for d in RR.DOCS] == [False, True, True]
    assert post(app, v, "part_a", "accept") == (409, {"ok": False, "error": "finalised"})
    _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, v)          # reopened, and nothing moved


def test_every_invariant_holds_on_the_way_to_the_99th_decision_and_past_it(gate, fake_ddb):
    """Real writes only: 5b decided 99 times, the 100th refused, and the review then finalised and
    reopened. The revision is the sum of the counters at every step."""
    app, _ = gate()
    v = view(app)
    status, v = post(app, v, U5A, "edit", confirm_all(v))
    assert status == 201, v
    for n in range(1, 100):
        action, edit = (("accept", None), ("reject", None), ("edit", {"advice": f"Rest for {n} days."}))[n % 3]
        if n == 99:
            action, edit = "accept", None
        status, v = post(app, v, U5B, action, edit)
        assert status == 201 and v["units"][U5B]["state"]["seq"] == n and v["review_rev"] == n + 1, (n, v)
        v = _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, v)
    before = snapshot(fake_ddb)
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "review_limit"})
    assert fake_ddb.items == before
    for doc in RR.DOCS:
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
        v = _every_invariant_holds_and_the_state_is_read_back(app, fake_ddb, v)
    assert v["finalised"] is True and v["review_rev"] == 103 and _review(fake_ddb)["seqs"][U5B] == 99


# Codex round 1 on PR #34, finding 10. CLASS: the duplicate-medicine check describes the list as the
# draft wrote it, not as it now stands. "This medicine is in the list more than once." must be true of
# the list on the screen: after a removal, after an entry added or renamed by hand (those count, as
# ruled in decision 44), and as generated. It is shown on every entry whose name another entry in the
# list shares (stripped and lower-cased, as 5a compares names). No other check changes.
def _dupes(v):
    return [("duplicate_drug" in e["checks"]) for e in v["units"][U5A]["entries"]]


def test_the_duplicate_check_describes_the_list_as_it_now_stands(gate):
    entries = _clean_entries("ramipril", "Ramipril ", "amoxicillin")
    entries[1]["checks"] = ["duplicate_drug"]                   # as 5a writes it: on the later of the two
    app, _ = gate(recon=_recon("listed", entries))
    v = view(app)
    assert _dupes(v) == [True, True, False]
    rows = rows_of(v)
    del rows[0]                                                 # remove the first of the two
    status, after = post(app, v, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    assert status == 201 and _dupes(after) == [False, False]
    rows = rows_of(after)
    rows.append({"entry_id": None, "drug": "AMOXICILLIN", "tag": "new", "dose": "250mg", "frequency": "TDS"})
    status, again = post(app, after, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    assert status == 201 and _dupes(again) == [False, True, True]
    rows = rows_of(again)
    rows[2]["drug"] = "clarithromycin"                          # renamed by hand: nothing is there twice
    status, last = post(app, again, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    assert status == 201 and _dupes(last) == [False, False, False]


# Codex re-check 4 on PR #34, finding 1. CLASS: the draft's evidence for one medicine shown under another's name.
# The view gives an entry the draft's citations and reasons by its id, whatever name the clinician saved for it,
# and did not say what the draft had named. `draft_drug` is that name, as an untouched entry shows it; None for an
# entry the clinician added.
def _drafted(v):
    return [e["draft_drug"] for e in v["units"][U5A]["entries"]]


def test_the_view_says_what_the_draft_named_each_entry_whatever_it_is_called_now(gate):
    entries = _clean_entries("ramipril", " Zyxoprine ", "Example\tSR ")
    app, _ = gate(recon=_recon("listed", entries))
    v = view(app)
    drafted = ["ramipril", "Zyxoprine", "Example\tSR "]           # the third could not have been typed: as the draft wrote it
    assert _drafted(v) == drafted == [e["drug"] for e in v["units"][U5A]["entries"]]
    rows = rows_of(v)
    rows[0]["drug"], rows[2]["drug"] = "amoxicillin", "example"
    rows.append({"entry_id": None, "drug": "ramipril", "tag": "new"})
    status, after = post(app, v, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    assert status == 201, after
    assert [e["drug"] for e in after["units"][U5A]["entries"]] == ["amoxicillin", "Zyxoprine", "example", "ramipril"]
    assert _drafted(after) == drafted + [None]
    # Saved again under a third name, with the first entry gone: by the entry's id, not by its place.
    rows = rows_of(after)[1:]
    rows[0]["drug"] = "invented-third"
    status, again = post(app, after, U5A, "edit", {"discharge_status": "listed", "entries": rows})
    assert status == 201 and _drafted(again) == drafted[1:] + [None]
    assert _drafted(view(app)) == drafted[1:] + [None]              # and as read back


# Codex round 1 on PR #34, finding 5. CLASS: a warning about prose that comes from the original
# templates but is worked out from the CURRENT 5a list, so a change to the list drops it. Members: the
# medication warnings (dose_outside_box, drug_not_in_cited_facts) of A, B and C. A and B kept theirs
# (6aa1eea); C's went, and with it its count in C's banner and C's hash, so a fresh approval of C could
# release the dosing sentence under a banner that no longer counts it.
_MED_KINDS = ("dose_outside_box", "drug_not_in_cited_facts")


def _med_warnings(v, part):
    return {(w["heading"], w["kind"]) for w in v["warnings"] if w["part"] == part and w["kind"] in _MED_KINDS}


def test_removing_a_medicine_keeps_the_medication_warnings_of_every_part(gate):
    patient = F.patient_version()
    nxt = next(s for s in patient["sections"] if s["heading"] == "next_steps")
    nxt["text"] = "Keep taking zyxoprine 10mg at night. Your GP will check your blood test in 1 week."
    comp = F.composition()
    gp = next(s for s in comp["sections"] if s["part"] == "part_b" and s["heading"] == "gp_actions")
    gp["text"] = "- Continue zyxoprine 10mg ON."
    app, _ = gate(composition_=comp, patient=patient)
    v0 = view(app)
    before = {p: _med_warnings(v0, p) for p in "ABC"}
    assert ("next_steps", "dose_outside_box") in before["C"] and before["B"]
    change = confirm_all(v0)
    assert change["entries"].pop(2)["drug"] == F.SENTINEL_DRUG            # remove zyxoprine
    status, v = post(app, v0, U5A, "edit", change)
    assert status == 201
    for p in "ABC":
        assert before[p] <= _med_warnings(v, p), p
    n_c = sum(1 for w in v["warnings"] if w["part"] == "C")
    assert n_c >= sum(1 for w in v0["warnings"] if w["part"] == "C")
    c = v["units"]["part_c"]
    assert c["text"].startswith(c["banner"]) and f" {n_c} review warning" in c["banner"]
    assert "zyxoprine 10mg at night" in c["text"]
    assert c["sha256"] == RR.sha256_text(c["text"])
