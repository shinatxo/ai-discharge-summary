"""ADR-014 step 03a. Closed synthetic language for offline evaluation only.

Read the original physical lines before looking at the proposed facts. Every
sentence must have one supported interpretation in context. Unknown language,
ambiguous scope and unresolved conflicts are outside this first slice.
No case IDs, annotation files, generated answers or inference.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass

from .errors import StepError
from .guard import guard_input
from .schemas import FIELD_NAMES
from .validate import validate_facts, verify_cite

STEP = "validate_protected_facts"
RULES = "synthetic-03a-v4"
# Closed invented vocabularies by role. A team code cannot identify a
# subject. Unsupported polarity, placeholders and free names fail closed.
_TEAMS = frozenset({"Cedar", "Delta", "Opal"})
_EVENT = r"Amberloop"
_CONDITION = r"Bluefold"
_ITEM = r"(?:Vega|Lyric|Vireo|Lumina)"
_TASK = r"(?:Echoform|Nightwind)"
_INDEX = r"[JQ]"
_N = r"[1-9][0-9]{0,3}"


def _encoded(value) -> bytes:
    # JSON comparison also distinguishes booleans from integers.
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


@dataclass(frozen=True)
class Span:
    line: str
    column: int
    text: str

    def match(self, pattern):
        return re.fullmatch(pattern + r"\.", self.text)


def _sentences(lines):
    """Refuse skipped prefixes, tails and split sentences. Keep physical offsets."""
    first = True
    for lid, line in lines.items():
        pos = 0
        while pos < len(line):
            if line[pos] in " \t":
                pos += 1
                continue
            end = line.find(".", pos)
            if end < 0 or (end + 1 < len(line) and line[end + 1] not in " \t"):
                raise StepError("unsupported_source")
            span = Span(lid, pos, line[pos:end + 1])
            if first:
                if span.text != "SYNTHETIC.":
                    raise StepError("unsupported_source")
                first = False
            else:
                yield span
            pos = end + 1


def _inventory(lines):
    """Build independent evidence and null tasks. Never consume extraction data."""
    spans = list(_sentences(lines))
    slots, tasks, seen = [], [], set()
    # A step-3 cite has no column. Identical clauses on one line cannot
    # establish which occurrence the extractor meant.
    if len({(s.line, s.text) for s in spans}) != len(spans):
        raise StepError("ambiguous_source")

    def bind(span, section, role, **details):
        slots.append({"subject": subject, "role": role, "section": section,
                      "line": span.line, "start": span.column,
                      "end": span.column + len(span.text), "quote": span.text,
                      "details": details})

    def confirm(role):
        tasks.append({"subject": subject, "role": role, "value": None})

    def take(pattern):
        nonlocal i
        if i < len(spans) and (match := spans[i].match(pattern)):
            i += 1
            return match
        return None

    def team(pattern):
        match = take(pattern)
        if match is None:
            return None
        if match[1] not in _TEAMS:
            raise StepError("unsupported_source")
        return match[1]

    # Bare restart instructions in this grammar have distinct timing
    # contexts. Two holds in the same context make a bare restart unsafe.
    hold_timings = Counter()
    restart_timings = set()
    previous_restart_closed = None

    def interruption(item, amount):
        nonlocal previous_restart_closed
        hold = take(fr"Item ({_ITEM}) withheld (at discharge|during admission)")
        if not hold:
            confirm("continuation")
            return
        if hold[1] != item:
            raise StepError("ambiguous_source")
        timing = hold[2]
        section = "treatment" if timing == "during admission" else "instructions"
        bind(spans[i - 1], section, "hold", timing=timing)
        hold_timings[timing] += 1
        if timing == "during admission":
            if not take("Restart at discharge"):
                confirm("continuation")
                return
            bind(spans[i - 1], "instructions", "restart")
        else:
            condition = take(fr"Restart only after repeat Index ({_INDEX}) (>=|<=|>|<) ({_N}) is confirmed")
            if not condition:
                return  # Explicit disposition. No authority for a restart.
            bind(spans[i - 1], "instructions", "conditional", index=condition[1],
                 comparator=condition[2], threshold=int(condition[3]))
        restart_timings.add(timing)

        first_detail = len(slots)
        if dose := take(fr"Restart dose: ({_N}) tokens"):
            bind(spans[i - 1], "instructions", "restart_dose", amount=int(dose[1]))
        elif take("Restart dose: resume the previous dose"):
            bind(spans[i - 1], "instructions", "resume_prior", amount=amount, linked_role="prior")
        else:
            if take("Restart dose: unspecified"):
                bind(spans[i - 1], "instructions", "unspecified")
            confirm("dose")
        if freq := take(fr"Restart frequency: every ({_N}) hours"):
            bind(spans[i - 1], "instructions", "frequency", hours=int(freq[1]))
        else:
            confirm("frequency")
        if owner := team(r"Responsible prescriber: Team (.+)"):
            bind(spans[i - 1], "instructions", "prescriber", team=owner)
        else:
            confirm("prescriber")

        # With two distinct timings allow independent gaps, or a complete
        # new detail block after a closed one. Never attach loose details
        # to whichever item happened to come last.
        roles = [s["role"] for s in slots[first_detail:]]
        complete = roles == ["restart_dose", "frequency", "prescriber"]
        if previous_restart_closed is not None and roles:
            if not previous_restart_closed or not complete:
                raise StepError("ambiguous_source")
        previous_restart_closed = complete or roles == ["unspecified"]

    i = 0
    while i < len(spans):
        if match := take(fr"Admission for an? ({_EVENT}) episode"):
            subject = "event:" + match[1]
            bind(spans[i - 1], "presenting_complaint", "admission")
            for pattern, role in (
                (fr"({_CONDITION}) condition documented", "history"),
                (r"None documented", "undocumented"),
                (fr"Isolated ({_CONDITION}) marker of uncertain significance", "uncertain"),
                (fr"({_CONDITION}) condition explicitly excluded", "excluded"),
            ):
                if history := take("Past history: " + pattern):
                    bind(spans[i - 1], "diagnosis_background", role,
                         target=history[1] if history.groups() else None)
                    break
            # Silence leaves the status not_documented and creates no slot.
            # One history context per note. Multiple possibly conflicting
            # background statements need the future controlled conflict block.
            if any(s.startswith("event:") for s in seen):
                raise StepError("ambiguous_source")
            if action := take(fr"GP to review the ({_EVENT}) episode"):
                if action[1] != match[1]:
                    raise StepError("ambiguous_source")
                bind(spans[i - 1], "gp_actions", "gp_action")

        elif match := take(fr"Before admission: Item ({_ITEM}) ({_N}) tokens"):
            subject = "item:" + match[1]
            bind(spans[i - 1], "pre_admission", "prior", amount=int(match[2]))
            interruption(match[1], int(match[2]))

        elif match := take(fr"Discharge list: Item ({_ITEM}) ({_N}) tokens"):
            subject = "item:" + match[1]
            bind(spans[i - 1], "discharge", "listed_item", amount=int(match[2]))
            # A list entry may corroborate a separate group for this item.
            # _list_status checks duplicate entries and both source orders.
            continue

        elif match := take(fr"({_TASK}) check in ({_N}) weeks?"):
            prior_task = any(s.startswith("task:") for s in seen)
            subject = "task:" + match[1]
            bind(spans[i - 1], "follow_up", "follow_up", weeks=int(match[2]))
            for role, action, missing in (
                ("arrange", "arrange the check", "Arranging owner unspecified"),
                ("review", "review the result", "Result review owner unspecified"),
            ):
                owner = team(fr"Team (.+) to {action}")
                unknown = not owner and take(missing)
                if (owner or unknown) and prior_task:
                    raise StepError("ambiguous_source")
                if owner:
                    bind(spans[i - 1], "follow_up", role, team=owner)
                else:
                    if unknown:
                        bind(spans[i - 1], "follow_up", "unknown_" + role)
                    confirm(role)
        else:
            raise StepError("unsupported_source")

        if subject in seen:
            raise StepError("ambiguous_source")
        seen.add(subject)
    # A later group can supply a competing antecedent for an earlier instruction.
    if any(hold_timings[timing] != 1 for timing in restart_timings):
        raise StepError("ambiguous_source")
    if not slots:
        raise StepError("unsupported_source")
    return slots, tasks


def _list_status(slots):
    """Resolve item identities across whole groups, independent of source order."""
    items = {}
    for slot in slots:
        subject = slot["subject"]
        if subject.startswith("item:"):
            roles = items.setdefault(subject, {})
            if slot["role"] in roles:
                raise StepError("ambiguous_source")
            roles[slot["role"]] = slot["details"]

    if not any("listed_item" in roles for roles in items.values()):
        return "not_documented"

    for roles in items.values():
        entry = roles.get("listed_item")
        if "restart" not in roles:
            # A separate prior or hold cannot corroborate a list entry.
            # In particular, a conditional restart is not immediate authority.
            if entry and "prior" in roles:
                raise StepError("ambiguous_source")
            continue
        # Never borrow a value from the list to complete a partial instruction.
        dose = roles.get("restart_dose") or roles.get("resume_prior")
        if (not entry or not dose or entry["amount"] != dose["amount"]
                or "frequency" not in roles or "prescriber" not in roles):
            raise StepError("ambiguous_source")
    return "listed"


def _projection(lines, slots):
    """Derive a fresh step-3 projection using its own schema and citation code."""
    facts = [s for s in slots if s["section"] != "instructions"]
    sections = {s["section"] for s in facts}
    wire = {
        "field_status": [{"field": name, "status": "documented" if name in sections
                          else "not_documented"} for name in FIELD_NAMES],
        "facts": [{"section": s["section"], "value": s["quote"],
                   "cites": [{"lines": [s["line"]], "quote": s["quote"]}]} for s in facts],
        "discharge_status": _list_status(slots),
        "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                  "changed": "not_documented", "cites": []},
        "age_group": "not_documented", "suspicious_text": [],
    }
    result = validate_facts({"lines": lines, "facts": wire})
    if result["counts"]["items_unverified"]:
        raise StepError("unsupported_source")
    return result


def _same_statement(value, source):
    """Compare only the extracted value. The recognised source ends in one stop."""
    if type(value) is not str:
        return False
    value = re.sub(r"[ \t\r\n]+", " ", value.strip(" \t\r\n"))
    return value == source or value == source.removesuffix(".")


def _check_instructions(lines, slots, rows):
    """Check offline plan evidence separately from the step-3 medication list.

    Keep only the independently derived slots. Each claim has one exact
    citation, no side fields and the same value comparison as ordinary facts.
    """
    if type(rows) is not list:
        raise StepError("protected_shape")
    wanted = {(s["line"], s["quote"]) for s in slots if s["section"] == "instructions"}
    if len(rows) != len(wanted):
        raise StepError("missing_role" if len(rows) < len(wanted) else "unmapped")
    for row in rows:
        if (type(row) is not dict or row.keys() != {"value", "cites"}
                or type(row["cites"]) is not list or len(row["cites"]) != 1):
            raise StepError("protected_shape")
        cite = row["cites"][0]
        if (type(cite) is not dict or cite.keys() != {"lines", "quote"}
                or type(cite["lines"]) is not list or len(cite["lines"]) != 1
                or not verify_cite(cite, lines)["verified"]):
            raise StepError("unverified")
        key = (cite["lines"][0], cite["quote"])
        if key not in wanted:
            raise StepError("unmapped")
        wanted.remove(key)
        if not _same_statement(row["value"], cite["quote"]):
            raise StepError("unsupported_value")


def _compare(expected, actual):
    """Match by section and exact evidence. Check metadata even on empty channels."""
    if _encoded(expected) == _encoded(actual):
        return

    def groups(record):
        facts = record["facts"]
        for name in FIELD_NAMES:
            yield name, facts["fields"][name]["items"]
        for key in ("pre_admission", "discharge"):
            yield "medications." + key, facts["medications"][key]

    # Reordering statements inside a group changes positional IDs. Validate
    # those IDs first, then align by unique evidence without trusting a slot ID.
    aligned = json.loads(_encoded(actual))
    for (section, required), (_, rows) in zip(groups(expected), groups(aligned), strict=True):
        if type(rows) is not list:
            raise StepError("protected_shape")
        if len(rows) < len(required):
            raise StepError("missing_role")
        if len(rows) > len(required):
            raise StepError("unmapped")
        by_cite = {_encoded(row["cites"]): i for i, row in enumerate(required)}
        ordered = [None] * len(rows)
        for i, row in enumerate(rows):
            if row["fact_id"] != f"{section}.{i}":
                raise StepError("protected_shape")
            if row["citation_status"] != "verified" or row["reason"] is not None:
                raise StepError("unverified")
            position = by_cite.pop(_encoded(row["cites"]), None)
            if position is None:
                raise StepError("unmapped")
            canonical = required[position]
            if not _same_statement(row["value"], canonical["value"]):
                raise StepError("unsupported_value")
            ordered[position] = dict(row, fact_id=canonical["fact_id"], value=canonical["value"])
        rows[:] = ordered
    if _encoded(aligned) != _encoded(expected):
        raise StepError("protected_mismatch")


def validate_protected_facts(inp: dict) -> dict:
    """Bind the exact raw source, independent dispatch digest and annotated step 3.

    The returned plan is private in-memory data. Only summary() may be logged.
    """
    try:
        required = {"notes", "input_sha256", "guard", "validated"}
        if type(inp) is not dict or inp.keys() - {"job_id", "instructions"} != required:
            raise StepError("protected_shape")
        source = guard_input({"notes": inp["notes"]})
        if (inp["input_sha256"] != source["notes_sha256"]
                or _encoded(source) != _encoded(inp["guard"])):
            raise StepError("source_mismatch")
        if source["flags"]:
            raise StepError("unsupported_source")
        slots, tasks = _inventory(source["lines"])
        expected = _projection(source["lines"], slots)
        _compare(expected, inp["validated"])
        _check_instructions(source["lines"], slots, inp.get("instructions", []))
        plan = {"rules": RULES, "notes_sha256": source["notes_sha256"],
                "facts": expected["facts"], "slots": slots, "confirmations": tasks}
        plan["plan_sha256"] = hashlib.sha256(_encoded(plan)).hexdigest()
        # Keep the canonical content digest reproducible across offline runs.
        # The coordinator also checks the job and source against its own inputs.
        if "job_id" in inp:
            job = inp["job_id"]
            if type(job) is not str or not job:
                raise StepError("protected_shape")
            plan["job_id"] = job
            plan["handoff_sha256"] = _handoff(job, plan["plan_sha256"])
        return plan
    except (KeyError, TypeError, ValueError, IndexError):
        raise StepError("protected_shape") from None


def _handoff(job_id, digest):
    return hashlib.sha256(_encoded([job_id, digest])).hexdigest()


def summary(plan: dict) -> dict:
    """Build metadata from trusted fields only, never echo a caller's values."""
    keys = {"rules", "notes_sha256", "facts", "slots", "confirmations"}
    binding = {"job_id", "handoff_sha256"}
    if (type(plan) is not dict or plan.keys() - binding != keys | {"plan_sha256"}
            or plan["rules"] != RULES or type(plan["slots"]) is not list
            or type(plan["confirmations"]) is not list):
        raise StepError("stale_plan")
    digest = hashlib.sha256(_encoded({k: plan[k] for k in keys})).hexdigest()
    if plan["plan_sha256"] != digest:
        raise StepError("stale_plan")
    if binding & plan.keys():
        job = plan.get("job_id")
        if type(job) is not str or not job or plan.get("handoff_sha256") != _handoff(job, digest):
            raise StepError("stale_plan")
    return {"rules": RULES, "slot_count": len(plan["slots"]),
            "confirmation_count": len(plan["confirmations"]), "plan_sha256": digest}
