"""Step 3 — validate_facts: the implementation of the record_facts tool (ADR-009 [A4]).

For every citation in the facts object: resolve its line IDs against the line
index, check the quote appears verbatim in those lines, and cap the quote at
200 characters. A citation that fails is marked, with a fixed reason — it is
NEVER repaired (F4: a repair asks the model to find support for what it already
wrote, HAZ-13's shape). Then list the note lines that no verified citation
covers, so an omission by extraction is visible (F8, HAZ-07).

Honest limit (ADR-009 Q4): this proves a quote EXISTS in the cited lines, not
that the value was read correctly from it. "no penicillin allergy", cited
correctly, with the value "penicillin allergy" passes. HAZ-18 is not closed here.

"Verbatim" means equal after this narrow normalisation, applied identically to
the quote and to the cited text:
  - Unicode NFC
  - curly single/double quotes -> straight
  - every run of whitespace (incl. NBSP, tab, and the join between cited lines) -> one space
  - trim both ends
Case-sensitive. Nothing else — add a rule only when a real run shows a false
flag it would fix. (Not the safety-net gate's _normalise: that lowercases, so
"Mg" (magnesium) would match "mg".)
"""

from __future__ import annotations

import copy
import re
import unicodedata

from .errors import StepError
from .schemas import FIELD_NAMES, shape_errors

QUOTE_MAX_CHARS = 200     # DPIA / ADR-009 (b): trace quotes <= 200 characters, enforced in code
CITE_MAX_LINES = 3        # a quote may cross a wrap; three lines is a wrap, more is a paragraph

_LINE_ID = re.compile(r"^L[0-9]{3}$")
_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'",
                         "“": '"', "”": '"', "„": '"', "‟": '"'})
_WS = re.compile(r"\s+")

# Fixed reasons — safe to trace, safe to log.
FIELDS_INCOMPLETE = "fields_incomplete"   # a field missing from, or repeated in, field_status

REASONS = (
    "missing_lines", "malformed_line_id", "line_out_of_range", "cite_too_many_lines",
    "non_consecutive_lines", "quote_too_long", "empty_quote", "quote_not_found",
    "missing_cites", "contradiction_one_side",
)


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFC", text).translate(_QUOTES)
    return _WS.sub(" ", t).strip()


def line_id(value) -> bool:
    """Step 1 numbers at most 999 lines, in ASCII. A trailing newline is not part of an ID."""
    return isinstance(value, str) and _LINE_ID.fullmatch(value) is not None


def quote_too_long(quote: str) -> bool:
    """Enforce the bound before and after NFC, before whitespace can be collapsed.
    A single code point such as U+0344 can expand into two during normalisation."""
    return len(quote) > QUOTE_MAX_CHARS or len(unicodedata.normalize("NFC", quote)) > QUOTE_MAX_CHARS


def may_quote(cite: dict, flagged: set[str] | frozenset[str]) -> bool:
    """What can survive both rendering and storage. This does not verify the citation."""
    ids, quote = cite.get("lines"), cite.get("quote")
    return (isinstance(ids, list) and bool(ids)
            and all(line_id(i) and i not in flagged for i in ids)
            and isinstance(quote, str) and not quote_too_long(quote))


def verify_cite(cite: dict, lines: dict) -> dict:
    """Return a copy of `cite` with `verified` and `reason` added. Public because
    step 5a's citations are re-verified with this same function (ADR-009)."""
    ids = cite.get("lines") or []
    quote = cite.get("quote", "")
    # R3 (CSO, 5 Nov 2026, piece 5): an over-long quote is cleared on EVERY path, before the
    # structural checks, so a cite that fails for another reason (e.g. cite_too_many_lines)
    # can no longer carry more than QUOTE_MAX_CHARS of note text out of step 3. The reason
    # reported is unchanged: the first structural failure still wins.
    too_long = isinstance(quote, str) and quote_too_long(quote)
    out = {"lines": list(ids), "quote": "" if too_long else quote, "verified": False, "reason": None}

    if not ids:
        out["reason"] = "missing_lines"
        return out
    if not all(line_id(i) for i in ids):
        out["reason"] = "malformed_line_id"
        return out
    if any(i not in lines for i in ids):
        out["reason"] = "line_out_of_range"
        return out
    if len(ids) > CITE_MAX_LINES:
        out["reason"] = "cite_too_many_lines"
        return out
    nums = [int(i[1:]) for i in ids]
    if any(b != a + 1 for a, b in zip(nums, nums[1:])):
        out["reason"] = "non_consecutive_lines"   # also catches duplicates and reversed order
        return out
    if too_long:
        # already cleared above — dropped, not truncated: truncating then passing is a repair
        out["reason"] = "quote_too_long"
        return out
    needle = normalise(quote)
    if not needle:
        out["reason"] = "empty_quote"              # "" is a substring of everything
        return out
    haystack = normalise(" ".join(lines[i] for i in ids))
    if needle not in haystack:
        out["reason"] = "quote_not_found"
        return out
    out["verified"] = True
    return out


def _check_item(item: dict, fact_id: str, lines: dict, covered: set, counts: dict,
                need_two_lines: bool = False) -> None:
    """Annotate one {value, cites} item in place (on our own copy)."""
    item["fact_id"] = fact_id
    item["cites"] = [verify_cite(c, lines) for c in item["cites"]]
    counts["cites_total"] += len(item["cites"])
    good = [c for c in item["cites"] if c["verified"]]
    counts["cites_verified"] += len(good)
    for c in good:
        covered.update(c["lines"])

    if not item["cites"]:
        reason = "missing_cites"
    elif len(good) < len(item["cites"]):
        reason = next(c["reason"] for c in item["cites"] if not c["verified"])
    elif need_two_lines and len({i for c in good for i in c["lines"]}) < 2:
        reason = "contradiction_one_side"
    else:
        reason = None
    item["citation_status"] = "verified" if reason is None else "citation_unverified"
    item["reason"] = reason
    if reason:
        counts["items_unverified"] += 1


def _medications_check(meds: dict) -> str:
    """listed / referenced_not_listed / none_required need at least one discharge
    fact (the drugs, or the cited statement); not_documented needs none;
    none_required is a single statement — anything beside it contradicts it."""
    n, status = len(meds["discharge"]), meds["discharge_status"]
    if status == "not_documented":
        return "items_on_not_documented" if n else "ok"
    if n == 0:
        return "status_without_items"
    if status == "none_required" and n > 1:
        return "drugs_with_none_required"
    return "ok"


def group_facts(wire: dict) -> dict:
    """The record_facts wire form -> the grouped form every later step uses
    (schemas.py explains both). Each FIELD_NAMES name must appear exactly once in
    field_status; otherwise fail closed — a missing field would render as "Not
    documented" and hide an omission (HAZ-07), a repeated one is ambiguous. The
    model's order of field_status is not checked; statements keep their order
    within a section, which is what gives them stable fact_ids."""
    names = [e["field"] for e in wire["field_status"]]
    if sorted(names) != sorted(FIELD_NAMES):
        raise StepError(FIELDS_INCOMPLETE)
    status = {e["field"]: e["status"] for e in wire["field_status"]}
    by_section: dict[str, list] = {}
    for f in wire["facts"]:
        by_section.setdefault(f["section"], []).append({"value": f["value"], "cites": f["cites"]})
    return {
        "fields": {n: {"status": status[n], "items": by_section.get(n, [])} for n in FIELD_NAMES},
        "medications": {"pre_admission": by_section.get("pre_admission", []),
                        "discharge": by_section.get("discharge", []),
                        "discharge_status": wire["discharge_status"]},
        "resus": wire["resus"],
        "documented_advice": by_section.get("documented_advice", []),
        "age_group": wire["age_group"],
        "contradictions": by_section.get("contradictions", []),
        "suspicious_text": wire["suspicious_text"],
    }


def validate_facts(inp: dict) -> dict:
    """{"facts": <record_facts object>, "lines": <line index>} ->
    {"facts": annotated copy, "uncited_lines": [...], "counts": {...}}

    The input facts are the record_facts wire form; the output facts are the
    grouped form (schemas.py)."""
    if not isinstance(inp, dict) or not isinstance(inp.get("lines"), dict) or "facts" not in inp:
        raise StepError("bad_input")
    lines = inp["lines"]
    if shape_errors(inp["facts"]):
        # Live, constrained decoding makes this impossible short of truncation
        # (which fails step 2 first). Here it guards fixture inputs. Fail closed.
        raise StepError("facts_shape_invalid")

    facts = group_facts(copy.deepcopy(inp["facts"]))   # never mutate the caller's object
    covered: set[str] = set()
    counts = {"cites_total": 0, "cites_verified": 0, "items_unverified": 0, "fields_inconsistent": 0,
              "medications_inconsistent": 0}

    for name in FIELD_NAMES:
        field = facts["fields"][name]
        for i, item in enumerate(field["items"]):
            _check_item(item, f"{name}.{i}", lines, covered, counts)
        # Status and items must agree. Flag, don't fix.
        if field["status"] == "not_documented" and field["items"]:
            field["field_check"] = "items_on_not_documented"
        elif field["status"] != "not_documented" and not field["items"]:
            field["field_check"] = "status_without_items"
        else:
            field["field_check"] = "ok"
        if field["field_check"] != "ok":
            counts["fields_inconsistent"] += 1

    meds = facts["medications"]
    for group in ("pre_admission", "discharge"):
        for i, item in enumerate(meds[group]):
            _check_item(item, f"medications.{group}.{i}", lines, covered, counts)
    # discharge_status and the discharge facts must agree. Flag, don't fix —
    # like field_check. (1 Oct 2026: S12 recorded "medically fit for discharge"
    # as a discharge fact under not_documented.)
    meds["medications_check"] = _medications_check(meds)
    if meds["medications_check"] != "ok":
        counts["medications_inconsistent"] += 1

    for i, item in enumerate(facts["documented_advice"]):
        _check_item(item, f"documented_advice.{i}", lines, covered, counts)
    for i, item in enumerate(facts["contradictions"]):
        _check_item(item, f"contradictions.{i}", lines, covered, counts, need_two_lines=True)

    # resus is one object with its own cites. A claimed form, discussion or status
    # needs a verified citation; step 4 forces documented_but_absent otherwise [A2].
    resus = facts["resus"]
    claims = (resus["form_or_discussion_documented"] or resus["status_documented"] != "not_documented"
              or resus["changed"] != "not_documented")
    if claims or resus["cites"]:
        _check_item(resus, "resus", lines, covered, counts)
    else:
        resus["fact_id"] = "resus"
        resus["citation_status"] = "verified"   # nothing claimed, nothing to verify
        resus["reason"] = None

    suspicious = []
    for i, cite in enumerate(facts["suspicious_text"]):
        checked = verify_cite(cite, lines)
        checked["fact_id"] = f"suspicious_text.{i}"
        counts["cites_total"] += 1
        if checked["verified"]:
            counts["cites_verified"] += 1
            covered.update(checked["lines"])
        suspicious.append(checked)
    facts["suspicious_text"] = suspicious

    # Coverage: non-blank lines no VERIFIED citation touches. An unverified cite
    # does not prove the line was read, so it does not count as coverage.
    uncited = [lid for lid, text in lines.items() if text.strip() and lid not in covered]

    return {"facts": facts, "uncited_lines": uncited, "counts": counts}
