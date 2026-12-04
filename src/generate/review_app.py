"""AI Discharge Summary Assistant - the review Lambda (W10; ADR-013; feature branch only).

Backs two routes on the HTTP API, both behind the Cognito JWT authoriser:

    GET  /generations/{id}/review   the review view of one generation
    POST /generations/{id}/review   record ONE decision on ONE gated unit

It is packaged from src/generate/ (it calls the pipeline's rendering code) but is its own
function with its own role: no Bedrock grant, no TraceTable grant, no PutItem. It never
receives the notes.

THE FIVE GATED UNITS (ADR-009 (c)): reconcile_medications and select_safety_net (the two
step units, shown inline in PART A), then part_a, part_b and part_c.

A DECISION is accept, edit or reject. The server decides what is recorded:
accepted_unchanged when the final content equals the generated content, edited when it
does not, rejected otherwise. Each decision writes one REV# item to the audit table
(review_record.py) — created by UpdateItem with attribute_not_exists(PK), so an existing
item is never changed — and updates this generation's review state on its RES# item, in
ONE transaction. `rev_changed` is computed here; nothing in the request is copied into the
audit table except the unit name and the generation id (both checked against fixed sets).

ORDER AND RESET. A document can be decided only when both step units have a current
decision that is not a rejection. A step unit can be decided again until the generation
is finalised. An edit to a step unit re-renders PART A, B and C by code
(review_render.py); every document whose text changed loses its decision and its final
text. A decision is current only while the hash it was bound to is still the hash of the
content.

THE FLIP. The transaction that records the last document decision — all three documents
decided, at least one not rejected — also sets draft = false and reviewed_at on the GEN#
row. After it every POST is refused (`finalised`): a correction then needs a new
generation.

OWNER. The key of every read and write is built from the JWT `sub`: PK = USER#<sub>.
Another user's generation is not found (404, the status endpoint's body). IAM cannot
express this for a Lambda role; the schema and this code do.

EXPIRY. The RES# item is read with its `ttl`: missing, not an integer or past -> 410, on
GET and POST alike (unlike the status endpoint, a row with no ttl is refused). The RES#
update is conditioned on attribute_exists(PK) — UpdateItem is an upsert, and without it
a write to a deleted row would create an item with no ttl. No write names `ttl`, in an
update or a condition, so it can stay off the role's whitelist and IAM stops this role
extending a draft's life (CSO ruling 1, 4 Dec 2026). The cost: a write can land on a row
that expired between the read and the write. That row keeps its ttl, is refused on every
later read and is deleted by DynamoDB TTL.

Logs carry ids, fixed codes and counts only: never text, never the reviewer's sub.

Fixed error codes: unauthenticated, method_not_allowed, not_found, not_complete,
outputs_unavailable, not_reviewable, rerender_mismatch, bad_request, payload_too_large,
stale, finalised, unit_order, review_limit, marks_unresolved, edit_invalid,
clinician_note_in_part_c, advice_not_readable, render_failed, placeholder_unfilled,
pinned_line_missing, block_not_found, review_state_too_large, review_record_exists,
review_record_invalid, lookup_failed, review_write_failed.
"""

import json
import logging
import os
import re
import time
from datetime import datetime, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

import review_record as REC
import review_render as RR

REGION = os.environ.get("AWS_REGION", "eu-west-2")
AUDIT_TABLE_NAME = os.environ["AUDIT_TABLE_NAME"]
RESULTS_TABLE_NAME = os.environ["RESULTS_TABLE_NAME"]

MAX_BODY_BYTES = 200_000
MAX_STATE_BYTES = 150_000        # review_json; the RES# item's own limit is DynamoDB's 400 KB
STATE_VERSION = 1
ACTIONS_IN = ("accept", "edit", "reject")
UNPROCESSABLE = ("edit_invalid", "clinician_note_in_part_c", "advice_not_readable", "render_failed",
                 "placeholder_unfilled", "pinned_line_missing", "block_not_found")

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_ddb = boto3.client("dynamodb", region_name=REGION)

_ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_HEX64 = re.compile(r"[0-9a-f]{64}")


class Refuse(Exception):
    def __init__(self, status: int, code: str, detail: dict | None = None):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail


def _http(status: int, body: dict) -> dict:
    return {"statusCode": status,
            "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body, ensure_ascii=False)}


def _not_found(job_id: str) -> dict:
    """The status endpoint's 404, word for word: unknown and another user's are one answer."""
    return _http(404, {"ok": False, "error": "not_found", "job_id": job_id,
                       "message": "no such generation for this user"})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aws_code(exc) -> str:
    if isinstance(exc, ClientError):
        return exc.response.get("Error", {}).get("Code", "Unknown")
    return type(exc).__name__


def _get_item(table: str, sub: str, sk: str):
    try:
        return _ddb.get_item(TableName=table, Key={"PK": {"S": f"USER#{sub}"}, "SK": {"S": sk}},
                             ConsistentRead=True).get("Item")
    except (ClientError, BotoCoreError) as exc:
        logger.error(json.dumps({"event": "review_lookup_failed", "aws_code": _aws_code(exc)}))
        raise Refuse(500, "lookup_failed") from None


def _empty_review() -> dict:
    return {"v": STATE_VERSION, "recon": None, "advice": None, "seqs": {}, "units": {}, "finals": {},
            "finalised_at": None}


class State:
    """One generation as the gate sees it now: generated and current content, the current
    render, a hash per unit, and the decisions still bound to those hashes."""

    def __init__(self, job_id: str, res: dict, gen: dict, now: int):
        self.job_id = job_id
        ttl = (res.get("ttl") or {}).get("N")
        try:
            self.ttl = int(ttl)
        except (TypeError, ValueError):
            raise Refuse(410, "outputs_unavailable") from None      # no ttl, or not an integer
        if self.ttl <= now:
            raise Refuse(410, "outputs_unavailable")
        try:
            self.units = json.loads(res["units_json"]["S"])
            templates = json.loads(res["templates_json"]["S"])
            item_hashes = json.loads(res["output_sha256_json"]["S"])
            self.generated_on = res["generated_on"]["S"]
            docs = {d: res[RR.DOC_ATTRIBUTE[d]]["S"] for d in RR.DOCS}
            self.review_rev = int(res["review_rev"]["N"]) if "review_rev" in res else 0
            self.review = json.loads(res["review_json"]["S"]) if "review_json" in res else _empty_review()
            if self.review.get("v") != STATE_VERSION:
                raise ValueError("state version")
            self.gen_5a = RR.generated_5a(self.units["reconciliation"])
            self.gen_advice = RR.generated_advice(self.units["safety_net"])
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Refuse(409, "not_reviewable") from None
        self.completed_at = (res.get("completed_at") or {}).get("S")
        self.draft = (gen.get("draft") or {}).get("BOOL", True)
        try:
            self.gen_render = RR.generated(docs, item_hashes, self.units, templates, self.generated_on)
            self.inputs, self.step7 = RR.inputs_from(self.units, templates, self.generated_on)
        except RR.ReviewError as exc:
            raise Refuse(409, exc.code) from None
        self.gen_hash = {RR.UNIT_5A: RR.sha256_json(self.gen_5a),
                         RR.UNIT_5B: RR.sha256_json(RR.content_5b(self.units["safety_net"]))}
        try:
            self.set_edits(self.review["recon"], self.review["advice"])
        except (RR.ReviewError, KeyError, TypeError):
            raise Refuse(409, "not_reviewable") from None
        # A decision whose bound hash is no longer the content's hash is not a decision.
        self.review["units"] = {u: d for u, d in self.review["units"].items()
                                if u in RR.UNITS and d.get("bound") == self.hash[u]}
        self.review["finals"] = {d: t for d, t in self.review["finals"].items()
                                 if d in self.review["units"]}

    def set_edits(self, recon, advice) -> None:
        """Take a (possibly new) pair of step edits as current and re-render from them."""
        self.cur_5a = recon if recon is not None else self.gen_5a
        self.cur_advice = advice if advice is not None else self.gen_advice
        sn = RR.safety_net_for_render(self.units["safety_net"], advice)
        if recon is None and advice is None:
            self.render = self.gen_render
        else:
            inputs = dict(self.inputs, safety_net=sn,
                          reconciliation=RR.recon_for_render(self.units["reconciliation"], self.cur_5a))
            self.render = RR.render(inputs, self.step7)
        self.hash = {RR.UNIT_5A: RR.sha256_json(self.cur_5a), RR.UNIT_5B: RR.sha256_json(RR.content_5b(sn))}
        self.hash.update({d: RR.sha256_text(self.render[d]) for d in RR.DOCS})

    @property
    def finalised(self) -> bool:
        return bool(self.review.get("finalised_at")) or not self.draft

    def steps_decided(self) -> bool:
        return all(self.review["units"].get(u, {}).get("action") in (REC.ACCEPTED, REC.EDITED)
                   for u in RR.STEP_UNITS)

    def view(self) -> dict:
        decisions = self.review["units"]

        def state(u):
            d = decisions.get(u)
            return {"action": d["action"], "seq": d["seq"]} if d else None

        by_id = {e["entry_id"]: e for e in self.units["reconciliation"]["reconciliation"]}
        entries = []
        for e in self.cur_5a["entries"]:
            src = by_id.get(e["entry_id"]) or {}
            entries.append(dict(
                e,
                cites=[{"role": role, "lines": c.get("lines"), "quote": c.get("quote")}
                       for role, key in (("dh", "dh_cites"), ("discharge", "discharge_cites"))
                       for c in src.get(key) or []],
                failsafe_reasons=(src.get("failsafe") or {}).get("reasons") or [],
                checks=src.get("checks") or []))
        sn = self.units["safety_net"]
        released = self.finalised
        documents = {}
        for d in RR.DOCS:
            dec = decisions.get(d)
            documents[d] = {
                "sha256": self.hash[d], "state": state(d), "text": self.render[d],
                "final_text": self.review["finals"].get(d),
                # The gate's answer for this document: only after the flip, never if rejected.
                "can_release": bool(released and dec and dec["action"] != REC.REJECTED),
            }
        documents["part_a"]["blocks"] = self.render["blocks"]
        documents["part_c"]["banner"] = self.render["banner"]
        return {
            "ok": True, "job_id": self.job_id, "review_rev": self.review_rev,
            "finalised_at": self.review.get("finalised_at"), "finalised": released,
            "expires_at": self.ttl, "generated_on": self.generated_on, "completed_at": self.completed_at,
            "documents_open": self.steps_decided() and not released,
            "units": {
                RR.UNIT_5A: {"sha256": self.hash[RR.UNIT_5A], "state": state(RR.UNIT_5A),
                             "edited": self.review["recon"] is not None,
                             "discharge_status": self.cur_5a["discharge_status"],
                             "reconciliation_check": self.units["reconciliation"].get("reconciliation_check"),
                             "entries": entries, "unresolved": RR.unresolved(self.cur_5a)},
                RR.UNIT_5B: {"sha256": self.hash[RR.UNIT_5B], "state": state(RR.UNIT_5B),
                             "edited": self.review["advice"] is not None,
                             "route": sn.get("route"), "audience": sn.get("audience"),
                             "pinned_line": sn.get("pinned_line"), "advice_text": self.cur_advice},
                **documents,
            },
            "warnings": self.render["warnings"],
        }


def _load(sub: str, job_id: str) -> State:
    gen = _get_item(AUDIT_TABLE_NAME, sub, f"GEN#{job_id}")
    if not gen:
        raise Refuse(404, "not_found")
    if (gen.get("status") or {}).get("S") != "complete":
        raise Refuse(409, "not_complete")
    res = _get_item(RESULTS_TABLE_NAME, sub, f"RES#{job_id}")
    if not res:
        raise Refuse(410, "outputs_unavailable")
    return State(job_id, res, gen, int(time.time()))


# --- one decision ---------------------------------------------------------------------------

def _parse_body(event) -> dict:
    raw = event.get("body")
    if isinstance(raw, str):
        if len(raw.encode("utf-8")) > MAX_BODY_BYTES:
            raise Refuse(413, "payload_too_large")
        try:
            raw = json.loads(raw) if raw else {}
        except ValueError:
            raise Refuse(400, "bad_request") from None
    if not isinstance(raw, dict) or not set(raw) <= {"unit", "action", "review_rev", "base_sha256", "edit"}:
        raise Refuse(400, "bad_request")
    rev, base = raw.get("review_rev"), raw.get("base_sha256")
    if (raw.get("unit") not in RR.UNITS or raw.get("action") not in ACTIONS_IN
            or not isinstance(rev, int) or isinstance(rev, bool)
            or not isinstance(base, str) or not _HEX64.fullmatch(base)
            or (raw["action"] == "edit") != ("edit" in raw)):
        raise Refuse(400, "bad_request")
    return raw


def _decide_step(st: State, unit: str, action: str, edit) -> dict:
    """Returns {action, generated_sha256, final_sha256, changed}; applies the decision to
    st (content, render, hashes) and resets every document whose text changed."""
    before = {d: st.hash[d] for d in RR.DOCS}
    recon, advice = st.review["recon"], st.review["advice"]
    if unit == RR.UNIT_5A:
        if action == "edit":
            content = RR.apply_5a_edit(st.gen_5a, edit)
            recon = None if RR.sha256_json(content) == st.gen_hash[unit] else content
        elif action == "accept" and RR.unresolved(st.cur_5a):
            raise RR.ReviewError("marks_unresolved", {"entries": RR.unresolved(st.cur_5a)})
    elif action == "edit":
        if not isinstance(edit, dict) or set(edit) != {"advice"}:
            raise RR.ReviewError("edit_invalid", {"field": "edit"})
        text = RR.clean_advice(edit["advice"])
        advice = None if text == st.gen_advice else text
    if action == "edit":
        st.set_edits(recon, advice)                     # re-render; raises on an unusable edit
        st.review["recon"], st.review["advice"] = recon, advice
    if action == "reject":
        recorded, final, changed = REC.REJECTED, None, {"kind": _kind(unit), "rejected": True}
    else:
        final = st.hash[unit]
        recorded = REC.ACCEPTED if final == st.gen_hash[unit] else REC.EDITED
        changed = (RR.changed_5a(st.gen_5a, st.cur_5a) if unit == RR.UNIT_5A
                   else RR.changed_5b(st.gen_advice, st.cur_advice))
    for d in RR.DOCS:                                   # HAZ-04 control 5: a changed document resets
        if st.hash[d] != before[d]:
            st.review["units"].pop(d, None)
            st.review["finals"].pop(d, None)
    return {"action": recorded, "generated_sha256": st.gen_hash[unit], "final_sha256": final,
            "changed": changed, "bound": st.hash[unit]}


def _kind(unit: str) -> str:
    return {RR.UNIT_5A: "reconciliation", RR.UNIT_5B: "safety_net"}.get(unit, "document")


def _decide_document(st: State, doc: str, action: str, edit) -> dict:
    if not st.steps_decided():
        raise Refuse(409, "unit_order")
    generated_sha = st.hash[doc]
    if action == "reject":
        st.review["finals"].pop(doc, None)
        return {"action": REC.REJECTED, "generated_sha256": generated_sha, "final_sha256": None,
                "changed": {"kind": "document", "rejected": True}, "bound": generated_sha}
    text = None
    if action == "edit":
        if not isinstance(edit, dict) or set(edit) != {"text"}:
            raise RR.ReviewError("edit_invalid", {"field": "edit"})
        text = edit["text"]
        if not isinstance(text, str):       # None would read as "accepted as rendered" below
            raise RR.ReviewError("edit_invalid", {"field": "text"})
    final = RR.final_document(doc, st.render, text)
    body = RR.generated_body(doc, st.render)
    st.review["finals"][doc] = final
    return {"action": REC.ACCEPTED if final == body else REC.EDITED,
            "generated_sha256": generated_sha, "final_sha256": RR.sha256_text(final),
            "changed": RR.changed_document(doc, body, final), "bound": generated_sha}


def _post(sub: str, job_id: str, event) -> dict:
    body = _parse_body(event)
    st = _load(sub, job_id)
    unit, action = body["unit"], body["action"]
    if st.finalised:
        raise Refuse(409, "finalised")
    if body["review_rev"] != st.review_rev or body["base_sha256"] != st.hash[unit]:
        raise Refuse(409, "stale")
    seq = st.review["seqs"].get(unit, 0) + 1
    if seq > REC.MAX_SEQ:
        raise Refuse(409, "review_limit")
    try:
        decision = (_decide_step(st, unit, action, body.get("edit")) if unit in RR.STEP_UNITS
                    else _decide_document(st, unit, action, body.get("edit")))
    except RR.ReviewError as exc:
        raise Refuse(422 if exc.code in UNPROCESSABLE else 409, exc.code, exc.detail) from None

    now_iso = _now_iso()
    st.review["seqs"][unit] = seq
    st.review["units"][unit] = {"seq": seq, "action": decision["action"], "bound": decision["bound"]}
    docs = [st.review["units"].get(d) for d in RR.DOCS]
    flip = (st.steps_decided() and all(docs) and any(d["action"] != REC.REJECTED for d in docs))
    if flip:
        st.review["finalised_at"] = now_iso

    sk = REC.sort_key(job_id, unit, seq)
    attrs = REC.build(generation_id=job_id, unit=unit, seq=seq, action=decision["action"],
                      generated_sha256=decision["generated_sha256"], final_sha256=decision["final_sha256"],
                      changed=decision["changed"], reviewer_sub=sub, at=now_iso)
    try:
        REC.check_clean(sk, attrs)
    except REC.RecordInvalid:
        raise Refuse(500, "review_record_invalid") from None
    state_json = json.dumps(st.review, ensure_ascii=False, separators=(",", ":"))
    if len(state_json.encode("utf-8")) > MAX_STATE_BYTES:
        raise Refuse(413, "review_state_too_large")

    _write(sub, job_id, sk, attrs, state_json, st.review_rev, now_iso if flip else None)
    st.review_rev += 1
    if flip:
        st.draft = False
    logger.info(json.dumps({"event": "review_recorded", "job_id": job_id, "unit": unit,
                            "action": decision["action"], "seq": seq, "finalised": flip}))
    return _http(201, st.view())


def _write(sub: str, job_id: str, sk: str, attrs: dict, state_json: str, review_rev: int,
           flip_at: str | None) -> None:
    """One transaction: the REV# item (created, never changed), the review state on RES#
    (only on an existing item at the revision that was read; `ttl` was checked when the
    row was read and is never named here), and — for the last document decision — the
    draft -> reviewed flip on GEN#."""
    pk = {"S": f"USER#{sub}"}
    names = sorted(attrs)
    rev_lock = "attribute_not_exists(review_rev)" if review_rev == 0 else "review_rev = :expected"
    res_values = {":j": {"S": state_json}, ":n": {"N": str(review_rev + 1)}}
    if review_rev:
        res_values[":expected"] = {"N": str(review_rev)}
    ops = [
        {"Update": {
            "TableName": AUDIT_TABLE_NAME, "Key": {"PK": pk, "SK": {"S": sk}},
            "UpdateExpression": "SET " + ", ".join(f"{n} = :{n}" for n in names),
            "ConditionExpression": "attribute_not_exists(PK)",
            "ExpressionAttributeValues": {f":{n}": attrs[n] for n in names}}},
        {"Update": {
            "TableName": RESULTS_TABLE_NAME, "Key": {"PK": pk, "SK": {"S": f"RES#{job_id}"}},
            "UpdateExpression": "SET review_json = :j, review_rev = :n",
            "ConditionExpression": f"attribute_exists(PK) AND {rev_lock}",
            "ExpressionAttributeValues": res_values}},
    ]
    if flip_at:
        ops.append({"Update": {
            "TableName": AUDIT_TABLE_NAME, "Key": {"PK": pk, "SK": {"S": f"GEN#{job_id}"}},
            "UpdateExpression": "SET draft = :false, reviewed_at = :at",
            "ConditionExpression": "attribute_exists(PK) AND draft = :true",
            "ExpressionAttributeValues": {":false": {"BOOL": False}, ":true": {"BOOL": True},
                                          ":at": {"S": flip_at}}}})
    try:
        _ddb.transact_write_items(TransactItems=ops)
    except ClientError as exc:
        code = _aws_code(exc)
        if code == "TransactionCanceledException":
            reasons = [r.get("Code") for r in exc.response.get("CancellationReasons") or []]
            if reasons[:1] == ["ConditionalCheckFailed"]:
                raise Refuse(409, "review_record_exists") from None    # write-once: nothing changed
            raise Refuse(409, "stale") from None
        logger.error(json.dumps({"event": "review_write_failed", "job_id": job_id, "aws_code": code}))
        raise Refuse(500, "review_write_failed") from None
    except BotoCoreError as exc:
        logger.error(json.dumps({"event": "review_write_failed", "job_id": job_id,
                                 "aws_code": _aws_code(exc)}))
        raise Refuse(500, "review_write_failed") from None


# --- handler ------------------------------------------------------------------------------

def lambda_handler(event, context):
    started = time.time()
    rc = (event or {}).get("requestContext") or {}
    http = rc.get("http")
    if not isinstance(http, dict):
        return _http(401, {"ok": False, "error": "unauthenticated"})
    claims = (rc.get("authorizer") or {}).get("jwt", {}).get("claims", {})
    sub = (claims.get("sub") or "").strip()
    if not sub:
        return _http(401, {"ok": False, "error": "unauthenticated"})
    job_id = ((event.get("pathParameters") or {}).get("id") or "").strip()
    if not _ULID_RE.match(job_id):
        return _not_found(job_id)
    method = http.get("method")
    try:
        if method == "GET":
            response = _http(200, _load(sub, job_id).view())
        elif method == "POST":
            response = _post(sub, job_id, event)
        else:
            response = _http(405, {"ok": False, "error": "method_not_allowed"})
    except Refuse as r:
        logger.info(json.dumps({"event": "review_refused", "job_id": job_id, "method": method,
                                "code": r.code, "latency_ms": int((time.time() - started) * 1000)}))
        if r.status == 404:
            return _not_found(job_id)
        body = {"ok": False, "error": r.code}
        if r.detail:
            body["detail"] = r.detail
        return _http(r.status, body)
    logger.info(json.dumps({"event": "review_request", "job_id": job_id, "method": method,
                            "status": response["statusCode"],
                            "latency_ms": int((time.time() - started) * 1000)}))
    return response
