"""Unit tests for the slice-4b dispatcher Lambda (src/dispatcher/app.py).

The contracts the dispatcher MUST satisfy, restated as tests:

  1. Anti-spoof: user_sub comes from the verified JWT claim, never from the
     request body. Body-supplied user_sub is silently ignored.
  2. POST without Idempotency-Key -> 202 + new job_id, GEN# row written
     pending, worker invoked async.
  3. POST with Idempotency-Key (first time) -> 202, IDEM# receipt written
     alongside the GEN# pending row.
  4. POST with the SAME Idempotency-Key (replay) -> 200 (not 202), same
     job_id, idempotent_replay=true, worker NOT invoked a second time.
  5. POST without an HTTP/JWT context -> 401 (defensive fail-closed).
  6. POST with bad input (no notes, oversized notes, malformed key) -> 4xx.
  7. Worker invoke failure -> GEN# row flipped to status=failed via the
     dispatcher's mark_failed path; client sees 503 + job_id.
"""

from __future__ import annotations

import copy
import json

import pytest
from botocore.exceptions import ClientError

from conftest import http_api_event


JWT_SUB = "1682f284-bf41-7032-aa6b-cognito00sub"


def _post(body=None, headers=None):
    return http_api_event(JWT_SUB, body=body, headers=headers,
                           method="POST", path="/generate")


# ---------------------------------------------------------------------------
# Happy paths
# ---------------------------------------------------------------------------
def test_post_without_idempotency_key_returns_202_and_invokes_worker(
        load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"notes": "72M NSTEMI, started ticagrelor."}), None)

    assert resp["statusCode"] == 202
    body = json.loads(resp["body"])
    assert body["ok"] is True
    assert body["status"] == "pending"
    assert body["job_id"]
    assert body["poll_url"].startswith("/generations/")
    # GEN# pending row + IDEM# receipt (auto-generated UUID) written via transaction.
    assert len(fake_ddb.transact_calls) == 1
    items = fake_ddb.transact_calls[0]
    assert len(items) == 2
    sks = sorted(op["Put"]["Item"]["SK"]["S"] for op in items)
    assert any(sk.startswith("GEN#") for sk in sks)
    assert any(sk.startswith("IDEM#") for sk in sks)
    # Worker fired exactly once, async.
    assert len(fake_lambda.invocations) == 1
    inv = fake_lambda.invocations[0]
    assert inv["InvocationType"] == "Event"
    assert inv["FunctionName"] == "discharge-audit-generate"
    assert inv["Payload"]["user_sub"] == JWT_SUB
    assert inv["Payload"]["job_id"] == body["job_id"]


def test_post_with_idempotency_key_writes_receipt_with_that_key(
        load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    key = "11111111-2222-3333-4444-555555555555"
    resp = app.lambda_handler(_post(
        body={"notes": "UTI, ciprofloxacin started."},
        headers={"idempotency-key": key},
    ), None)
    assert resp["statusCode"] == 202
    body = json.loads(resp["body"])
    # The IDEM# row must use the SUPPLIED key, not a generated one.
    idem_items = [op["Put"]["Item"] for op in fake_ddb.transact_calls[0]
                   if op["Put"]["Item"]["SK"]["S"].startswith("IDEM#")]
    assert len(idem_items) == 1
    assert idem_items[0]["SK"]["S"] == f"IDEM#{key}"
    assert idem_items[0]["generation_id"]["S"] == body["job_id"]
    # IDEM row carries a TTL attribute (epoch seconds).
    assert "ttl" in idem_items[0]
    assert int(idem_items[0]["ttl"]["N"]) > 0


def test_idempotent_replay_returns_200_not_202_and_does_not_invoke_worker_again(
        load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    key = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    notes = "Same notes both times."

    # First call: 202 + worker invoked.
    first = app.lambda_handler(_post(body={"notes": notes},
                                      headers={"idempotency-key": key}), None)
    first_body = json.loads(first["body"])
    assert first["statusCode"] == 202
    assert len(fake_lambda.invocations) == 1

    # Second call with the SAME key: 200 + same job_id, no new invoke.
    second = app.lambda_handler(_post(body={"notes": notes},
                                       headers={"idempotency-key": key}), None)
    second_body = json.loads(second["body"])
    assert second["statusCode"] == 200
    assert second_body["job_id"] == first_body["job_id"]
    assert second_body.get("idempotent_replay") is True
    assert len(fake_lambda.invocations) == 1  # NOT invoked again


# ---------------------------------------------------------------------------
# Anti-spoof: JWT wins over body
# ---------------------------------------------------------------------------
def test_anti_spoof_ignores_body_user_sub(load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={
        "notes": "x",
        "user_sub": "ATTACKER-SUB-NOT-MINE",   # MUST be ignored
    }), None)
    assert resp["statusCode"] == 202
    # GEN# row PK must use the JWT sub, not the body sub.
    gen_items = [op["Put"]["Item"] for op in fake_ddb.transact_calls[0]
                  if op["Put"]["Item"]["SK"]["S"].startswith("GEN#")]
    assert gen_items[0]["PK"]["S"] == f"USER#{JWT_SUB}"
    assert gen_items[0]["user_sub"]["S"] == JWT_SUB
    # Worker payload likewise carries the JWT sub, not the body value.
    assert fake_lambda.invocations[0]["Payload"]["user_sub"] == JWT_SUB


# ---------------------------------------------------------------------------
# Fail-closed paths
# ---------------------------------------------------------------------------
def test_no_http_context_returns_401(load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    resp = app.lambda_handler({"notes": "console test"}, None)
    assert resp["statusCode"] == 401
    assert fake_lambda.invocations == []


def test_no_jwt_sub_returns_401(load_dispatcher, fake_ddb):
    app = load_dispatcher()
    evt = _post(body={"notes": "x"})
    # Wipe the sub claim
    evt["requestContext"]["authorizer"]["jwt"]["claims"] = {}
    resp = app.lambda_handler(evt, None)
    assert resp["statusCode"] == 401


def test_missing_notes_returns_400(load_dispatcher):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"output_type": "summary"}), None)
    assert resp["statusCode"] == 400
    assert json.loads(resp["body"])["error"] == "bad_request"


def test_oversized_notes_returns_413(load_dispatcher):
    app = load_dispatcher()
    huge = "x" * 50_001
    resp = app.lambda_handler(_post(body={"notes": huge}), None)
    assert resp["statusCode"] == 413


def test_malformed_idempotency_key_returns_400(load_dispatcher):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(
        body={"notes": "x"},
        headers={"idempotency-key": "not-a-uuid"},
    ), None)
    assert resp["statusCode"] == 400


# ---------------------------------------------------------------------------
# Worker invoke failure -> failed row + 503
# ---------------------------------------------------------------------------
def test_worker_invoke_failure_marks_row_failed_and_returns_503(
        load_dispatcher, fake_ddb, fake_lambda):
    fake_lambda.next_error = ClientError(
        error_response={"Error": {"Code": "TooManyRequestsException",
                                    "Message": "throttled"}},
        operation_name="Invoke",
    )
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"notes": "x"}), None)
    assert resp["statusCode"] == 503
    body = json.loads(resp["body"])
    assert body["job_id"]
    # The GEN# row should now be status=failed.
    gen_rows = [v for k, v in fake_ddb.items.items()
                if k[1] == f"USER#{JWT_SUB}" and k[2].startswith("GEN#")]
    assert gen_rows
    assert gen_rows[0]["status"]["S"] == "failed"
    assert gen_rows[0]["error_code"]["S"] == "worker_invoke_failed"


# ---------------------------------------------------------------------------
# W10 (HAZ-15): an Idempotency-Key is bound to the notes it was first used with
# ---------------------------------------------------------------------------
KEY = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def _gen_rows(fake_ddb):
    return [k for k in fake_ddb.items if k[2].startswith("GEN#")]


def test_a_replayed_key_with_different_notes_is_refused_and_starts_nothing(
        load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    first = app.lambda_handler(_post(body={"notes": "Invented patient one, cough."},
                                     headers={"idempotency-key": KEY}), None)
    first_job = json.loads(first["body"])["job_id"]
    second = app.lambda_handler(_post(body={"notes": "Invented patient two, fall."},
                                      headers={"idempotency-key": KEY}), None)
    body = json.loads(second["body"])
    assert second["statusCode"] == 409
    assert body["ok"] is False and body["error"] == "idempotency_key_reused"
    assert "job_id" not in body and "poll_url" not in body
    assert first_job not in second["body"]             # the other generation is not handed back
    assert len(fake_lambda.invocations) == 1           # nothing started
    assert len(_gen_rows(fake_ddb)) == 1


def test_notes_that_differ_only_in_outer_whitespace_are_the_same_notes(
        load_dispatcher, fake_ddb, fake_lambda):
    """The dispatcher hashes the notes after str.strip(); a retry that differs only there
    is a replay, not a different patient."""
    app = load_dispatcher()
    first = app.lambda_handler(_post(body={"notes": "Invented notes."},
                                     headers={"idempotency-key": KEY}), None)
    second = app.lambda_handler(_post(body={"notes": "\n  Invented notes. \t"},
                                      headers={"idempotency-key": KEY}), None)
    assert second["statusCode"] == 200
    assert json.loads(second["body"])["job_id"] == json.loads(first["body"])["job_id"]


def test_a_receipt_with_no_notes_hash_cannot_be_replayed(load_dispatcher, fake_ddb, fake_lambda):
    app = load_dispatcher()
    app.lambda_handler(_post(body={"notes": "Invented notes."}, headers={"idempotency-key": KEY}), None)
    receipt = next(v for k, v in fake_ddb.items.items() if k[2] == f"IDEM#{KEY}")
    del receipt["input_sha256"]
    again = app.lambda_handler(_post(body={"notes": "Invented notes."},
                                     headers={"idempotency-key": KEY}), None)
    assert again["statusCode"] == 409
    assert json.loads(again["body"])["error"] == "idempotency_key_reused"
    assert len(fake_lambda.invocations) == 1


def test_the_transaction_collision_path_compares_the_notes_too(
        load_dispatcher, fake_ddb, fake_lambda, monkeypatch):
    """Two requests race: the fast-path lookup misses, the transaction collides on the
    IDEM# row, and the second lookup finds the other request's receipt."""
    app = load_dispatcher()
    app.lambda_handler(_post(body={"notes": "Invented patient one."},
                             headers={"idempotency-key": KEY}), None)
    real, calls = app._lookup_idem, []

    def miss_once(user_sub, key):
        calls.append(key)
        return None if len(calls) == 1 else real(user_sub, key)
    monkeypatch.setattr(app, "_lookup_idem", miss_once)
    resp = app.lambda_handler(_post(body={"notes": "Invented patient two."},
                                    headers={"idempotency-key": KEY}), None)
    assert len(calls) == 2
    assert resp["statusCode"] == 409
    assert json.loads(resp["body"])["error"] == "idempotency_key_reused"
    assert len(fake_lambda.invocations) == 1 and len(_gen_rows(fake_ddb)) == 1


def test_the_refusal_is_logged_without_the_key_or_any_hash(load_dispatcher, fake_ddb, fake_lambda, caplog):
    app = load_dispatcher()
    app.lambda_handler(_post(body={"notes": "Invented patient one."},
                             headers={"idempotency-key": KEY}), None)
    with caplog.at_level("INFO"):
        caplog.clear()
        app.lambda_handler(_post(body={"notes": "Invented patient two."},
                                 headers={"idempotency-key": KEY}), None)
    assert "idempotency_key_reused" in caplog.text
    assert KEY not in caplog.text and "Invented" not in caplog.text


# ---------------------------------------------------------------------------
# W10 follow-ups, PR A (11 Dec 2026; ADR-013 "The review follow-ups, PR A")
# ---------------------------------------------------------------------------
REQUEST_ID = "req-dispatch-0001"
SECRET = "BED-7-QQ-Zyxa-Quvalim"
OUTPUT_TYPE = "summary,gp_letter,patient"


def _post_with_request_id(body=None, headers=None, request_id=REQUEST_ID):
    evt = _post(body=body, headers=headers)
    evt["requestContext"]["requestId"] = request_id
    return evt


def _aws(code, operation="X", **extra):
    return ClientError({"Error": {"Code": code, "Message": f"refused for {SECRET}"}, **extra}, operation)


# Follow-up 1. CLASS: a log line that carries an AWS error's free-form text. Members here: the
# dispatcher's four log calls that take an AWS error. Each logs the event, API Gateway's request
# id and the error's code, and nothing else.

def _fail_transaction(app, fake_ddb, fake_lambda, monkeypatch):
    def boom(**kw):
        raise _aws("ProvisionedThroughputExceededException", "TransactWriteItems")
    monkeypatch.setattr(fake_ddb, "transact_write_items", boom)
    return {}, 500


def _cancel_transaction(app, fake_ddb, fake_lambda, monkeypatch):
    def boom(**kw):
        raise _aws("TransactionCanceledException", "TransactWriteItems", CancellationReasons=[
            {"Code": "ConditionalCheckFailed", "Message": f"The conditional request failed for {SECRET}"},
            {"Code": "None"}])
    monkeypatch.setattr(fake_ddb, "transact_write_items", boom)
    return {}, 500


def _fail_invoke(app, fake_ddb, fake_lambda, monkeypatch):
    fake_lambda.next_error = _aws("TooManyRequestsException", "Invoke")
    return {}, 503


def _fail_idem_lookup(app, fake_ddb, fake_lambda, monkeypatch):
    def boom(**kw):
        raise _aws("InternalServerError", "GetItem")
    monkeypatch.setattr(fake_ddb, "get_item", boom)
    return {"idempotency-key": KEY}, 202


def _fail_mark_failed(app, fake_ddb, fake_lambda, monkeypatch):
    fake_lambda.next_error = _aws("TooManyRequestsException", "Invoke")

    def boom(**kw):
        raise _aws("RequestLimitExceeded", "UpdateItem")
    monkeypatch.setattr(fake_ddb, "update_item", boom)
    return {}, 503


LOG_SITES = {      # name -> (how it is made to fail, the log lines it must leave)
    "transaction_failed": (_fail_transaction, [("dispatch_transact_failed", "ProvisionedThroughputExceededException")]),
    "transaction_cancelled": (_cancel_transaction, [("dispatch_transact_failed", "TransactionCanceledException")]),
    "invoke_failed": (_fail_invoke, [("worker_invoke_failed", "TooManyRequestsException")]),
    "idem_lookup_failed": (_fail_idem_lookup, [("idem_lookup_failed", "InternalServerError")]),
    "mark_failed_failed": (_fail_mark_failed, [("worker_invoke_failed", "TooManyRequestsException"),
                                               ("mark_failed_skipped", "RequestLimitExceeded")]),
}


@pytest.mark.parametrize("site", sorted(LOG_SITES))
def test_an_aws_error_is_logged_as_its_code_and_the_request_id_never_its_text(
        load_dispatcher, fake_ddb, fake_lambda, monkeypatch, caplog, site):
    arrange, expected = LOG_SITES[site]
    app = load_dispatcher()
    headers, status = arrange(app, fake_ddb, fake_lambda, monkeypatch)
    with caplog.at_level("DEBUG"):
        resp = app.lambda_handler(_post_with_request_id(body={"notes": "Invented notes."}, headers=headers), None)
    assert resp["statusCode"] == status
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.levelname == "ERROR"]
    assert lines == [{"event": event, "request_id": REQUEST_ID, "aws_code": code} for event, code in expected]
    assert SECRET not in caplog.text and SECRET not in resp["body"]


def test_the_dispatchers_log_check_can_fire_positive_control(load_dispatcher, fake_ddb, fake_lambda, monkeypatch, caplog):
    app = load_dispatcher()
    _fail_invoke(app, fake_ddb, fake_lambda, monkeypatch)
    monkeypatch.setattr(app, "_aws_code", lambda e: str(e.response["Error"]))      # the fault, put back
    with caplog.at_level("DEBUG"):
        app.lambda_handler(_post_with_request_id(body={"notes": "Invented notes."}), None)
    assert SECRET in caplog.text


@pytest.mark.parametrize("rid", [f"{SECRET} 01-02-1950", "x" * 65, "", None, ["a"], {"a": 1}, 7])
def test_a_request_id_that_is_not_api_gateways_shape_is_logged_as_unavailable(
        load_dispatcher, fake_ddb, fake_lambda, monkeypatch, caplog, rid):
    app = load_dispatcher()
    _fail_invoke(app, fake_ddb, fake_lambda, monkeypatch)
    with caplog.at_level("DEBUG"):
        app.lambda_handler(_post_with_request_id(body={"notes": "Invented notes."}, request_id=rid), None)
    assert '"request_id": "unavailable"' in caplog.text
    if isinstance(rid, str) and rid:
        assert rid not in caplog.text


def test_the_request_id_of_one_request_is_never_logged_for_the_next(load_dispatcher, fake_ddb, fake_lambda,
                                                                     monkeypatch, caplog):
    app = load_dispatcher()
    app.lambda_handler(_post_with_request_id(body={"notes": "Invented notes."}, request_id="req-first"), None)
    _fail_invoke(app, fake_ddb, fake_lambda, monkeypatch)
    with caplog.at_level("DEBUG"):
        caplog.clear()
        app.lambda_handler(_post_with_request_id(body={"notes": "Invented notes."}, request_id=None), None)
    assert "req-first" not in caplog.text and '"request_id": "unavailable"' in caplog.text


# Follow-up 7, with the author's answer 5 and addition A. CLASS: a caller value that reaches a
# string operation, an encode, a hash or a store unchecked. Members in the dispatcher: the body
# (not a JSON object), `notes` (not a string; a string UTF-8 cannot encode, such as a lone
# surrogate), `output_type` (anything but the one value this service makes) and the
# Idempotency-Key header. Each is 400 bad_request, and NOTHING is written or started.

def _raw(obj) -> str:
    """The body as a browser would send it: JSON text, with any surrogate as a \\u escape."""
    return json.dumps(obj)


SURROGATES = {"lone_high": "\ud800", "lone_low": "\udfff", "reversed_pair": "\udc00\ud83d",
              "inside_text": "5\ud83dmg"}
CLINICAL_LOOKING = "Zyxa Quvalim, bed 7: zyxoprine 10mg ON stopped; cough and fever"     # invented
REFUSED_BODIES = {
    "body_is_an_array": _raw(["x"]),
    "body_is_a_string": _raw("notes"),
    "body_is_a_number": _raw(7),
    "body_is_null": _raw(None),
    "body_is_true": _raw(True),
    "notes_is_a_number": _raw({"notes": 5}),
    "notes_is_zero": _raw({"notes": 0}),
    "notes_is_a_list": _raw({"notes": ["Invented notes."]}),
    "notes_is_an_object": _raw({"notes": {"text": "Invented notes."}}),
    "notes_is_true": _raw({"notes": True}),
    "notes_is_null": _raw({"notes": None}),
    **{f"notes_{name}": _raw({"notes": f"Invented notes {s} end."}) for name, s in SURROGATES.items()},
    "output_type_is_a_number": _raw({"notes": "Invented notes.", "output_type": 5}),
    "output_type_is_a_list": _raw({"notes": "Invented notes.", "output_type": [OUTPUT_TYPE]}),
    "output_type_is_null": _raw({"notes": "Invented notes.", "output_type": None}),
    "output_type_is_empty": _raw({"notes": "Invented notes.", "output_type": ""}),
    "output_type_is_another_word": _raw({"notes": "Invented notes.", "output_type": "summary"}),
    "output_type_in_capitals": _raw({"notes": "Invented notes.", "output_type": OUTPUT_TYPE.upper()}),
    "output_type_is_a_long_string": _raw({"notes": "Invented notes.", "output_type": "x" * 100_000}),
    "output_type_is_clinical_looking_text": _raw({"notes": "Invented notes.", "output_type": CLINICAL_LOOKING}),
    "output_type_with_the_value_and_more": _raw({"notes": "Invented notes.",
                                                 "output_type": OUTPUT_TYPE + "," + CLINICAL_LOOKING}),
    **{f"output_type_{name}": _raw({"notes": "Invented notes.", "output_type": s})
       for name, s in SURROGATES.items()},
}


@pytest.mark.parametrize("name", sorted(REFUSED_BODIES))
def test_a_caller_value_of_the_wrong_kind_is_400_and_nothing_is_written_or_started(
        load_dispatcher, fake_ddb, fake_lambda, caplog, name):
    app = load_dispatcher()
    with caplog.at_level("DEBUG"):
        resp = app.lambda_handler(_post(body=REFUSED_BODIES[name], headers={"idempotency-key": KEY}), None)
    body = json.loads(resp["body"])
    assert (resp["statusCode"], body["ok"], body["error"]) == (400, False, "bad_request"), name
    assert fake_ddb.items == {} and fake_ddb.transact_calls == [] and fake_ddb.put_calls == []
    assert fake_lambda.invocations == []
    for typed in (CLINICAL_LOOKING, "x" * 200):
        assert typed not in resp["body"] and typed not in caplog.text


@pytest.mark.parametrize("header", [5, ["a"], {"a": 1}, True])
def test_an_idempotency_key_that_is_not_a_string_is_400(load_dispatcher, fake_ddb, fake_lambda, header):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"notes": "Invented notes."}, headers={"idempotency-key": header}), None)
    assert resp["statusCode"] == 400 and json.loads(resp["body"])["error"] == "bad_request"
    assert fake_ddb.items == {} and fake_lambda.invocations == []


@pytest.mark.parametrize("sent", ["absent", OUTPUT_TYPE, f"  {OUTPUT_TYPE}\n"])
def test_the_gen_row_stores_the_one_output_type_whatever_was_sent(load_dispatcher, fake_ddb, fake_lambda, sent):
    app = load_dispatcher()
    body = {"notes": "Invented notes."}
    if sent != "absent":
        body["output_type"] = sent
    resp = app.lambda_handler(_post(body=body), None)
    assert resp["statusCode"] == 202
    gen = next(v for k, v in fake_ddb.items.items() if k[2].startswith("GEN#"))
    assert gen["output_type"] == {"S": OUTPUT_TYPE} == {"S": app.OUTPUT_TYPE}


def test_no_caller_string_is_stored_on_the_audit_rows(load_dispatcher, fake_ddb, fake_lambda):
    """The audit table is hash-only (ADR-002). Of everything a caller sends, the rows the
    dispatcher writes hold the Idempotency-Key (a checked UUID) and nothing else."""
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"notes": CLINICAL_LOOKING, "output_type": OUTPUT_TYPE, "other": CLINICAL_LOOKING},
                                    headers={"idempotency-key": KEY}), None)
    assert resp["statusCode"] == 202
    stored = repr(copy.deepcopy(fake_ddb.items))
    assert "Quvalim" not in stored and "zyxoprine" not in stored and KEY in stored


def test_notes_with_a_real_astral_character_are_accepted(load_dispatcher, fake_ddb, fake_lambda):
    """The control for the surrogate rows: a PAIR is one character and encodes."""
    app = load_dispatcher()
    raw = _raw({"notes": "Invented notes \U0001F600 end."})
    assert "\\ud83d\\ude00" in raw
    resp = app.lambda_handler(_post(body=raw), None)
    assert resp["statusCode"] == 202
    assert fake_lambda.invocations[0]["Payload"]["notes"] == "Invented notes \U0001F600 end."


# ---------------------------------------------------------------------------
# Codex round 1 on PR #24 (at 0030ba7), 11 Dec 2026; ADR-013, "After Codex round 1 on PR #24"
# ---------------------------------------------------------------------------
# P2 6. CLASS: an Idempotency-Key header that is present and is not a string. null is one: the
# absent-key default is for a header that is MISSING, not for a value that reads as nothing.

@pytest.mark.parametrize("header", [None, 0, False, 0.0, [], {}, 5, ["a"], {"a": 1}, True],
                         ids=["null", "zero", "false", "zero_float", "empty_list", "empty_object", "number", "list",
                              "object", "true"])
@pytest.mark.parametrize("name", ["idempotency-key", "Idempotency-Key"])
def test_a_present_idempotency_key_that_is_not_a_string_is_400_null_included(load_dispatcher, fake_ddb, fake_lambda,
                                                                             header, name):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"notes": "Invented notes."}, headers={name: header}), None)
    assert resp["statusCode"] == 400 and json.loads(resp["body"])["error"] == "bad_request"
    assert fake_ddb.items == {} and fake_ddb.transact_calls == [] and fake_lambda.invocations == []


@pytest.mark.parametrize("headers", [None, {}, {"content-type": "application/json"}, {"idempotency-key": ""},
                                     {"idempotency-key": "   "}],
                         ids=["no_headers", "empty_headers", "another_header", "an_empty_string", "spaces"])
def test_a_missing_or_empty_idempotency_key_still_starts_a_job_without_one(load_dispatcher, fake_ddb, fake_lambda, headers):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body={"notes": "Invented notes."}, headers=headers), None)
    assert resp["statusCode"] == 202 and len(fake_lambda.invocations) == 1


# P2 7. CLASS: an exception json.loads raises on the caller's body. On a str it raises
# JSONDecodeError (a ValueError), a plain ValueError for an integer over the interpreter's digit
# limit, and RecursionError for a body nested too deep. Each is 400 bad_request; nothing is
# written or started.
UNPARSEABLE = {
    "not_json": "{not json",
    "an_integer_over_the_digit_limit": "1" * 5000,
    "one_inside_the_object": '{"notes": ' + "1" * 5000 + "}",
    "nested_too_deep": "[" * 50_000 + "]" * 50_000,
    "notes_nested_too_deep": '{"notes": ' + "[" * 50_000 + "]" * 50_000 + "}",
}


@pytest.mark.parametrize("name", sorted(UNPARSEABLE))
def test_a_body_json_cannot_parse_is_400_whatever_it_raises(load_dispatcher, fake_ddb, fake_lambda, name):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body=UNPARSEABLE[name], headers={"idempotency-key": KEY}), None)
    assert resp["statusCode"] == 400 and json.loads(resp["body"])["error"] == "bad_request"
    assert fake_ddb.items == {} and fake_ddb.transact_calls == [] and fake_lambda.invocations == []


# P3 8. The order of the checks on `notes`: a string; not empty after the strip; encodable; then
# the length. So notes that are over the limit AND cannot be encoded are refused as what they are
# (400 bad_request), not as too long.
@pytest.mark.parametrize("notes,status,error", [
    ("x" * 50_000, 202, None),
    ("x" * 50_001, 413, "payload_too_large"),
    ("x" * 49_999 + "\ud800", 400, "bad_request"),                 # at the limit, not encodable
    ("x" * 50_000 + "\ud800", 400, "bad_request"),                 # over the limit AND not encodable
    ("\ud800" + "x" * 60_000, 400, "bad_request"),
    ("   " + "x" * 50_000 + "\n", 202, None),                      # the strip comes before the length
], ids=["at_the_limit", "over_the_limit", "at_the_limit_unencodable", "over_the_limit_unencodable",
        "far_over_unencodable", "over_only_by_outer_space"])
def test_notes_are_checked_for_encoding_before_length(load_dispatcher, fake_ddb, fake_lambda, notes, status, error):
    app = load_dispatcher()
    resp = app.lambda_handler(_post(body=json.dumps({"notes": notes})), None)
    assert resp["statusCode"] == status
    if error:
        assert json.loads(resp["body"])["error"] == error and fake_ddb.items == {} and fake_lambda.invocations == []
