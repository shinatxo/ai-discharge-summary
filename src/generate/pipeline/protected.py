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
from dataclasses import dataclass

from .errors import StepError
from .guard import guard_input
from .schemas import FIELD_NAMES
from .validate import validate_facts

STEP = "validate_protected_facts"
RULES = "synthetic-03a-v1"
_NAME = (r"(?!(?:Unknown|None|Unassigned|Unspecified|Missing|Not|Pending|Unclear|Unconfirmed|"
         r"Unallocated|Nobody|Unavailable|Unidentified|Undecided|Unresolved|Tbd|Tbc|Nil|Null|Other)\b)"
         r"[A-Z][a-z]{1,31}")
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

    i = 0
    while i < len(spans):
        if match := take(fr"Admission for an? ({_NAME}) episode"):
            subject = "event:" + match[1]
            bind(spans[i - 1], "presenting_complaint", "admission")
            for pattern, role in (
                (fr"({_NAME}) condition documented", "history"),
                (r"None documented", "undocumented"),
                (fr"Isolated ({_NAME}) marker of uncertain significance", "uncertain"),
                (fr"({_NAME}) condition explicitly excluded", "excluded"),
            ):
                if history := take("Past history: " + pattern):
                    bind(spans[i - 1], "diagnosis_background", role,
                         target=history[1] if history.groups() else None)
                    break
            else:
                raise StepError("unsupported_source")
            # One history context per note. Multiple possibly conflicting
            # background statements need the future controlled conflict block.
            if any(s.startswith("event:") for s in seen):
                raise StepError("ambiguous_source")
            if action := take(fr"GP to review the ({_NAME}) episode"):
                if action[1] != match[1]:
                    raise StepError("ambiguous_source")
                bind(spans[i - 1], "gp_actions", "gp_action")

        elif match := take(fr"Before admission: Item ({_NAME}) ({_N}) tokens"):
            subject = "item:" + match[1]
            bind(spans[i - 1], "pre_admission", "prior", amount=int(match[2]))
            if hold := take(fr"Item ({_NAME}) withheld (at discharge|during admission)"):
                if hold[1] != match[1]:
                    raise StepError("ambiguous_source")
                bind(spans[i - 1], "discharge", "hold", timing=hold[2])
                if hold[2] == "during admission":
                    if not take("Restart at discharge"):
                        raise StepError("unsupported_source")
                    bind(spans[i - 1], "discharge", "restart")
                else:
                    condition = take(fr"Restart only after repeat Index ([A-Z]) (>=|<=|>|<) ({_N}) is confirmed")
                    if not condition:
                        raise StepError("unsupported_source")
                    bind(spans[i - 1], "discharge", "conditional", index=condition[1],
                         comparator=condition[2], threshold=int(condition[3]))
                if dose := take(fr"Restart dose: ({_N}) tokens"):
                    bind(spans[i - 1], "discharge", "restart_dose", amount=int(dose[1]))
                elif take("Restart dose: resume the previous dose"):
                    bind(spans[i - 1], "discharge", "resume_prior", amount=int(match[2]),
                         linked_role="prior")
                else:
                    if take("Restart dose: unspecified"):
                        bind(spans[i - 1], "discharge", "unspecified")
                    confirm("dose")
                if freq := take(fr"Restart frequency: every ({_N}) hours"):
                    bind(spans[i - 1], "discharge", "frequency", hours=int(freq[1]))
                else:
                    confirm("frequency")
                if owner := take(fr"Responsible prescriber: Team ({_NAME})"):
                    bind(spans[i - 1], "discharge", "prescriber", team=owner[1])
                else:
                    confirm("prescriber")
            else:
                confirm("continuation")

        elif match := take(fr"({_NAME}) check in ({_N}) weeks?"):
            subject = "task:" + match[1]
            bind(spans[i - 1], "follow_up", "follow_up", weeks=int(match[2]))
            for role, action, missing in (
                ("arrange", "arrange the check", "Arranging owner unspecified"),
                ("review", "review the result", "Result review owner unspecified"),
            ):
                if owner := take(fr"Team ({_NAME}) to {action}"):
                    bind(spans[i - 1], "follow_up", role, team=owner[1])
                else:
                    if take(missing):
                        bind(spans[i - 1], "follow_up", "unknown_" + role)
                    confirm(role)
        else:
            raise StepError("unsupported_source")

        if subject in seen:
            raise StepError("ambiguous_source")
        seen.add(subject)
    if not slots:
        raise StepError("unsupported_source")
    return slots, tasks


def _projection(lines, slots):
    """Derive a fresh step-3 projection using its own schema and citation code."""
    sections = {s["section"] for s in slots}
    wire = {
        "field_status": [{"field": name, "status": "documented" if name in sections
                          else "not_documented"} for name in FIELD_NAMES],
        "facts": [{"section": s["section"], "value": s["quote"],
                   "cites": [{"lines": [s["line"]], "quote": s["quote"]}]} for s in slots],
        "discharge_status": "listed" if "discharge" in sections else "not_documented",
        "resus": {"form_or_discussion_documented": False, "status_documented": "not_documented",
                  "changed": "not_documented", "cites": []},
        "age_group": "not_documented", "suspicious_text": [],
    }
    result = validate_facts({"lines": lines, "facts": wire})
    if result["counts"]["items_unverified"]:
        raise StepError("unsupported_source")
    return result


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
            if row["value"] != required[position]["value"]:
                raise StepError("unsupported_value")
            ordered[position] = dict(row, fact_id=required[position]["fact_id"])
        rows[:] = ordered
    if _encoded(aligned) != _encoded(expected):
        raise StepError("protected_mismatch")


def validate_protected_facts(inp: dict) -> dict:
    """Bind the exact raw source, independent dispatch digest and annotated step 3.

    The returned plan is private in-memory data. Only summary() may be logged.
    """
    try:
        if type(inp) is not dict or set(inp) != {"notes", "input_sha256", "guard", "validated"}:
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
        plan = {"rules": RULES, "notes_sha256": source["notes_sha256"],
                "facts": expected["facts"], "slots": slots, "confirmations": tasks}
        return {**plan, "plan_sha256": hashlib.sha256(_encoded(plan)).hexdigest()}
    except (KeyError, TypeError, ValueError, IndexError):
        raise StepError("protected_shape") from None


def summary(plan: dict) -> dict:
    """Build metadata from trusted fields only, never echo a caller's values."""
    keys = {"rules", "notes_sha256", "facts", "slots", "confirmations"}
    if (type(plan) is not dict or plan.keys() != keys | {"plan_sha256"}
            or plan["rules"] != RULES or type(plan["slots"]) is not list
            or type(plan["confirmations"]) is not list):
        raise StepError("stale_plan")
    digest = hashlib.sha256(_encoded({k: plan[k] for k in keys})).hexdigest()
    if plan["plan_sha256"] != digest:
        raise StepError("stale_plan")
    return {"rules": RULES, "slot_count": len(plan["slots"]),
            "confirmation_count": len(plan["confirmations"]), "plan_sha256": digest}
