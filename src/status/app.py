"""
AI Discharge Summary Assistant - status Lambda (Phase 2, slice 4b).

Backs `GET /generations/{job_id}` on the HTTP API. The client polls this after
receiving 202 from the dispatcher. Polling returns metadata only. The synthetic
canary explicitly requests labelled generated drafts for its structural checks.

Anti-spoof is enforced by the schema, not by a separate check: every row's
PK embeds `user_sub`, so a GetItem against
    PK=USER#<jwt sub>, SK=GEN#<job_id>
naturally returns nothing if the job belongs to another user. We surface that
as a 404 - the same response another user would see if the job did not exist -
which is the correct posture for not leaking the existence of other users'
work. (cf. Cognito's PreventUserExistenceErrors.)

W10 (ADR-013; feature branch only), two changes to what this endpoint answers:

  - The 404 is ONE FIXED BODY that does not echo the id from the path. Until a row has
    been read under the caller's own key, that id is only text the caller typed. The
    review endpoint answers the same body, so malformed, unknown and another user's are
    indistinguishable across both.
  - Only the exact query ?include=unreviewed_generated_draft returns `outputs`.
    A cached pre-gate client that polls without it cannot display original drafts.
    After a review the row's `draft` is
    false, but this endpoint never serves reviewed text: an edited document's final text
    and whether a document may be released are the review endpoint's to say. So every
    response that carries `outputs` also carries `outputs_label` =
    "unreviewed_generated_draft" and `review_path`, whatever `draft` says.

The execution role (see infra/template.yaml) is scoped to exactly:
  - dynamodb:GetItem on the audit table (status row) and the results table,
  - kms:Decrypt on the CMK via DynamoDB only (kms:ViaService),
  - write to this function's own log group.
There is deliberately NO PutItem / UpdateItem / DeleteItem on either table -
the status endpoint is strictly read-only.

W10 follow-ups (ADR-013, "The review follow-ups, PR A"; feature branch only):

  - A FAILED READ IS NEVER "EXPIRED". Either read (the GEN# row, the RES# item) failing
    for either reason (a ClientError, a BotoCoreError) answers 500 `lookup_failed`. Only
    a RES# item that is missing or lacks a valid future integer ttl is `expired`.
  - A LOG LINE NEVER CARRIES AN AWS ERROR'S TEXT. A failed read logs one line: the event,
    API Gateway's request id and the error's code. The error's `Message` is free text
    that AWS writes; nothing has shown it to be free of the caller's input.
  - THE ID IN THE PATH IS CHECKED WITH `fullmatch`. `match` with a `$` passes a final
    newline, and that id then reached DynamoDB before its 404.
"""

import json
import logging
import os
import re
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError

# --- configuration --------------------------------------------------------
REGION = os.environ.get("AWS_REGION", "eu-west-2")
AUDIT_TABLE_NAME = os.environ["AUDIT_TABLE_NAME"]
RESULTS_TABLE_NAME = os.environ["RESULTS_TABLE_NAME"]

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_ddb = boto3.client("dynamodb", region_name=REGION)

# ULIDs are 26 chars of Crockford base32 (excludes I, L, O, U). A tight regex
# saves us from passing arbitrary path values into a GetItem - defensive
# (DynamoDB would reject them anyway, but failing fast is friendlier).
# Used with fullmatch only: `$` alone also matches before a final newline.
_ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_TTL_RE = re.compile(r"[0-9]{1,38}")
_OUTPUT_FIELDS = ("summary", "gp_letter", "patient")
# API Gateway's own request id. Logged only in this shape; the same pattern as the
# dispatcher's and the review function's (tests/test_handler_source.py holds the three).
_REQUEST_ID = re.compile(r"[A-Za-z0-9_=-]{1,64}")

# What `outputs` are, whatever the row's `draft` flag says (ADR-013; Codex round 1,
# finding 4). The same word the review view uses for a document's `text`.
OUTPUTS_LABEL = "unreviewed_generated_draft"
NOT_FOUND_BODY = {"ok": False, "error": "not_found", "message": "no such generation for this user"}


class _LookupFailed(Exception):
    """A read failed. `aws_code` is the service's error code or the exception's type name:
    fixed words, never the error's message."""

    def __init__(self, aws_code: str):
        super().__init__(aws_code)
        self.aws_code = aws_code


def _aws_code(exc) -> str:
    if isinstance(exc, ClientError):
        return exc.response.get("Error", {}).get("Code", "Unknown")
    return type(exc).__name__


def _read(table: str, user_sub: str, sk: str, event: str, request_id: str, *, fields=()):
    """One consistent GetItem under the caller's own key. Returns the item or None; raises
    _LookupFailed after logging the event, the request id and the error's code - only."""
    projection = {}
    if fields:
        names = {f"#{field}": field for field in fields}
        projection = {"ProjectionExpression": ", ".join(names), "ExpressionAttributeNames": names}
    try:
        return _ddb.get_item(TableName=table, Key={"PK": {"S": f"USER#{user_sub}"}, "SK": {"S": sk}},
                             ConsistentRead=True, **projection).get("Item")
    except (ClientError, BotoCoreError) as exc:
        logger.error(json.dumps({"event": event, "request_id": request_id, "aws_code": _aws_code(exc)}))
        raise _LookupFailed(_aws_code(exc)) from None


def _lookup_failed_response(failed: _LookupFailed) -> dict:
    return _http_response(500, {"ok": False, "error": "lookup_failed", "message": failed.aws_code})


def _http_response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "content-type": "application/json",
            "cache-control": "no-store",
        },
        "body": json.dumps(body),
    }


def lambda_handler(event, context):
    """GET /generations/{id} - JWT-gated, scoped to the caller's own jobs."""
    started = time.time()

    rc = event.get("requestContext") or {}
    if not isinstance(rc.get("http"), dict):
        return _http_response(401, {"ok": False, "error": "unauthenticated",
                                      "message": "status endpoint requires HTTP API + JWT context"})

    claims = (rc.get("authorizer") or {}).get("jwt", {}).get("claims", {})
    user_sub = (claims.get("sub") or "").strip()
    if not user_sub:
        return _http_response(401, {"ok": False, "error": "unauthenticated",
                                      "message": "no verified sub claim on request"})

    rid = rc.get("requestId")
    request_id = rid if isinstance(rid, str) and _REQUEST_ID.fullmatch(rid) else "unavailable"

    path_params = event.get("pathParameters") or {}
    job_id = path_params.get("id")

    # Defensive: reject anything that isn't a ULID before hitting DDB.
    if not isinstance(job_id, str) or not _ULID_RE.fullmatch(job_id):
        return _not_found_response()

    # --- 1) Read the GEN# row -------------------------------------------------
    # Strong read (in _read) - the client is polling for a state change, weak
    # consistency would extend tail latency in the "just flipped to complete" window.
    try:
        job_item = _read(AUDIT_TABLE_NAME, user_sub, f"GEN#{job_id}", "status_audit_get_failed", request_id)
    except _LookupFailed as failed:
        return _lookup_failed_response(failed)

    if not job_item:
        # Either the job doesn't exist OR it exists for a different user_sub.
        # Same response either way - we don't confirm/deny existence.
        return _not_found_response()

    status = (job_item.get("status") or {}).get("S", "pending")
    response = {
        "ok": True,
        "job_id": job_id,
        "status": status,
        "started_at": (job_item.get("started_at") or {}).get("S"),
        "draft": (job_item.get("draft") or {}).get("BOOL", True),
        "model_version": (job_item.get("model_version") or {}).get("S"),
        "input_sha256": (job_item.get("input_sha256") or {}).get("S"),
        "parse_ok": (job_item.get("parse_ok") or {}).get("BOOL"),
    }

    result = None
    if status == "complete":
        # HTTP API payload 2.0 supplies both forms. Accept exactly one literal
        # opt-in, never a duplicate, an extra switch or a header from an old tab.
        include_drafts = (event.get("rawQueryString") == f"include={OUTPUTS_LABEL}"
                          and event.get("queryStringParameters") == {"include": OUTPUTS_LABEL})
        try:
            result = _read_result(user_sub, job_id, request_id, include_drafts=include_drafts)
        except _LookupFailed as failed:
            # The read failed: that is not "the drafts have expired" (addition B, 11 Dec 2026).
            return _lookup_failed_response(failed)
        if result is None:
            # The audit row says complete but the results row is gone (TTL
            # expired) or never written. Surface this as a distinct state so
            # the UI can render "this draft has expired - please regenerate".
            response["status"] = "expired"
            response["error"] = "outputs_unavailable"
        elif include_drafts:
            response["outputs"] = {field: (result.get(field) or {}).get("S", "") for field in _OUTPUT_FIELDS}
            # Never reviewed text, even when draft is false: say so beside it.
            response["outputs_label"] = OUTPUTS_LABEL
        response["review_path"] = f"/generations/{job_id}/review"
        response["output_sha256"] = _output_hashes(job_item)
        response["completed_at"] = (job_item.get("completed_at") or {}).get("S")

    elif status == "failed":
        response["error_code"] = (job_item.get("error_code") or {}).get("S")
        # error_message stays an AWS error code or our own short string -
        # never the model output, never the notes (PHI-free guarantee).
        response["error_message"] = (job_item.get("error_message") or {}).get("S")
        response["failed_at"] = (job_item.get("failed_at") or {}).get("S")

    resp = _http_response(200, response)
    # Checked again once the response is built, as the review endpoint does
    # (review_app._view_response): a response built across the expiry is
    # `expired` and carries no outputs (Codex round 1 on PR #34, finding 4).
    if result is not None and _expired(result):
        response.pop("outputs", None)
        response.pop("outputs_label", None)
        response["status"] = "expired"
        response["error"] = "outputs_unavailable"
        resp = _http_response(200, response)

    logger.info(json.dumps({
        "event": "status_check",
        "job_id": job_id,
        "user_sub": user_sub,
        "status": status,
        "latency_ms": int((time.time() - started) * 1000),
    }))
    return resp


def _read_result(user_sub: str, job_id: str, request_id: str, *, include_drafts: bool):
    """Check availability under the caller's key. A normal poll fetches only ttl.

    Neither projection includes review_json, templates or step data. Failed reads
    raise _LookupFailed, distinct from an absent or expired result.
    """
    fields = ("ttl", *_OUTPUT_FIELDS) if include_drafts else ("ttl",)
    item = _read(RESULTS_TABLE_NAME, user_sub, f"RES#{job_id}", "status_results_get_failed", request_id,
                 fields=fields)
    if not item:
        return None
    # An expired row is treated as gone. DynamoDB TTL deletion is best-effort -
    # AWS: expired items are deleted "within a few days of their expiration
    # time" - so without this check a draft stayed retrievable for days after
    # its 24-hour window. That window is a stated control (HAZ-19, the privacy
    # notice), so it is enforced here rather than left to the platform. The
    # handler checks again once its response is built.
    return None if _expired(item) else item


def _expired(item: dict) -> bool:
    """No ttl, a ttl that is not a non-negative integer of type N, or a ttl that has passed."""
    ttl = item.get("ttl")
    raw = ttl.get("N") if isinstance(ttl, dict) else None
    return not isinstance(raw, str) or not _TTL_RE.fullmatch(raw) or int(raw) <= int(time.time())


def _output_hashes(job_item: dict):
    """Pull the per-output hash map off the GEN# row. DynamoDB serialises map
    attributes as {'M': {key: {'S': hash}, ...}}."""
    raw = (job_item.get("output_sha256") or {}).get("M") or {}
    return {k: (v or {}).get("S", "") for k, v in raw.items()}


def _not_found_response():
    """One fixed 404 for a malformed id, an unknown job AND the cross-user case. It does
    not echo the id: nothing has shown that value to be the caller's own generation."""
    return _http_response(404, dict(NOT_FOUND_BODY))
