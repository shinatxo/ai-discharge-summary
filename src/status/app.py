"""
AI Discharge Summary Assistant - status Lambda (Phase 2, slice 4b).

Backs `GET /generations/{job_id}` on the HTTP API. The client polls this after
receiving 202 from the dispatcher, until status flips to `complete` (returns
the outputs) or `failed` (returns an error_code; never PHI).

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
  - `outputs` are the GENERATED drafts, always. After a review the row's `draft` is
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
"""

import json
import logging
import os
import re
import time

import boto3
from botocore.exceptions import ClientError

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
_ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")

# What `outputs` are, whatever the row's `draft` flag says (ADR-013; Codex round 1,
# finding 4). The same word the review view uses for a document's `text`.
OUTPUTS_LABEL = "unreviewed_generated_draft"
NOT_FOUND_BODY = {"ok": False, "error": "not_found", "message": "no such generation for this user"}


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

    path_params = event.get("pathParameters") or {}
    job_id = path_params.get("id")

    # Defensive: reject anything that isn't a ULID before hitting DDB.
    if not isinstance(job_id, str) or not _ULID_RE.match(job_id):
        return _not_found_response()

    # --- 1) Read the GEN# row -------------------------------------------------
    try:
        job_resp = _ddb.get_item(
            TableName=AUDIT_TABLE_NAME,
            Key={"PK": {"S": f"USER#{user_sub}"},
                 "SK": {"S": f"GEN#{job_id}"}},
            # Strong read - the client is polling for a state change, weak
            # consistency would extend tail latency in the "just flipped to
            # complete" window.
            ConsistentRead=True,
        )
    except ClientError as exc:
        logger.error("status_audit_get_failed: %s", exc.response.get("Error", {}))
        return _http_response(500, {"ok": False, "error": "lookup_failed",
                                      "message": exc.response.get("Error", {}).get("Code", "Unknown")})

    job_item = job_resp.get("Item")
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

    if status == "complete":
        # Pull outputs from the transient ResultsTable. The outputs are NOT in
        # the audit table by design (ADR-002 keeps audit hash-only); they live
        # in a TTL'd delivery buffer.
        outputs = _read_outputs(user_sub, job_id)
        if outputs is None:
            # The audit row says complete but the results row is gone (TTL
            # expired) or never written. Surface this as a distinct state so
            # the UI can render "this draft has expired - please regenerate".
            response["status"] = "expired"
            response["error"] = "outputs_unavailable"
        else:
            response["outputs"] = outputs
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

    logger.info(json.dumps({
        "event": "status_check",
        "job_id": job_id,
        "user_sub": user_sub,
        "status": status,
        "latency_ms": int((time.time() - started) * 1000),
    }))
    return _http_response(200, response)


def _read_outputs(user_sub: str, job_id: str):
    """Fetch the three outputs from the transient ResultsTable.

    Returns the {summary, gp_letter, patient} dict, or None if the row is
    missing (e.g. TTL has cleaned it up after 24h).
    """
    try:
        resp = _ddb.get_item(
            TableName=RESULTS_TABLE_NAME,
            Key={"PK": {"S": f"USER#{user_sub}"},
                 "SK": {"S": f"RES#{job_id}"}},
            ConsistentRead=True,
        )
    except ClientError as exc:
        logger.error("status_results_get_failed: %s", exc.response.get("Error", {}))
        return None
    item = resp.get("Item")
    if not item:
        return None
    # An expired row is treated as gone. DynamoDB TTL deletion is best-effort -
    # AWS: expired items are deleted "within a few days of their expiration
    # time" - so without this check a draft stayed retrievable for days after
    # its 24-hour window. That window is a stated control (HAZ-19, the privacy
    # notice), so it is enforced here rather than left to the platform.
    # Fails closed: a ttl that is present but not an integer is treated as
    # expired. A row with no ttl at all is served - the worker always writes
    # one as type N (src/generate/app.py), so that case is legacy data only.
    ttl_raw = (item.get("ttl") or {}).get("N")
    if ttl_raw is not None:
        try:
            if int(ttl_raw) <= int(time.time()):
                return None
        except ValueError:
            return None
    return {
        "summary":   (item.get("summary")   or {}).get("S", ""),
        "gp_letter": (item.get("gp_letter") or {}).get("S", ""),
        "patient":   (item.get("patient")   or {}).get("S", ""),
    }


def _output_hashes(job_item: dict):
    """Pull the per-output hash map off the GEN# row. DynamoDB serialises map
    attributes as {'M': {key: {'S': hash}, ...}}."""
    raw = (job_item.get("output_sha256") or {}).get("M") or {}
    return {k: (v or {}).get("S", "") for k, v in raw.items()}


def _not_found_response():
    """One fixed 404 for a malformed id, an unknown job AND the cross-user case. It does
    not echo the id: nothing has shown that value to be the caller's own generation."""
    return _http_response(404, dict(NOT_FOUND_BODY))
