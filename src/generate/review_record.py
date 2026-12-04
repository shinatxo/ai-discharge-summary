"""The REV# audit item (W10; ADR-013): its key, its attributes and the check that it is
hash-only. Pure code, no AWS.

One item per review decision: SK = REV#<generation_id>#<unit>#<seq>, seq two digits
(01-99), each item written once. Every attribute other than the keys starts with `rev_`,
so that no name is shared with a GEN# or IDEM# item: the review role's
dynamodb:Attributes whitelist applies by NAME to any item, and with these names the only
attributes of a GEN# row the role can touch are `draft` and `reviewed_at`
(tests/test_review_template.py).

`check_clean` is the last step before a write. It allows only: fixed words, hex hashes,
integers, booleans, an ISO time, the generation id and the reviewer's sub. A string
anywhere else is refused (review_record_invalid) — the audit table is hash-only
(ADR-002), and `rev_changed` is built by the server from counts, indices and fixed
names, never taken from the request.
"""

from __future__ import annotations

import json
import re

import review_render as RR

ACCEPTED, EDITED, REJECTED = "accepted_unchanged", "edited", "rejected"
ACTIONS = (ACCEPTED, EDITED, REJECTED)
MAX_SEQ = 99
SCHEMA_VERSION = 1

REV_ATTRIBUTES = ("rev_generation_id", "rev_unit", "rev_seq", "rev_action", "rev_generated_sha256",
                  "rev_final_sha256", "rev_changed", "rev_reviewer_sub", "rev_at", "rev_schema_version")

_ULID = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_SUB = re.compile(r"[0-9A-Za-z-]{1,64}")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?\+00:00")

# Every key and every string a `rev_changed` summary may hold.
CHANGED_KEYS = frozenset({
    "kind", "rejected", "entries_before", "entries_after", "edited", "entry", "fields", "added",
    "removed", "confirmed", "status_changed", "advice_changed", "lines_before", "lines_after",
    "lines_added", "lines_removed", "sections_changed", "banner_removed"})
CHANGED_WORDS = frozenset(("reconciliation", "safety_net", "document") + RR.VALUE_FIELDS + RR.SECTION_KEYS)


class RecordInvalid(Exception):
    """The item would put something other than hashes, counts and fixed words in the
    audit table. Nothing is written."""


def sort_key(generation_id: str, unit: str, seq: int) -> str:
    if unit not in RR.UNITS or not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= MAX_SEQ:
        raise RecordInvalid("key")
    return f"REV#{generation_id}#{unit}#{seq:02d}"


def _changed_ok(value) -> bool:
    if isinstance(value, bool) or isinstance(value, int):
        return True
    if isinstance(value, str):
        return value in CHANGED_WORDS
    if isinstance(value, list):
        return all(_changed_ok(v) for v in value)
    if isinstance(value, dict):
        return all(k in CHANGED_KEYS and _changed_ok(v) for k, v in value.items())
    return False


def build(*, generation_id: str, unit: str, seq: int, action: str, generated_sha256: str,
          final_sha256: str | None, changed: dict, reviewer_sub: str, at: str) -> dict:
    """The item's non-key attributes, DynamoDB-typed."""
    return {
        "rev_generation_id": {"S": generation_id},
        "rev_unit": {"S": unit},
        "rev_seq": {"N": str(seq)},
        "rev_action": {"S": action},
        "rev_generated_sha256": {"S": generated_sha256},
        "rev_final_sha256": {"NULL": True} if final_sha256 is None else {"S": final_sha256},
        "rev_changed": {"S": json.dumps(changed, sort_keys=True, separators=(",", ":"))},
        "rev_reviewer_sub": {"S": reviewer_sub},
        "rev_at": {"S": at},
        "rev_schema_version": {"N": str(SCHEMA_VERSION)},
    }


def _s(attrs: dict, name: str):
    v = attrs[name]
    return v.get("S") if isinstance(v, dict) and set(v) == {"S"} else None


def check_clean(sk: str, attrs: dict) -> None:
    """Raise RecordInvalid unless the item is exactly the REV# shape and hash-only."""
    if set(attrs) != set(REV_ATTRIBUTES):
        raise RecordInvalid("attributes")
    gen, unit, action = _s(attrs, "rev_generation_id"), _s(attrs, "rev_unit"), _s(attrs, "rev_action")
    seq = attrs["rev_seq"].get("N") if set(attrs["rev_seq"]) == {"N"} else None
    if not (isinstance(gen, str) and _ULID.fullmatch(gen) and unit in RR.UNITS and action in ACTIONS
            and isinstance(seq, str) and seq.isdigit() and 1 <= int(seq) <= MAX_SEQ):
        raise RecordInvalid("identity")
    if sk != sort_key(gen, unit, int(seq)):
        raise RecordInvalid("key")
    generated = _s(attrs, "rev_generated_sha256")
    if not (isinstance(generated, str) and _HEX64.fullmatch(generated)):
        raise RecordInvalid("generated_sha256")
    final = attrs["rev_final_sha256"]
    if action == REJECTED:
        if final != {"NULL": True}:
            raise RecordInvalid("final_sha256")
    elif not (set(final) == {"S"} and _HEX64.fullmatch(final["S"])):
        raise RecordInvalid("final_sha256")
    sub, at = _s(attrs, "rev_reviewer_sub"), _s(attrs, "rev_at")
    if not (isinstance(sub, str) and _SUB.fullmatch(sub) and isinstance(at, str) and _ISO.fullmatch(at)):
        raise RecordInvalid("reviewer")
    if attrs["rev_schema_version"] != {"N": str(SCHEMA_VERSION)}:
        raise RecordInvalid("schema_version")
    raw = _s(attrs, "rev_changed")
    try:
        changed = json.loads(raw)
    except (TypeError, ValueError):
        raise RecordInvalid("changed") from None
    if not isinstance(changed, dict) or not _changed_ok(changed):
        raise RecordInvalid("changed")
