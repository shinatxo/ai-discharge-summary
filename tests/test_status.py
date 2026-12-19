"""Unit tests for the slice-4b status Lambda (src/status/app.py)."""

from __future__ import annotations

import json
import time

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from conftest import http_api_event


JWT_SUB = "1682f284-bf41-7032-aa6b-cognito00sub"
OTHER_SUB = "ffffffff-bbbb-cccc-dddd-someoneelse00"
JOB_ID = "01HZZZAAAAAAAAAAAAAAAAAAAA"   # 26 char Crockford-safe ULID


def _get(job_id=JOB_ID, headers=None, sub=JWT_SUB, *, include=False):
    evt = http_api_event(sub, headers=headers, path_params={"id": job_id},
                         method="GET", path=f"/generations/{job_id}")
    if include:
        evt.update(rawQueryString="include=unreviewed_generated_draft",
                   queryStringParameters={"include": "unreviewed_generated_draft"})
    return evt


def _seed_pending(fake_ddb, *, sub=JWT_SUB, job_id=JOB_ID):
    fake_ddb.items[("discharge-audit-audit", f"USER#{sub}", f"GEN#{job_id}")] = {
        "PK": {"S": f"USER#{sub}"}, "SK": {"S": f"GEN#{job_id}"},
        "status": {"S": "pending"},
        "started_at": {"S": "2026-05-26T10:00:00+00:00"},
        "draft": {"BOOL": True},
        "input_sha256": {"S": "abc"},
    }


def _seed_complete(fake_ddb, *, sub=JWT_SUB, job_id=JOB_ID, with_outputs=True):
    fake_ddb.items[("discharge-audit-audit", f"USER#{sub}", f"GEN#{job_id}")] = {
        "PK": {"S": f"USER#{sub}"}, "SK": {"S": f"GEN#{job_id}"},
        "status": {"S": "complete"},
        "started_at": {"S": "2026-05-26T10:00:00+00:00"},
        "completed_at": {"S": "2026-05-26T10:00:21+00:00"},
        "draft": {"BOOL": True},
        "input_sha256": {"S": "abc"},
        "output_sha256": {"M": {
            "summary":   {"S": "h1"},
            "gp_letter": {"S": "h2"},
            "patient":   {"S": "h3"},
        }},
        "parse_ok": {"BOOL": True},
        "model_version": {"S": "anthropic.claude-sonnet-4-6 (eu-west-2, on-demand)"},
    }
    if with_outputs:
        fake_ddb.items[("discharge-audit-results", f"USER#{sub}", f"RES#{job_id}")] = {
            "PK": {"S": f"USER#{sub}"}, "SK": {"S": f"RES#{job_id}"},
            "ttl": {"N": str(int(time.time()) + 3600)},
            "summary":   {"S": "DISCHARGE SUMMARY ..."},
            "gp_letter": {"S": "Dear GP, ..."},
            "patient":   {"S": "You came in with ..."},
        }


def _seed_failed(fake_ddb, *, sub=JWT_SUB, job_id=JOB_ID, code="bedrock_error",
                  msg="ResourceNotFoundException"):
    fake_ddb.items[("discharge-audit-audit", f"USER#{sub}", f"GEN#{job_id}")] = {
        "PK": {"S": f"USER#{sub}"}, "SK": {"S": f"GEN#{job_id}"},
        "status": {"S": "failed"},
        "error_code":    {"S": code},
        "error_message": {"S": msg},
        "failed_at":     {"S": "2026-05-26T10:00:05+00:00"},
        "started_at":    {"S": "2026-05-26T10:00:00+00:00"},
    }


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------
def test_pending_returns_200_with_status_pending_and_no_outputs(load_status, fake_ddb):
    _seed_pending(fake_ddb)
    app = load_status()
    resp = app.lambda_handler(_get(), None)
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])
    assert body["status"] == "pending"
    assert body["job_id"] == JOB_ID
    assert "outputs" not in body


@pytest.mark.parametrize("draft", [True, False])
def test_normal_poll_reads_ttl_only_and_cannot_return_text_to_old_tabs(load_status, fake_ddb, draft):
    _seed_complete(fake_ddb)
    fake_ddb.items[(AUDIT, f"USER#{JWT_SUB}", f"GEN#{JOB_ID}")]["draft"] = {"BOOL": draft}
    response = load_status().lambda_handler(_get(), None)
    body = json.loads(response["body"])
    assert response["headers"]["cache-control"] == "no-store"
    assert body["status"] == "complete" and body["draft"] is draft
    assert body["review_path"] == f"/generations/{JOB_ID}/review" and body["input_sha256"] == "abc"
    assert "outputs" not in body and "outputs_label" not in body
    assert fake_ddb.get_calls[-1]["fields"] == ["ttl"]
    assert all(read["ConsistentRead"] for read in fake_ddb.get_calls)


@pytest.mark.parametrize("raw, params", [
    ("include=true", {"include": "true"}),
    ("include=unreviewed_generated_draft&include=unreviewed_generated_draft",
     {"include": "unreviewed_generated_draft,unreviewed_generated_draft"}),
    ("include=unreviewed_generated_draft&extra=1", {"include": "unreviewed_generated_draft", "extra": "1"}),
    ("include=unreviewed_generated_draft", {"include": "reviewed"}),
    ("include=unreviewed_generated_draft%0A", {"include": "unreviewed_generated_draft\n"}),
    ("", {"include": "unreviewed_generated_draft"}),
])
def test_ambiguous_or_noncanonical_opt_in_remains_metadata_only(load_status, fake_ddb, raw, params):
    _seed_complete(fake_ddb)
    evt = _get(headers={"include": "unreviewed_generated_draft"})
    evt.update(rawQueryString=raw, queryStringParameters=params)
    body = json.loads(load_status().lambda_handler(evt, None)["body"])
    assert body["status"] == "complete" and "outputs" not in body and "outputs_label" not in body
    assert fake_ddb.get_calls[-1]["fields"] == ["ttl"]


def test_explicit_opt_in_returns_only_the_three_generated_outputs(load_status, fake_ddb):
    _seed_complete(fake_ddb, with_outputs=True)
    fake_ddb.items[(RESULTS, f"USER#{JWT_SUB}", f"RES#{JOB_ID}")]["review_json"] = {"S": "REVIEW-SENTINEL"}
    app = load_status()
    resp = app.lambda_handler(_get(include=True), None)
    assert resp["statusCode"] == 200
    assert fake_ddb.get_calls[-1]["fields"] == ["ttl", "summary", "gp_letter", "patient"]
    assert "REVIEW-SENTINEL" not in resp["body"]
    body = json.loads(resp["body"])
    assert body["status"] == "complete"
    assert body["outputs"]["summary"].startswith("DISCHARGE SUMMARY")
    assert body["outputs"]["gp_letter"].startswith("Dear GP")
    assert body["outputs"]["patient"].startswith("You came in")
    assert body["output_sha256"] == {"summary": "h1", "gp_letter": "h2", "patient": "h3"}


def test_complete_but_results_ttl_expired_returns_status_expired(load_status, fake_ddb):
    _seed_complete(fake_ddb, with_outputs=False)
    app = load_status()
    resp = app.lambda_handler(_get(), None)
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])
    # We surface a NEW state, not status=complete-without-outputs, so the UI
    # can render "this draft has expired" rather than show empty fields.
    assert body["status"] == "expired"
    assert body["error"] == "outputs_unavailable"


def test_results_row_past_its_ttl_is_treated_as_expired(load_status, fake_ddb):
    # DynamoDB deletes expired items only "within a few days", so the row can
    # still be there. The status endpoint must not serve it (HAZ-19).
    import time as _time
    _seed_complete(fake_ddb, with_outputs=True)
    key = ("discharge-audit-results", f"USER#{JWT_SUB}", f"RES#{JOB_ID}")
    fake_ddb.items[key]["ttl"] = {"N": str(int(_time.time()) - 60)}
    app = load_status()
    body = json.loads(app.lambda_handler(_get(), None)["body"])
    assert body["status"] == "expired"
    assert "outputs" not in body


def test_results_row_inside_its_ttl_is_served(load_status, fake_ddb):
    import time as _time
    _seed_complete(fake_ddb, with_outputs=True)
    key = ("discharge-audit-results", f"USER#{JWT_SUB}", f"RES#{JOB_ID}")
    fake_ddb.items[key]["ttl"] = {"N": str(int(_time.time()) + 3600)}
    app = load_status()
    body = json.loads(app.lambda_handler(_get(include=True), None)["body"])
    assert body["status"] == "complete"
    assert body["outputs"]["summary"].startswith("DISCHARGE SUMMARY")


@pytest.mark.parametrize("include", [False, True])
@pytest.mark.parametrize("ttl", [None, {"N": "not-a-number"}, {"S": "4102444800"}, {"N": "4102444800.0"},
                                 {"N": "4102444800\n"}, {"N": "0"}, {"N": "1700000000"}])
def test_missing_expired_or_unreadable_ttl_fails_closed(load_status, fake_ddb, include, ttl):
    _seed_complete(fake_ddb, with_outputs=True)
    key = ("discharge-audit-results", f"USER#{JWT_SUB}", f"RES#{JOB_ID}")
    if ttl is None:
        del fake_ddb.items[key]["ttl"]
    else:
        fake_ddb.items[key]["ttl"] = ttl
    app = load_status()
    body = json.loads(app.lambda_handler(_get(include=include), None)["body"])
    assert body["status"] == "expired" and "outputs" not in body and "outputs_label" not in body


def test_opt_in_still_requires_the_callers_own_job_and_result(load_status, fake_ddb):
    _seed_complete(fake_ddb, sub=OTHER_SUB)
    app = load_status()
    evt = _get(include=True)
    assert app.lambda_handler(evt, None)["statusCode"] == 404
    assert len(fake_ddb.get_calls) == 1
    _seed_complete(fake_ddb, with_outputs=False)
    body = json.loads(app.lambda_handler(evt, None)["body"])
    assert body["status"] == "expired" and "outputs" not in body
    assert fake_ddb.get_calls[-1]["Key"]["PK"] == {"S": f"USER#{JWT_SUB}"}


def test_failed_returns_error_code_and_message_no_outputs(load_status, fake_ddb):
    _seed_failed(fake_ddb)
    app = load_status()
    resp = app.lambda_handler(_get(), None)
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])
    assert body["status"] == "failed"
    assert body["error_code"] == "bedrock_error"
    # error_message should be an AWS code, NOT PHI / NOT model output.
    assert body["error_message"] == "ResourceNotFoundException"
    assert "outputs" not in body


# ---------------------------------------------------------------------------
# Fail-closed paths (anti-spoof + safety)
# ---------------------------------------------------------------------------
def test_cross_user_get_returns_404_does_not_leak_existence(load_status, fake_ddb):
    # Seed a job under OTHER_SUB; call as JWT_SUB.
    _seed_complete(fake_ddb, sub=OTHER_SUB)
    app = load_status()
    resp = app.lambda_handler(_get(sub=JWT_SUB), None)
    # Uniform 404 (same as "no such job"). Critically NOT 403, which would
    # confirm the job exists for some other user.
    assert resp["statusCode"] == 404
    body = json.loads(resp["body"])
    assert body["error"] == "not_found"


def test_unknown_job_returns_404(load_status, fake_ddb):
    app = load_status()
    resp = app.lambda_handler(_get(job_id="01HZZZBBBBBBBBBBBBBBBBBBBB"), None)
    assert resp["statusCode"] == 404


def test_invalid_ulid_path_param_returns_404(load_status, fake_ddb):
    app = load_status()
    resp = app.lambda_handler(_get(job_id="../../etc/passwd"), None)
    assert resp["statusCode"] == 404


def test_no_http_context_returns_401(load_status, fake_ddb):
    app = load_status()
    resp = app.lambda_handler({"pathParameters": {"id": JOB_ID}}, None)
    assert resp["statusCode"] == 401


def test_no_jwt_sub_returns_401(load_status, fake_ddb):
    app = load_status()
    evt = _get()
    evt["requestContext"]["authorizer"]["jwt"]["claims"] = {}
    resp = app.lambda_handler(evt, None)
    assert resp["statusCode"] == 401


# ---------------------------------------------------------------------------
# W10 (ADR-013; Codex round 1 on PR #21, findings 2 and 4)
# ---------------------------------------------------------------------------
NOT_FOUND = {"ok": False, "error": "not_found", "message": "no such generation for this user"}


def test_the_404_is_one_fixed_body_for_malformed_unknown_and_another_users(load_status, fake_ddb, caplog):
    """CLASS: the id in the path, repeated before any row has been read under the caller's
    key. An invented, identifier-like value must appear in no body and no log line."""
    _seed_complete(fake_ddb, sub=OTHER_SUB)
    app = load_status()
    typed = "BED-7-QQ Zyxa Quvalim 01-02-1950"
    with caplog.at_level("DEBUG"):
        responses = [app.lambda_handler(_get(job_id=j), None)
                     for j in (typed, "ZYXQVVZYXQVVZYXQVVZYXQVVZY", "../../etc/passwd", f" {JOB_ID} ",
                               JOB_ID, "", None, 7, ["x"])]
    assert all(r["statusCode"] == 404 and json.loads(r["body"]) == NOT_FOUND for r in responses)
    for value in (typed, "ZYXQVVZYXQVVZYXQVVZYXQVVZY", "etc/passwd", JOB_ID):
        assert all(value not in r["body"] for r in responses) and value not in caplog.text


def test_the_404_check_can_fire_positive_control(load_status, fake_ddb, monkeypatch):
    app = load_status()
    typed = "BED-7-QQ Zyxa Quvalim 01-02-1950"
    monkeypatch.setattr(app, "NOT_FOUND_BODY", dict(app.NOT_FOUND_BODY, job_id=typed))
    assert typed in app.lambda_handler(_get(job_id=typed), None)["body"]


def test_outputs_always_say_they_are_the_unreviewed_generated_draft(load_status, fake_ddb):
    """CLASS: generated text beside a flag that can read as "reviewed". The label is on
    every response that has outputs, whatever `draft` says, with the review path."""
    _seed_complete(fake_ddb)
    app = load_status()
    row = fake_ddb.items[("discharge-audit-audit", f"USER#{JWT_SUB}", f"GEN#{JOB_ID}")]
    for draft in (True, False):
        row["draft"] = {"BOOL": draft}
        body = json.loads(app.lambda_handler(_get(include=True), None)["body"])
        assert body["draft"] is draft and "outputs" in body
        assert body["outputs_label"] == "unreviewed_generated_draft"
        assert body["review_path"] == f"/generations/{JOB_ID}/review"


def test_no_outputs_no_label(load_status, fake_ddb):
    app = load_status()
    _seed_pending(fake_ddb)
    assert "outputs_label" not in json.loads(app.lambda_handler(_get(), None)["body"])
    _seed_failed(fake_ddb)
    assert "outputs_label" not in json.loads(app.lambda_handler(_get(), None)["body"])
    _seed_complete(fake_ddb, with_outputs=False)
    body = json.loads(app.lambda_handler(_get(), None)["body"])
    assert body["status"] == "expired" and "outputs" not in body and "outputs_label" not in body


# ---------------------------------------------------------------------------
# W10 follow-ups, PR A (11 Dec 2026; ADR-013 "The review follow-ups, PR A")
# ---------------------------------------------------------------------------
# Follow-up 1 and addition B. CLASS: a failed read in this handler. Members: its two reads (the
# GEN# row, the RES# item) and both kinds of failure (a ClientError, a BotoCoreError). Each answers
# 500 lookup_failed, never "expired", and logs ONE line: the event, API Gateway's request id and
# the error's code. Never the error's free-form text.
REQUEST_ID = "req-status-0001"
SECRET = "BED-7-QQ-Zyxa-Quvalim"
AUDIT, RESULTS = "discharge-audit-audit", "discharge-audit-results"
FAILURES = {
    "client_error": (ClientError({"Error": {"Code": "ProvisionedThroughputExceededException",
                                            "Message": f"table busy for {SECRET}"}}, "GetItem"),
                     "ProvisionedThroughputExceededException"),
    "botocore_error": (EndpointConnectionError(endpoint_url=f"https://dynamodb.invalid/{SECRET}"),
                       "EndpointConnectionError"),
}
READS = {AUDIT: "status_audit_get_failed", RESULTS: "status_results_get_failed"}


def _get_with_request_id(request_id=REQUEST_ID, **kw):
    evt = _get(**kw)
    evt["requestContext"]["requestId"] = request_id
    return evt


def _fail_reads_of(fake_ddb, monkeypatch, table, exc):
    real = fake_ddb.get_item

    def get_item(**kw):
        if kw["TableName"] == table:
            raise exc
        return real(**kw)
    monkeypatch.setattr(fake_ddb, "get_item", get_item)


@pytest.mark.parametrize("table", sorted(READS))
@pytest.mark.parametrize("kind", sorted(FAILURES))
def test_a_failed_read_is_500_lookup_failed_and_logs_the_code_and_the_request_id_only(
        load_status, fake_ddb, monkeypatch, caplog, table, kind):
    exc, code = FAILURES[kind]
    _seed_complete(fake_ddb)
    app = load_status()
    _fail_reads_of(fake_ddb, monkeypatch, table, exc)
    with caplog.at_level("DEBUG"):
        resp = app.lambda_handler(_get_with_request_id(), None)
    assert resp["statusCode"] == 500
    assert json.loads(resp["body"]) == {"ok": False, "error": "lookup_failed", "message": code}
    assert "expired" not in resp["body"] and "outputs" not in resp["body"]
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.levelname == "ERROR"]
    assert lines == [{"event": READS[table], "request_id": REQUEST_ID, "aws_code": code}]
    assert SECRET not in caplog.text and SECRET not in resp["body"]


def test_the_failed_read_check_can_fire_positive_control(load_status, fake_ddb, monkeypatch, caplog):
    """The sentinel IS in the error: a handler that logged the error whole would show it."""
    exc, _code = FAILURES["client_error"]
    assert SECRET in str(exc.response) and SECRET in str(FAILURES["botocore_error"][0])
    _seed_complete(fake_ddb)
    app = load_status()
    _fail_reads_of(fake_ddb, monkeypatch, AUDIT, exc)
    monkeypatch.setattr(app, "_aws_code", lambda e: str(e.response["Error"]))      # the fault, put back
    with caplog.at_level("DEBUG"):
        app.lambda_handler(_get_with_request_id(), None)
    assert SECRET in caplog.text


def test_a_missing_or_expired_results_item_is_still_expired_only_a_failed_read_is_not(load_status, fake_ddb):
    """The partner of the table above: "expired" is kept for the row that is really gone."""
    _seed_complete(fake_ddb, with_outputs=False)
    body = json.loads(load_status().lambda_handler(_get_with_request_id(), None)["body"])
    assert body["status"] == "expired" and body["error"] == "outputs_unavailable"


@pytest.mark.parametrize("rid", [f"{SECRET} 01-02-1950", "x" * 65, "", None, ["a"], {"a": 1}, 7])
def test_a_request_id_that_is_not_api_gateways_shape_is_logged_as_unavailable(
        load_status, fake_ddb, monkeypatch, caplog, rid):
    _seed_complete(fake_ddb)
    app = load_status()
    _fail_reads_of(fake_ddb, monkeypatch, AUDIT, FAILURES["client_error"][0])
    with caplog.at_level("DEBUG"):
        app.lambda_handler(_get_with_request_id(request_id=rid), None)
    assert '"request_id": "unavailable"' in caplog.text
    if isinstance(rid, str) and rid:
        assert rid not in caplog.text


# Follow-up 5. CLASS: a regular-expression check of a caller-supplied value that `$` lets through
# with a final newline. Here: the id in the path. It takes the fixed 404 BEFORE any read.
@pytest.mark.parametrize("job_id", [JOB_ID + "\n", "ZYXQVVZYXQVVZYXQVVZYXQVVZY\n", JOB_ID + "\n\n", "\n" + JOB_ID])
def test_an_id_with_a_newline_is_the_fixed_404_before_any_read(load_status, fake_ddb, job_id):
    _seed_complete(fake_ddb)
    app = load_status()
    resp = app.lambda_handler(_get(job_id=job_id), None)
    assert resp["statusCode"] == 404 and json.loads(resp["body"]) == NOT_FOUND
    assert fake_ddb.get_calls == []


# Codex round 1 on PR #34, finding 4. CLASS: a response built across the results item's expiry.
# The ttl is checked when the item is read; building the response takes time, and the review
# endpoint checks again once its response exists (review_app._view_response). Here the clock
# is controlled: it stands one second before the ttl at the read and reaches the ttl while the
# response is built. Both kinds of request, the poll and the explicit opt-in, are in the class.
@pytest.mark.parametrize("include", [False, True])
@pytest.mark.parametrize("crosses", [False, True])
def test_a_response_built_across_the_expiry_is_expired_and_carries_no_outputs(
        load_status, fake_ddb, monkeypatch, include, crosses):
    _seed_complete(fake_ddb, with_outputs=True)
    ttl = 4102444800
    key = ("discharge-audit-results", f"USER#{JWT_SUB}", f"RES#{JOB_ID}")
    fake_ddb.items[key]["ttl"] = {"N": str(ttl)}
    app = load_status()
    now = [ttl - 1]
    monkeypatch.setattr(app.time, "time", lambda: now[0])
    real = app._output_hashes

    def building(job_item):
        out = real(job_item)
        now[0] += int(crosses)       # the expiry passes while the response is being built
        return out

    monkeypatch.setattr(app, "_output_hashes", building)
    resp = app.lambda_handler(_get(include=include), None)
    assert resp["statusCode"] == 200
    body = json.loads(resp["body"])
    if crosses:
        assert body["status"] == "expired" and body["error"] == "outputs_unavailable"
        assert "outputs" not in body and "outputs_label" not in body
        assert "DISCHARGE SUMMARY" not in resp["body"] and "Dear GP" not in resp["body"]
    else:
        assert body["status"] == "complete" and "error" not in body
        assert ("outputs" in body) == include
