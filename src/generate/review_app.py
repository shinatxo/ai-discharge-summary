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
content. A document the clinician EDITED is bound to more: to the content of both step
units as they stood when it was decided. Its final text was typed against them, and the
server cannot tell whether a later step change left it right, so any change to either
step unit drops it (State.is_current; Codex round 1, finding 1).
An accepted GP letter and approved nonempty advice also depend on the medicines
they were checked against, even when the rendered text stays identical.

THE FLIP. The transaction that records the last document decision — all three documents
decided, at least one not rejected — also sets draft = false and reviewed_at on the GEN#
row. After it every POST is refused (`finalised`): a correction then needs a new
generation.

OWNER. The key of every read and write is built from the JWT `sub`: PK = USER#<sub>.
Another user's generation is not found (404, the status endpoint's body). IAM cannot
express this for a Lambda role; the schema and this code do.

CALLER INPUT IN A REFUSAL. Until a generation has been read under the caller's own key,
the id in the path is just text the caller typed: it could be a name. So the 404 body is
one fixed object that does not echo it, and a log line carries the API request id, never
the path value. Only after the GEN# row is found does a log line name the job id.
The id is checked with `fullmatch` (`match` with a `$` passes a final newline), so a
malformed id takes that 404 before any read.

THE VERSION CHECK (TI-W10-69, decisions 68 and 77; ADR-013, "The version check"). The screen and
this function agree on one whole number, CONTRACT, for everything between them: what the view, a
request and a refusal hold and mean. Every view carries it. A request carries it as one exact
query, `?contract=<CONTRACT>`. Anything else (none, another number, two, another spelling, any
other parameter) is 400 `contract_mismatch`: nothing is read, nothing is recorded, and what was
sent is not repeated in the answer or a log line. That refusal is the one thing here that no
number may change: a screen has to recognise it whatever number this function is at.
A decision holds the number in its body too, as `contract`: this function's own, as a whole number,
or the body is 400 `bad_request`, as one with an unknown key is. (A body over MAX_BODY_BYTES, the
number included, is 413 before that.) Here the query has already been asked. The body's number is for
a function from before the check, put back while a review is open: that one looks at no query, but it
takes no body with a key it does not know, so it records nothing that this version's screen sends.

PRECEDENCE. The sign-in (401). Then the number (400 `contract_mismatch`), before the id in the
path is looked at: a malformed id, an unknown one, another user's and the caller's own get the
same bytes. Then the id (404), the method (405), the body and the number in it (400 or 413), and
the tables last.
A request behind the stored revision is `stale` whatever else is true (an
identical retry is behind it); then `finalised`; then a hash that is behind is `stale`.
A cancelled transaction is read reason by reason, by position (REV#, RES#, GEN#), from
ONE table (_CANCELLED): every combination of reasons has exactly one answer. A validation
error on REV# or GEN# -> review_write_failed; on RES# alone, the item is too large -> 413;
the RES# condition or a conflict -> stale; the REV# item existing and NOTHING else ->
review_record_exists; the flip refused and nothing else -> finalised. A reason without an
explicit known code, the wrong number of reasons and every other combination is
review_write_failed, never `stale`.

EXPIRY. The RES# item is read with its `ttl`: missing, not an integer or past -> 410, on
GET and POST alike. The deadline is checked again after serialising a successful view,
including after a transaction. An expired response never carries the documents. The RES#
update is conditioned on attribute_exists(PK) — UpdateItem is an upsert, and without it
a write to a deleted row would create an item with no ttl. No write names `ttl`, in an
update or a condition, so it can stay off the role's whitelist and IAM stops this role
extending a draft's life (CSO ruling 1, 4 Dec 2026). The cost: a write can land on a row
that expired between the read and the write. That row keeps its ttl, is refused on every
later read and is deleted by DynamoDB TTL.

Logs carry ids, fixed codes and counts only: never text, never the reviewer's sub.

ADVICE SHOWN. The view records the advice in one field (`advice_text`) and prints it in
PART A, B and C. Every view must show, in each document, exactly the advice it records
(review_render.advice_shown): the draft's quotes or the clinician's lines, and the pinned
line alone exactly when there is no advice. Otherwise the view is refused: the draft's own
5b -> 409 `advice_not_readable`; a stored 5b edit, on load -> 409 `not_reviewable`; at an
edit -> 422 `render_failed`.

STORED DECISIONS. A decision is stored with the hashes of what it was made on. Those bind
it to the content; they do not show that the rules in force still allow it. So on every
load, before anything stored is used, it is held to the rules exactly as a fresh request
would be: the stored 5a edit (review_render.stored_5a), the stored advice (a string or
null; stored_advice), and each decision that is still current — its recorded action, and
for a document its final text (State.hold_retained). A stored final text is judged BY THE
PATH THAT MADE IT (review_render.stored_final): an accepted document holds the rendered
text, which may hold what no typed edit may; an edit is stored with the one final newline
the server adds. So the load accepts everything this function stores. A final text is
stored only under a document that has a decision, in the shape this function stores one
(State.hold_final_keys; a decision that is well formed and out of date is dropped with its
text, as before). One that
fails closes the review: 409 `not_reviewable`, on GET and POST alike, before and after the
flip. A finalised review whose stored text fails is closed too: no view is served, so no
final text and no `can_release` reach the SPA, and nothing can be copied or downloaded
from it. The clinician starts a new generation.
What is read back is what this function can store (Codex re-check 3 on PR #24, P2): the
sequence counters are whole numbers from 1 to 99 under a unit's key (State.hold_counters);
a decision that is kept, or that a final text is stored under, has exactly the fields this
function stores, and its number is its unit's counter (State.as_stored). A decision
numbered 100 closes the review. The same class, by the author's rulings of about 15:55:
the stored state has exactly its seven keys; `finalised_at` is null or the time the flip
writes, and then the flip's conditions hold of what is stored (State.hold_finalised); and a
stored 5a edit or stored advice is never the draft itself, which is stored as null.
After Codex re-check 4 (the ruling of about 17:15) the stored state AS A WHOLE is held to
the invariants the write paths keep: the version is the whole number 1; the state and its
revision are stored together; the counters add up to the revision; a document's counter
means both step units' counters; a stored edit means its unit's counter; `finalised_at` is
not null exactly when all five units hold a decision as stored and the flip's conditions
hold of them; a final text stands only under a decision that is not a rejection. After
re-check 5 (W10 PR B2): a step unit whose stored decision is a rejection has a counter of at least 2
where its edit is stored or a document has been decided; and a document's decision that is not a
rejection has its final text, even where it is out of date. Not
checked, because it needs another row: anything against the audit table (the `draft` flag,
`reviewed_at`, the REV# items a counter stands for).

A VALUE THE DRAFT WROTE (W10 PR B; the author's rules and rulings of 13 Dec 2026). A value the
model wrote can be confirmed as written only if the clinician could have typed it: one function
decides both (review_render.typed_faults). A 5a entry that fails carries the review's own mark,
`not_typable`: it is unresolved, so 5a cannot be accepted with it (`marks_unresolved`, whose
detail names such entries by index), and it is never confirmed, only changed or removed. The view
names its fields (`not_typable_fields`) and gives each as the draft wrote it. The draft's advice
that fails cannot be accepted: 409 `advice_not_typable`; the view says so first (`can_confirm`).
On load, a stored acceptance these rules refuse closes the review, and so does a FINALISED review
whose 5a still holds an unresolved mark or whose advice cannot be confirmed, judged before
anything is dropped (State.hold_finalised): the mark changes 5a's content hash, so the stored
acceptance would otherwise only be dropped and the review stay released. Every hash of stored
content is taken where a failure closes the review: a stored value UTF-8 cannot encode is 409
`not_reviewable`, never a 500.

CALLER STRINGS. No string a caller sent reaches an encode or a hash unchecked. One that
UTF-8 cannot encode (a lone surrogate; JSON carries it as an escape) is refused as the bad
field it is: 422 `edit_invalid` with the field, or 400 `bad_request` for the body itself.

Fixed error codes: unauthenticated, contract_mismatch, method_not_allowed, not_found, not_complete,
outputs_unavailable, not_reviewable, rerender_mismatch, bad_request, payload_too_large,
stale, finalised, unit_order, review_limit, marks_unresolved, status_contradicts_entries,
advice_not_typable, edit_invalid, clinician_note_in_part_c, required_block_missing, advice_not_readable,
render_failed, placeholder_unfilled, pinned_line_missing, block_not_found,
review_state_too_large, review_record_exists, review_record_invalid, lookup_failed,
review_write_failed, review_error.
"""

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

import review_record as REC
import review_render as RR
from pipeline.reconcile import reconciliation_check
from pipeline.validate import line_id, may_quote

REGION = os.environ.get("AWS_REGION", "eu-west-2")
AUDIT_TABLE_NAME = os.environ["AUDIT_TABLE_NAME"]
RESULTS_TABLE_NAME = os.environ["RESULTS_TABLE_NAME"]

MAX_BODY_BYTES = 200_000
MAX_STATE_BYTES = 150_000        # review_json alone
RESULTS_ITEM_MAX_BYTES = 400_000  # the whole RES# item, by the worker's estimate (src/generate/app.py)
STATE_VERSION = 1
# THE NUMBER THE REVIEW SCREEN AND THIS FUNCTION AGREE ON (the docstring's VERSION CHECK). Its other home is
# "contract" under "rules" in ui-spa/src/review/messages.json; tests/test_review_messages.py holds the two equal.
# Raise the number, in both homes and in the same commit, with any change to what the view, a request or a
# refusal holds or means. tests/test_review_view_fixtures.py asks for it when a shape changes. It cannot see a
# field whose meaning changes and whose shape does not: whoever makes that change raises the number.
CONTRACT = 1
ACTIONS_IN = ("accept", "edit", "reject")
# The keys a decision may hold, and those of an edit of the advice and of a document. (A medicines edit's are
# review_render.LIST_EDIT_KEYS and ROW_KEYS.) Every decision holds the first five.
REQUEST_KEYS = ("unit", "action", "review_rev", "base_sha256", "contract", "edit")
ADVICE_EDIT_KEYS = ("advice",)
DOCUMENT_EDIT_KEYS = ("text",)
UNPROCESSABLE = ("edit_invalid", "clinician_note_in_part_c", "required_block_missing",
                 "advice_not_readable", "render_failed", "placeholder_unfilled", "pinned_line_missing",
                 "block_not_found")
# What a document's `text` is, in the view: never the reviewed text (that is `final_text`).
DRAFT_LABEL = "unreviewed_generated_draft"
# A citation's role in the view, by the list of 5a's that it comes from; and what the view says of its quote.
CITE_LISTS = {"dh": "dh_cites", "discharge": "discharge_cites"}
QUOTE_SHOWN, QUOTE_DID_NOT_MATCH, QUOTE_NOT_KEPT = "shown", "did_not_match", "not_kept"
NOT_FOUND_BODY = {"ok": False, "error": "not_found", "message": "no such generation for this user"}

logger = logging.getLogger()
logger.setLevel(logging.INFO)

_ddb = boto3.client("dynamodb", region_name=REGION)

_ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_REQUEST_ID = re.compile(r"[A-Za-z0-9_=-]{1,64}")


class Refuse(Exception):
    def __init__(self, status: int, code: str, detail: dict | None = None):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail


def _http(status: int, body: dict) -> dict:
    return {"statusCode": status,
            "headers": {"content-type": "application/json", "cache-control": "no-store"},
            "body": json.dumps(body, ensure_ascii=False)}


def _view_response(status: int, state) -> dict:
    response = _http(status, state.view())
    if state.ttl <= int(time.time()):
        raise Refuse(410, "outputs_unavailable")
    return response


# 5a's check that a medicine is in the list more than once (pipeline/reconcile.py, `duplicate_drug`).
DUPLICATE_DRUG = "duplicate_drug"


def _named_twice(entries: list[dict]) -> set[int]:
    """The places of the entries whose name another entry in the list as it NOW stands shares,
    compared as 5a compares names (stripped, lower-cased). Entries added or changed by hand count,
    and so does the first of two: "This medicine is in the list more than once." is true of each
    (Codex round 1 on PR #34, finding 10; decision 44)."""
    keys = [e["drug"].strip().lower() if isinstance(e.get("drug"), str) else "" for e in entries]
    seen = {k: keys.count(k) for k in keys if k}
    return {i for i, k in enumerate(keys) if k and seen[k] > 1}


# A citation the notes cannot place: no lines, a malformed id, or a line beyond the notes (the
# reasons validate.verify_cite gives them).
_UNPLACEABLE = frozenset({"missing_lines", "malformed_line_id", "line_out_of_range"})


def _visible_cites(entry: dict, flagged: frozenset[str]) -> tuple[list[dict], int]:
    """What the screen may show as the draft's evidence for one entry, and how many of its
    citations are left out (Codex round 1 on PR #34, finding 6).

    - A quote is shown only when ITS OWN citation verified, and only one that may leave the
      service (validate.may_quote): `quote_state` "shown".
    - A citation whose lines exist but whose quote is not in them (`quote_not_found`) is shown by
      its lines alone: "did_not_match". Any other citation that can be placed but did not verify,
      or whose quote may not leave, is shown by its lines alone: "not_kept".
    - A citation the notes cannot place, or with any id that is not a line id (one the scrub
      withheld included), is left out and counted. A partly withheld citation is not shown in part.
    """
    out, omitted = [], 0
    for role, key in CITE_LISTS.items():
        for cite in entry.get(key) or []:
            lines = cite.get("lines") if isinstance(cite, dict) else None
            if (not isinstance(lines, list) or not lines or not all(line_id(s) for s in lines)
                    or cite.get("reason") in _UNPLACEABLE):
                omitted += 1
                continue
            if cite.get("verified") is True and may_quote(cite, flagged):
                out.append({"role": role, "lines": list(lines), "quote": cite["quote"], "quote_state": QUOTE_SHOWN})
            else:
                state = QUOTE_DID_NOT_MATCH if cite.get("reason") == "quote_not_found" else QUOTE_NOT_KEPT
                out.append({"role": role, "lines": list(lines), "quote": None, "quote_state": state})
    return out, omitted


def _not_found() -> dict:
    """One fixed body, the status endpoint's word for word: malformed, unknown and another
    user's are one answer, and nothing the caller sent is in it."""
    return _http(404, dict(NOT_FOUND_BODY))


def _item_bytes(item: dict) -> int:
    """The worker's own estimate of an item's size (src/generate/app.py, _write_results).
    It over-counts, which is the safe side of DynamoDB's 400 KB limit."""
    return sum(len(k.encode()) + len(json.dumps(v).encode()) for k, v in item.items())


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _aws_code(exc) -> str:
    if isinstance(exc, ClientError):
        return exc.response.get("Error", {}).get("Code", "Unknown")
    return type(exc).__name__


class _LookupFailed(Exception):
    """A read failed. `aws_code` is the service's code or the exception's type name."""

    def __init__(self, aws_code: str):
        super().__init__(aws_code)
        self.aws_code = aws_code


def _get_item(table: str, sub: str, sk: str):
    try:
        return _ddb.get_item(TableName=table, Key={"PK": {"S": f"USER#{sub}"}, "SK": {"S": sk}},
                             ConsistentRead=True).get("Item")
    except (ClientError, BotoCoreError) as exc:
        raise _LookupFailed(_aws_code(exc)) from None


def _lookup(table: str, sub: str, sk: str, seen: dict):
    """_get_item, with a failure logged as the other two handlers log theirs: the event,
    API Gateway's request id, the error's code — and the job id only once `seen` has it."""
    try:
        return _get_item(table, sub, sk)
    except _LookupFailed as failed:
        logger.error(json.dumps({"event": "review_lookup_failed", **seen, "aws_code": failed.aws_code}))
        raise Refuse(500, "lookup_failed") from None


def _empty_review() -> dict:
    return {"v": STATE_VERSION, "recon": None, "advice": None, "seqs": {}, "units": {}, "finals": {},
            "finalised_at": None}


def _is_flip_time(value) -> bool:
    """A time exactly as the flip writes one (`_now_iso`): a string that reads as a UTC time
    and is that time's own isoformat. So not "x", not 5, not true; not a time ending in Z,
    in another zone or with no zone; not three decimals where isoformat prints six or none."""
    if not isinstance(value, str):
        return False
    try:
        at = datetime.fromisoformat(value)
    except ValueError:
        return False
    return at.utcoffset() == timedelta(0) and at.isoformat() == value


def _steps_decided(units: dict) -> bool:
    return all(units.get(u, {}).get("action") in (REC.ACCEPTED, REC.EDITED) for u in RR.STEP_UNITS)


def _flips(units: dict) -> bool:
    """THE flip's conditions, on a review's decisions: both step units decided and not
    rejected, all three documents decided, at least one of them not rejected. `_post` asks
    this of the decisions it is about to store; the load asks it of a stored state that says
    it is finalised (State.hold_finalised). One function, so the two cannot part."""
    docs = [units.get(d) for d in RR.DOCS]
    return _steps_decided(units) and all(docs) and any(d["action"] != REC.REJECTED for d in docs)


def _is_sha256(value) -> bool:
    return isinstance(value, str) and _HEX64.fullmatch(value) is not None


def _is_seq(n) -> bool:
    """A sequence number as `_post` stores one, for a decision or as a unit's counter: a whole
    number from 1 to REC.MAX_SEQ. (`_post` answers `review_limit` past it, and
    review_record.sort_key refuses the key.) Not true, not 1.0: `type` is exact."""
    return type(n) is int and 1 <= n <= REC.MAX_SEQ


def _is_step_decision(d) -> bool:
    """The shape of a step unit's decision as `_post` stores it: exactly seq, action and
    bound. (A document's has its steps as well: _is_document_decision.)"""
    return (isinstance(d, dict) and set(d) == {"seq", "action", "bound"}
            and _is_seq(d["seq"])
            and d["action"] in REC.ACTIONS
            and _is_sha256(d["bound"]))


def _is_document_decision(d) -> bool:
    """The shape of a document decision as `_post` stores it — nothing about whether it is
    current (State.is_current) or allowed (State.hold_retained)."""
    return (isinstance(d, dict) and set(d) == {"seq", "action", "bound", "steps"}
            and _is_seq(d["seq"])
            and d["action"] in REC.ACTIONS
            and _is_sha256(d["bound"])
            and isinstance(d["steps"], list) and len(d["steps"]) == len(RR.STEP_UNITS)
            and all(_is_sha256(h) for h in d["steps"]))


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
            # One update writes the state and its revision, and the first revision is 1.
            if ("review_json" in res) != ("review_rev" in res) or ("review_rev" in res and self.review_rev < 1):
                raise ValueError("a review state without its revision, a revision without its state, or a revision below 1")
            v = self.review.get("v")
            if type(v) is not int or v != STATE_VERSION or set(self.review) != set(_empty_review()):
                raise ValueError("state version, or not exactly the state's keys")
            self.gen_5a = RR.generated_5a(self.units["reconciliation"])
            self.gen_advice = RR.generated_advice(self.units["safety_net"])
            # Hashed HERE, where a failure closes the review (the author's ruling 6 of 13 Dec
            # 2026): a stored value UTF-8 cannot encode (a lone surrogate, which JSON carries as
            # an escape) raises a UnicodeEncodeError, which is a ValueError. It used to be a 500.
            self.gen_hash = {RR.UNIT_5A: RR.sha256_json(self.gen_5a),
                             RR.UNIT_5B: RR.sha256_json(RR.content_5b(self.units["safety_net"]))}
        except (KeyError, TypeError, ValueError, AttributeError):
            raise Refuse(409, "not_reviewable") from None
        self.completed_at = (res.get("completed_at") or {}).get("S")
        self.draft = (gen.get("draft") or {}).get("BOOL", True)
        # Everything on the item that is not the review state: the worker's attributes.
        self.base_bytes = _item_bytes({k: v for k, v in res.items()
                                       if k not in ("review_json", "review_rev")})
        try:
            self.gen_render = RR.generated(docs, item_hashes, self.units, templates, self.generated_on)
            self.inputs, self.step7 = RR.inputs_from(self.units, templates, self.generated_on)
            # The draft's documents must show the advice the view records for it (ADVICE
            # SHOWN, in the module docstring): else nobody can attest what they were shown.
            if not RR.advice_shown(self.gen_render, self.units["safety_net"]["pinned_line"],
                                   self.gen_advice, edited=False):
                raise RR.ReviewError("advice_not_readable")
        except RR.ReviewError as exc:
            raise Refuse(409, exc.code) from None
        except ValueError:          # a rendered or stored document UTF-8 cannot encode (ruling 6)
            raise Refuse(409, "not_reviewable") from None
        # STORED DECISIONS (the module docstring): everything this function stored is held to
        # the rules in force, as a fresh request would be, before any of it is used.
        try:
            recon, advice = self.review["recon"], self.review["advice"]
            if recon is not None:
                RR.stored_5a(self.gen_5a, recon)
            RR.stored_advice(advice)
            # An edit that is the draft is stored as null (`_decide_step`): one stored as an
            # edit is not a state this function stores (the ruling of 12 Dec 2026, decision 5).
            # (Null is neither: it has another hash, and it is not a string.)
            if self.is_draft_5a(recon) or self.is_draft_advice(advice):
                raise RR.ReviewError("edit_invalid", {"field": "edit"})
            self.set_edits(recon, advice)
            self.hold_counters()
            self.hold_finalised()
            self.hold_final_keys()
            self.drop_stale()
            self.hold_retained()
        except (RR.ReviewError, KeyError, TypeError, AttributeError, ValueError):
            raise Refuse(409, "not_reviewable") from None

    def is_draft_5a(self, content: dict) -> bool:
        """Is this 5a content the draft's? THE comparison: `_decide_step` stores null for an
        edit that is, and the load refuses one stored as an edit."""
        return RR.sha256_json(content) == self.gen_hash[RR.UNIT_5A]

    def is_draft_advice(self, text: str) -> bool:
        """Is this advice the draft's? The same, for 5b."""
        return text == self.gen_advice

    def step_hashes(self) -> list[str]:
        return [self.hash[u] for u in RR.STEP_UNITS]

    def decision_bound(self, unit: str, action: str) -> str:
        """Private decision binding. API and audit hashes still identify the content alone.

        Nonempty advice can name a drug or dose. Bind its approval to both steps,
        including when advice is checked before medicines. The fixed fallback is
        independent. Rejecting advice never authorises it.
        """
        if unit == RR.UNIT_5B and action != REC.REJECTED and self.cur_advice:
            return RR.sha256_json({"advice": self.hash[unit], "medicines": self.hash[RR.UNIT_5A]})
        return self.hash[unit]

    def is_current(self, unit: str, d) -> bool:
        """An edited document depends on both steps. B can also retain a generated
        instruction while its count of continued medicines stays unchanged."""
        if (unit not in RR.UNITS or not isinstance(d, dict) or d.get("action") not in REC.ACTIONS
                or d.get("bound") != self.decision_bound(unit, d["action"])):
            return False
        if unit in RR.DOCS and d["action"] == REC.EDITED:
            return d.get("steps") == self.step_hashes()
        if unit == "part_b" and d["action"] == REC.ACCEPTED:
            return d["steps"][RR.STEP_UNITS.index(RR.UNIT_5A)] == self.hash[RR.UNIT_5A]
        return True

    def drop_stale(self) -> None:
        """Remove every decision that is no longer current, and its final text."""
        self.review["units"] = {u: d for u, d in self.review["units"].items() if self.is_current(u, d)}
        self.review["finals"] = {d: t for d, t in self.review["finals"].items()
                                 if d in self.review["units"]}

    def hold_counters(self) -> None:
        """The sequence counters, as `_post` stores them (Codex re-check 3 on PR #24, P2): one
        per unit that has been decided, each a whole number from 1 to REC.MAX_SEQ. Before
        anything is dropped — a counter is never dropped. Anything else closes the review: a
        counter of 100, of 0, true, a string; a key that is no unit. (`seqs` missing, or not
        an object, has no items to read: a KeyError or an AttributeError, and the caller
        closes the review.)

        And what the counters must agree with (Codex re-check 4, findings 3 and 4; the
        author's ruling of 12 Dec 2026, about 17:15 — the stored state as a whole is one the
        writer's history can produce):
          the revision   the counters add up to it: every write raises one counter and the
                         revision together, and a reset keeps the counters;
          the order      a counter for a document means a counter for both step units: a
                         document is decided only when both are decided (`unit_order`);
          an edit        a stored 5a edit means a 5a counter, stored advice a 5b counter:
                         the write that stores an edit is a decision on that unit;
          a rejection    a step unit whose stored decision is a rejection has a counter of at least 2
                         where its edit is stored, and where any document has a counter (Codex re-check
                         5 on PR #24; W10 PR B2). The edit was a decision of its own, and a document is
                         decided only while neither step unit is rejected: either way a decision that is
                         not a rejection came before this one. Held before anything is dropped, because
                         a counter never is: whether the rejection is out of date makes no difference."""
        seqs = self.review["seqs"]
        if any(unit not in RR.UNITS or not _is_seq(n) for unit, n in seqs.items()):
            raise RR.ReviewError("edit_invalid", {"field": "seq"})
        if sum(seqs.values()) != self.review_rev:
            raise RR.ReviewError("edit_invalid", {"field": "review_rev"})
        if any(doc in seqs for doc in RR.DOCS) and not all(unit in seqs for unit in RR.STEP_UNITS):
            raise RR.ReviewError("edit_invalid", {"field": "seq"})
        if (self.review["recon"] is not None and RR.UNIT_5A not in seqs) \
                or (self.review["advice"] is not None and RR.UNIT_5B not in seqs):
            raise RR.ReviewError("edit_invalid", {"field": "edit"})
        documents = any(doc in seqs for doc in RR.DOCS)
        for unit, edit in ((RR.UNIT_5A, self.review["recon"]), (RR.UNIT_5B, self.review["advice"])):
            decision = self.review["units"].get(unit)
            rejected = isinstance(decision, dict) and decision.get("action") == REC.REJECTED
            if rejected and (edit is not None or documents) and seqs[unit] < 2:
                raise RR.ReviewError("edit_invalid", {"field": "seq"})

    def hold_finalised(self) -> None:
        """`finalised_at` is null, or exactly what the flip writes (the author's ruling of 12
        Dec 2026, about 15:55: decision 4): the time of that write as `_now_iso` prints it,
        AND the flip's conditions hold of the decisions AS STORED (`_flips`, the function
        `_post` asks) — before anything is dropped, so that a decision a later deploy puts
        out of date does not close a review that was finalised properly. "x", 5, true, a
        time with a document undecided: none is a state this function stores. (Before this,
        any value that was not empty made the view say `finalised`, with `can_release`.)

        Both directions, and of DECISIONS (Codex re-check 4, findings 1 and 2; the ruling of
        about 17:15). `flipped`: each of the five units the flip counts holds a decision as
        stored — its unit's shape, numbered by its counter (as_stored); its hashes may have
        gone stale — and the flip's conditions hold of them. A placeholder (true, an object
        with an invented action) is no decision, so it never satisfies the flip. Then:
        finalised_at is not null exactly when `flipped`. The converse is judged within the
        stored review; the audit row is not compared (it is read separately)."""
        units, at = self.review["units"], self.review["finalised_at"]
        flipped = all(self.as_stored(u, units.get(u)) for u in RR.UNITS) and _flips(units)
        if (at is not None) != flipped or not (at is None or _is_flip_time(at)):
            raise RR.ReviewError("edit_invalid", {"field": "finalised_at"})
        # W10 PR B (the author's ruling 5 of 13 Dec 2026). A finalised review whose 5a content
        # still holds an unresolved mark, or whose advice cannot be confirmed, is one the rules in
        # force cannot have finalised. Judged here, before anything is dropped: the review's own
        # mark changes 5a's hash, so the acceptance stored before it is out of date, and dropping
        # it would leave the review released.
        if at is not None and (RR.unresolved(self.cur_5a) or not self.can_confirm_advice()):
            raise RR.ReviewError("edit_invalid", {"field": "finalised_at"})
        # A legacy binding cannot prove the new check. Never reopen a finalised
        # generation for writing or let a stale approval release a sibling.
        if at is not None and self.cur_advice and not self.is_current(RR.UNIT_5B, units[RR.UNIT_5B]):
            raise RR.ReviewError("edit_invalid", {"field": "finalised_at"})

    def as_stored(self, unit: str, d) -> bool:
        """Is `d` a decision as `_post` stores one for this unit: its shape (a document's or
        a step unit's), and its number the unit's counter? One write sets both, and a
        decision is only ever replaced by the next or dropped, so a stored decision is never
        behind its counter or ahead of it."""
        shaped = _is_document_decision if unit in RR.DOCS else _is_step_decision
        return shaped(d) and d["seq"] == self.review["seqs"].get(unit)

    def hold_final_keys(self) -> None:
        """A final text is stored only for a document that has a DECISION (Codex re-check 1
        on PR #24, P2 3; re-check 2, P2 3). Before anything is dropped: a `finals` entry
        under a step unit's key, under a key that is no unit, or under a document whose
        decision is missing or is not a decision as this function stores one closes the
        review. A decision as stored (as_stored): an object of exactly seq (a whole number
        from 1 to REC.MAX_SEQ, and the document's counter — re-check 3, P2), action (one the
        record knows), bound (a sha256) and steps (the two step hashes). Null, an empty
        object, a string, an object with a field missing or one more, a decision numbered
        100: none of them is a decision, and a text under it is a text under nothing.

        And the decision is not a rejection, current or stale (re-check 4; the ruling of
        about 17:15): a rejection takes the document's text away in the same write.

        AND THE CONVERSE, current or stale (re-check 5; the author's ruling 4 of 14 Dec 2026, in a
        review in progress and a finalised one alike): a document's decision that is not a rejection
        has its final text. `_decide_document` stores the two in one write, and `drop_stale` takes
        the two away together, so no history of writes leaves the one without the other.

        (A WELL-FORMED decision that is not a rejection and whose hashes are behind is not
        refused here if it has its text: the two are dropped next, and the text is not judged.)"""
        decisions, finals = self.review["units"], self.review["finals"]
        if any(key not in RR.DOCS or not self.as_stored(key, decisions.get(key))
               or decisions[key]["action"] == REC.REJECTED for key in finals):
            raise RR.ReviewError("edit_invalid", {"field": "text"})
        if any(isinstance(d, dict) and d.get("action") in (REC.ACCEPTED, REC.EDITED)
               and not isinstance(finals.get(doc), str) for doc, d in decisions.items() if doc in RR.DOCS):
            raise RR.ReviewError("edit_invalid", {"field": "text"})

    def hold_retained(self) -> None:
        """Hold every RETAINED decision to the rules in force (Codex round 1 on PR #24, P1 1).
        A decision's hashes bind it to the content it was made on; they say nothing about
        whether the rules still allow it. So, for each decision `drop_stale` kept:
          a step decision that is not a rejection   its recorded action is the one this
                                                    content would be given now; 5a's content
                                                    passes check_5a, and 5b's advice is advice
                                                    that can be confirmed (W10 PR B, R2);
          a document decision that is not one       it has a final text, and that text is
                                                    what its recorded action stores
                                                    (review_render.stored_final): the
                                                    rendered text for accepted_unchanged,
                                                    the canonical form of an edit for
                                                    edited — judged by the path that made
                                                    it, not as if it had just been typed;
          a rejection                               it has no final text (held before the
                                                    drop: hold_final_keys).
        And every decision kept is a decision AS STORED (as_stored; Codex re-check 3 on PR
        #24, P2: what the reader accepts is exactly what the writer can store). A step
        unit's and a rejected document's are held here; a document's with a final text was
        held before anything was dropped (hold_final_keys).
        Raises ReviewError (or a KeyError / TypeError on a malformed state): the caller
        closes the review."""
        decisions, finals = self.review["units"], self.review["finals"]
        for unit in RR.STEP_UNITS:
            d = decisions.get(unit)
            if d is None:
                continue
            if not self.as_stored(unit, d):
                raise RR.ReviewError("edit_invalid", {"field": "seq"})
            if d["action"] == REC.REJECTED:
                continue
            if d["action"] != (REC.ACCEPTED if self.hash[unit] == self.gen_hash[unit] else REC.EDITED):
                raise RR.ReviewError("edit_invalid", {"field": "edit"})
            if unit == RR.UNIT_5A:
                RR.check_5a(self.cur_5a)
            elif not self.can_confirm_advice():          # W10 PR B, R2: as a fresh accept would be
                raise RR.ReviewError("advice_not_typable")
        for doc in RR.DOCS:
            d = decisions.get(doc)
            if d is None:
                continue
            if d["action"] == REC.REJECTED:      # (it has no final text: hold_final_keys, before the drop)
                if not self.as_stored(doc, d):
                    raise RR.ReviewError("edit_invalid", {"field": "seq"})
                continue
            RR.stored_final(doc, self.render, d["action"], finals[doc])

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
            # The prose comes from the original templates, so a removed drug can still be
            # named in it: the original medication warnings of A, B and C are kept beside
            # those for the current list, and C's banner counts them (Codex round 1 on
            # PR #34, finding 5; review_render.MEDICATION_WARNINGS).
            self.render = RR.render(inputs, self.step7, keep=RR.medication_warnings(self.gen_render),
                                    kinds=self.units["contradiction_kinds"])
            # The same rule for a render made from an edit. It holds by construction (the
            # block is built from the typed advice); if it ever did not, the change could not
            # be built into the documents, which is what `render_failed` says. Not
            # `advice_not_readable`: at an edit that code's sentence is about a heading line.
            if not RR.advice_shown(self.render, sn["pinned_line"], self.cur_advice, edited=advice is not None):
                raise RR.ReviewError("render_failed")
        self.hash = {RR.UNIT_5A: RR.sha256_json(self.cur_5a), RR.UNIT_5B: RR.sha256_json(RR.content_5b(sn))}
        self.hash.update({d: RR.sha256_text(self.render[d]) for d in RR.DOCS})

    def can_confirm_advice(self) -> bool:
        """Can the advice as it stands be confirmed (W10 PR B, R2)? The draft's own advice only
        if a clinician could have typed it; advice the clinician typed always can (it was held
        to the same function when it was saved, and is again on every load: stored_advice)."""
        return not RR.advice_faults(self.cur_advice)

    @property
    def finalised(self) -> bool:
        return bool(self.review.get("finalised_at")) or not self.draft

    def steps_decided(self) -> bool:
        return _steps_decided(self.review["units"])

    def steps_unchanged(self) -> bool:
        """Was neither step unit EVER changed in this review (ruling D of 14 Dec 2026, after Codex round 1 on
        PR #26)? Read from the review as it is stored before the request: each of 5a and 5b has a counter of
        exactly 1 and no edit is stored. Asked where both are decided, so each was then decided once, by
        accepting the draft (an edit equal to the draft is stored as null and recorded as that). Every text
        the screen has shown then carries the draft's own boxes, and nothing was taken out through 5a or 5b
        that an earlier text could still hold.

        It is stricter than "never changed" in one way, which is safe: a unit decided twice counts as
        changed, whatever the two decisions were (a change that was taken back leaves no edit stored, and
        its counter at 2). Confirming a marked medicine is stored as an edit, and is one: it takes the
        pipeline's mark off the medicine's line."""
        seqs = self.review["seqs"]
        return (self.review["recon"] is None and self.review["advice"] is None
                and all(seqs.get(unit) == 1 for unit in RR.STEP_UNITS))

    def view(self) -> dict:
        decisions = self.review["units"]

        def state(u):
            d = decisions.get(u)
            return {"action": d["action"], "seq": d["seq"]} if d else None

        by_id = {e["entry_id"]: e for e in self.units["reconciliation"]["reconciliation"]}
        # The name the draft wrote for each entry, as an untouched entry shows it. The evidence below is the
        # draft's, found by entry_id, and the clinician may have saved another name (Codex re-check 4 on PR #34).
        drafted = {e["entry_id"]: e["drug"] for e in self.gen_5a["entries"]}
        flagged = frozenset(f["line"] for f in self.units["flags"])
        twice = _named_twice(self.cur_5a["entries"])
        entries = []
        for i, e in enumerate(self.cur_5a["entries"]):
            src = by_id.get(e["entry_id"]) or {}
            cites, omitted = _visible_cites(src, flagged)
            entries.append(dict(
                e,
                draft_drug=drafted.get(e["entry_id"]),       # None for an entry the clinician added
                # The fields that hold the review's mark, by name (for the screen's sentence).
                # Only an entry still as the draft wrote it has any.
                not_typable_fields=(RR.not_typable_fields(src)
                                    if e["clinician"] is None and RR.MARK_NOT_TYPABLE in e["marks"] else []),
                cites=cites,
                cites_omitted=omitted,
                failsafe_reasons=(src.get("failsafe") or {}).get("reasons") or [],
                checks=[c for c in src.get("checks") or [] if c != DUPLICATE_DRUG]
                + ([DUPLICATE_DRUG] if i in twice else [])))
        sn = self.units["safety_net"]
        released = self.finalised
        documents = {}
        for d in RR.DOCS:
            dec = decisions.get(d)
            documents[d] = {
                "sha256": self.hash[d], "state": state(d), "text": self.render[d],
                "text_label": DRAFT_LABEL,
                # Each with its line range in `text`, as this view sends it (review_render.block_ranges).
                "required_blocks": RR.block_ranges(d, self.render),
                "final_text": self.review["finals"].get(d),
                # The gate's answer for this document: only after the flip, never if rejected.
                "can_release": bool(released and dec and dec["action"] != REC.REJECTED),
            }
        documents["part_a"]["blocks"] = self.render["blocks"]
        documents["part_c"]["banner"] = self.render["banner"]
        return {
            "ok": True, "contract": CONTRACT, "job_id": self.job_id, "review_rev": self.review_rev,
            "finalised_at": self.review.get("finalised_at"), "finalised": released,
            "expires_at": self.ttl, "generated_on": self.generated_on, "completed_at": self.completed_at,
            "documents_open": self.steps_decided() and not released,
            "units": {
                RR.UNIT_5A: {"sha256": self.hash[RR.UNIT_5A], "state": state(RR.UNIT_5A),
                             "edited": self.review["recon"] is not None,
                             "discharge_status": self.cur_5a["discharge_status"],
                             # Recomputed from the CURRENT list, by 5a's own function: never
                             # the stored value, which describes the list before any edit.
                             "reconciliation_check": reconciliation_check(
                                 self.cur_5a["discharge_status"], self.cur_5a["entries"]),
                             "entries": entries, "unresolved": RR.unresolved(self.cur_5a)},
                RR.UNIT_5B: {"sha256": self.hash[RR.UNIT_5B], "state": state(RR.UNIT_5B),
                             "edited": self.review["advice"] is not None,
                             "route": sn.get("route"), "audience": sn.get("audience"),
                             "pinned_line": sn.get("pinned_line"), "advice_text": self.cur_advice,
                             # Whether "accept" would be taken: said before the button is pressed.
                             "can_confirm": self.can_confirm_advice()},
                **documents,
            },
            "warnings": self.render["warnings"],
        }


def _load(sub: str, job_id: str, seen: dict) -> State:
    gen = _lookup(AUDIT_TABLE_NAME, sub, f"GEN#{job_id}", seen)
    if not gen:
        raise Refuse(404, "not_found")
    seen["job_id"] = job_id          # the caller's own generation: from here a log may name it
    if (gen.get("status") or {}).get("S") != "complete":
        raise Refuse(409, "not_complete")
    res = _lookup(RESULTS_TABLE_NAME, sub, f"RES#{job_id}", seen)
    if not res:
        raise Refuse(410, "outputs_unavailable")
    return State(job_id, res, gen, int(time.time()))


# --- one decision ---------------------------------------------------------------------------

def _parse_body(event) -> dict:
    raw = event.get("body")
    if isinstance(raw, str):
        if not RR.encodable(raw):        # the body string itself; a field's escape is the field's
            raise Refuse(400, "bad_request")
        if len(raw.encode("utf-8")) > MAX_BODY_BYTES:
            raise Refuse(413, "payload_too_large")
        try:
            raw = json.loads(raw) if raw else {}
        except (ValueError, RecursionError):     # all json.loads raises on a str (a deep body too)
            raise Refuse(400, "bad_request") from None
    if not isinstance(raw, dict) or not set(raw) <= set(REQUEST_KEYS):
        raise Refuse(400, "bad_request")
    rev, base, number = raw.get("review_rev"), raw.get("base_sha256"), raw.get("contract")
    if (type(number) is not int or number != CONTRACT       # by type too: in Python, True == 1 == 1.0
            or raw.get("unit") not in RR.UNITS or raw.get("action") not in ACTIONS_IN
            or not isinstance(rev, int) or isinstance(rev, bool)
            or not isinstance(base, str) or not _HEX64.fullmatch(base)
            or (raw["action"] == "edit") != ("edit" in raw)):
        raise Refuse(400, "bad_request")
    return raw


def _decide_step(st: State, unit: str, action: str, edit) -> dict:
    """Returns {action, generated_sha256, final_sha256, changed}; applies the decision to
    st (content, render, hashes) and resets every document whose text changed."""
    recon, advice = st.review["recon"], st.review["advice"]
    if unit == RR.UNIT_5A:
        if action == "edit":
            content = RR.apply_5a_edit(st.gen_5a, edit)
            recon = None if st.is_draft_5a(content) else content
        elif action == "accept":
            RR.check_5a(st.cur_5a)       # no mark left, no status that contradicts an entry
    elif action == "edit":
        if not isinstance(edit, dict) or set(edit) != set(ADVICE_EDIT_KEYS):
            raise RR.ReviewError("edit_invalid", {"field": "edit"})
        text = RR.clean_advice(edit["advice"])
        advice = None if st.is_draft_advice(text) else text
    elif action == "accept" and not st.can_confirm_advice():
        # W10 PR B, R2: the draft's advice holds what no clinician could have typed. It is
        # edited or rejected. (409: nothing is wrong with the request; the editor stays.)
        raise RR.ReviewError("advice_not_typable")
    if action == "edit":
        try:
            st.set_edits(recon, advice)
        except RR.ReviewError as exc:
            # A medicine name can look like a second safety-net heading in A.
            # The clinician did not edit the advice and cannot fix this there.
            if unit == RR.UNIT_5A and exc.code == "advice_not_readable":
                raise RR.ReviewError("render_failed") from None
            raise
        st.review["recon"], st.review["advice"] = recon, advice
    if action == "reject":
        recorded, final, changed = REC.REJECTED, None, {"kind": _kind(unit), "rejected": True}
    else:
        final = st.hash[unit]
        recorded = REC.ACCEPTED if final == st.gen_hash[unit] else REC.EDITED
        changed = (RR.changed_5a(st.gen_5a, st.cur_5a) if unit == RR.UNIT_5A
                   else RR.changed_5b(st.gen_advice, st.cur_advice))
    st.drop_stale()        # HAZ-04 control 5: a changed document resets, an edited one always
    return {"action": recorded, "generated_sha256": st.gen_hash[unit], "final_sha256": final,
            "changed": changed, "bound": st.decision_bound(unit, recorded)}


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
        if not isinstance(edit, dict) or set(edit) != set(DOCUMENT_EDIT_KEYS):
            raise RR.ReviewError("edit_invalid", {"field": "edit"})
        text = edit["text"]
        if not isinstance(text, str):       # None would read as "accepted as rendered" below
            raise RR.ReviewError("edit_invalid", {"field": "text"})
    final = RR.final_document(doc, st.render, text, unchanged=st.steps_unchanged())
    body = RR.generated_body(doc, st.render)
    st.review["finals"][doc] = final
    return {"action": REC.ACCEPTED if final == body else REC.EDITED,
            "generated_sha256": generated_sha, "final_sha256": RR.sha256_text(final),
            "changed": RR.changed_document(doc, body, final, required=st.render["required"][doc]),
            "bound": generated_sha}


def _post(sub: str, job_id: str, event, seen: dict) -> dict:
    body = _parse_body(event)
    st = _load(sub, job_id, seen)
    unit, action = body["unit"], body["action"]
    if body["review_rev"] != st.review_rev:          # first: an identical retry is behind
        raise Refuse(409, "stale")
    if st.finalised:
        raise Refuse(409, "finalised")
    if body["base_sha256"] != st.hash[unit]:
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
    if unit in RR.DOCS:
        st.review["units"][unit]["steps"] = st.step_hashes()
    flip = _flips(st.review["units"])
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
    grown = _item_bytes({"review_json": {"S": state_json}, "review_rev": {"N": str(st.review_rev + 1)}})
    if len(state_json.encode("utf-8")) > MAX_STATE_BYTES or st.base_bytes + grown > RESULTS_ITEM_MAX_BYTES:
        raise Refuse(413, "review_state_too_large")

    _write(sub, job_id, sk, attrs, state_json, st.review_rev, now_iso if flip else None, seen)
    st.review_rev += 1
    if flip:
        st.draft = False
    logger.info(json.dumps({"event": "review_recorded", "job_id": job_id, "unit": unit,
                            "action": decision["action"], "seq": seq, "finalised": flip}))
    return _view_response(201, st)


def _write(sub: str, job_id: str, sk: str, attrs: dict, state_json: str, review_rev: int,
           flip_at: str | None, seen: dict) -> None:
    """One transaction: the REV# item (created, never changed), the review state on RES#
    (only on an existing item at the revision that was read; `ttl` was checked when the
    row was read and is never named here), and — for the last document decision — the
    draft -> reviewed flip on GEN#. `seen` is what a log line may say about the request."""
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
            refusal = _cancelled(exc.response.get("CancellationReasons"), flipping=bool(flip_at))
            if refusal.status >= 500:
                _log_write_failed(seen, code)
            raise refusal from None
        _log_write_failed(seen, code)
        raise Refuse(500, "review_write_failed") from None
    except BotoCoreError as exc:
        _log_write_failed(seen, _aws_code(exc))
        raise Refuse(500, "review_write_failed") from None


def _log_write_failed(seen: dict, aws_code: str) -> None:
    """The lookup line's shape: the event, API Gateway's request id, the job id (`seen` has it:
    the generation is the caller's by the time anything is written) and the error's code."""
    logger.error(json.dumps({"event": "review_write_failed", **seen, "aws_code": aws_code}))


# The answer to a cancelled transaction, by the reason DynamoDB gives for each operation:
# (REV#, RES#, GEN#) -> the refusal. The FIRST row that matches is the answer; `_ANY` is any
# of the four known codes; anything no row matches is 500 review_write_failed. GEN# reads
# "None" when the transaction was not flipping the row. The author's table of 11 Dec 2026
# (ADR-013, "The review follow-ups, PR A"); tests/test_review.py holds every cell of it.
# Each answer is a Refuse written out with its two literals, so that the test which reads
# every (status, code) this file can send (tests/test_review_messages.py) reads these too.
_NONE, _FAILED, _VALIDATION, _CONFLICT = "None", "ConditionalCheckFailed", "ValidationError", "TransactionConflict"
_REASON_CODES = (_NONE, _FAILED, _VALIDATION, _CONFLICT)
_ANY = "*"
_CANCELLED = (
    # A REV# or GEN# update is fixed names and small typed values: a validation error there
    # is a fault, whatever RES# says.
    ((_VALIDATION, _ANY, _ANY), lambda: Refuse(500, "review_write_failed")),
    ((_ANY, _ANY, _VALIDATION), lambda: Refuse(500, "review_write_failed")),
    # The RES# update is `SET review_json = <S>, review_rev = <N>`: the one validation error
    # it can meet is the item passing 400 KB. A shorter edit is the way through.
    ((_ANY, _VALIDATION, _ANY), lambda: Refuse(413, "review_state_too_large")),
    # The revision moved or the row is gone, or another transaction held an item: a refresh
    # shows what is recorded.
    ((_ANY, _FAILED, _ANY), lambda: Refuse(409, "stale")),
    ((_CONFLICT, _ANY, _ANY), lambda: Refuse(409, "stale")),
    ((_ANY, _CONFLICT, _ANY), lambda: Refuse(409, "stale")),
    ((_ANY, _ANY, _CONFLICT), lambda: Refuse(409, "stale")),
    # Each of these only when it is the ONE operation that failed.
    ((_FAILED, _NONE, _NONE), lambda: Refuse(409, "review_record_exists")),   # write-once, and only that
    ((_NONE, _NONE, _FAILED), lambda: Refuse(409, "finalised")),              # already marked reviewed
)


def _cancelled(reasons, *, flipping: bool) -> Refuse:
    """A cancelled transaction wrote NOTHING. Which refusal it is depends on which
    operation failed and why — one reason per operation, in order: REV#, RES#, GEN#.
    Every operation must carry an explicit code this function knows: a reason with no
    `Code`, or one that is not a string, is NOT read as "this operation did not fail".
    `stale` is only ever the answer when a refresh would help."""
    if not isinstance(reasons, list) or len(reasons) != (3 if flipping else 2):
        return Refuse(500, "review_write_failed")
    codes = [r.get("Code") if isinstance(r, dict) else None for r in reasons]
    if any(not isinstance(c, str) or c not in _REASON_CODES for c in codes):
        return Refuse(500, "review_write_failed")
    if not flipping:
        codes.append(_NONE)
    for pattern, refusal in _CANCELLED:
        if all(want in (_ANY, have) for want, have in zip(pattern, codes)):
            return refusal()
    return Refuse(500, "review_write_failed")


# --- handler ------------------------------------------------------------------------------

def _same_contract(event: dict) -> bool:
    """The request is this version's screen's: its query is the number, once, to the letter, and nothing else.
    HTTP API payload 2.0 gives the query as it was sent and as the pairs read from it. Both are held to it, so
    that another spelling of the number (`01`, `%31`) or a second one is refused too."""
    return (event.get("rawQueryString") == f"contract={CONTRACT}"
            and event.get("queryStringParameters") == {"contract": str(CONTRACT)})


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
    # What a log line may say about this request. The request id is API Gateway's own; the
    # job id is added by _load, only once the generation is known to be the caller's.
    rid = rc.get("requestId")
    seen = {"request_id": rid if isinstance(rid, str) and _REQUEST_ID.fullmatch(rid) else "unavailable"}
    method = http.get("method") if http.get("method") in ("GET", "POST") else "other"
    try:
        if not _same_contract(event):        # first: nothing else of the request has been looked at
            raise Refuse(400, "contract_mismatch")
        job_id = (event.get("pathParameters") or {}).get("id")
        if not isinstance(job_id, str) or not _ULID_RE.fullmatch(job_id):
            raise Refuse(404, "not_found")
        if method == "GET":
            response = _view_response(200, _load(sub, job_id, seen))
        elif method == "POST":
            response = _post(sub, job_id, event, seen)
        else:
            raise Refuse(405, "method_not_allowed")
    except Refuse as r:
        logger.info(json.dumps({"event": "review_refused", **seen, "method": method, "code": r.code,
                                "latency_ms": int((time.time() - started) * 1000)}))
        if r.status == 404:
            return _not_found()
        body = {"ok": False, "error": r.code}
        if r.detail:
            body["detail"] = r.detail
        return _http(r.status, body)
    except Exception as exc:  # noqa: BLE001 — fail closed with a fixed code; never the message
        logger.error(json.dumps({"event": "review_error", **seen, "method": method,
                                 "type": type(exc).__name__}))
        return _http(500, {"ok": False, "error": "review_error"})
    logger.info(json.dumps({"event": "review_request", **seen, "method": method,
                            "status": response["statusCode"],
                            "latency_ms": int((time.time() - started) * 1000)}))
    return response
