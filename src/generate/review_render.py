"""The review gate's content rules and re-render (W10; ADR-013). Pure code: no AWS, no
model, never the notes.

This module is deliberately OUTSIDE the `pipeline` package. `pipeline_version` hashes the
.py files directly in that package, so nothing here moves it. It calls the package's
rendering code unchanged — `assemble.assemble_clinical` (8a) and `render.assemble_part_c`
— on the structured units and templates the worker stored in ResultsTable (ADR-009 (c)).

One part of 8b is repeated here rather than called: the PART C marking and banner
(`assemble._bundle`, steps 4 of its numbered list). 8b cannot be called, because it needs
the line-indexed notes for the safety-net gate and the review function never has them.
`render()` on the unedited units must therefore reproduce the released documents byte for
byte; `generated()` checks that on every request and fails closed with
`rerender_mismatch` when it does not hold (for example when `orchestrate.scrub` cleared a
quote that 8a printed).

What does NOT run on an edited unit: the notes-anchored safety-net gate
(`safety_net_gate.check`). An edited 5b is the clinician's own advice (ADR-009 (c): the
responsible clinician decides what advice a patient is given). The structural half still
runs: PART A's advice field must be readable, and PART C must carry the pinned line.

W10 follow-ups (ADR-013, "The review follow-ups, PR A"): every required block is located
from the decision that made it, the "Held back" pointer included (`held_pointers`); a block
a review can change must end where the rendered one ends (`ENDING_BLOCKS`, `has_block`);
the documents must show the advice the view records (`advice_shown`); and no string a
caller typed is hashed before it is known to be encodable (`encodable`).
After Codex round 1 on PR #24: a required block is never found inside another one, and
only where it qualifies (`occurrences`, `location_order`, `missing_block`); and a stored 5a
edit and stored advice are held to the rules in force (`stored_5a`, `stored_advice`).

After Codex re-check 1 on PR #24: the blocks are placed by SEARCH, not first fit — a text
qualifies when an arrangement of all its required blocks exists (`arrange`); and a stored
final text is judged by the path that made it (`stored_final`).

Fixed codes (ReviewError.code): rerender_mismatch, render_failed, placeholder_unfilled,
advice_not_readable, pinned_line_missing, block_not_found, edit_invalid,
marks_unresolved, status_contradicts_entries, clinician_note_in_part_c,
required_block_missing.
"""

from __future__ import annotations

import bisect
import difflib
import hashlib
import json
import re

from pipeline import assemble as AS
from pipeline import render as RN
from pipeline import safety_net as SN
from pipeline import validate as VL
from pipeline.compose import A_HEADINGS, B_HEADINGS
from pipeline.compose_patient import BOXES as BOXES_7
from pipeline.errors import StepError
from pipeline.reconcile import active_where_none_documented, failsafe_marked
from pipeline.safety_net_gate import _ADVICE_HEADING, advice_block

UNIT_5A = "reconcile_medications"
UNIT_5B = "select_safety_net"
STEP_UNITS = (UNIT_5A, UNIT_5B)
DOCS = ("part_a", "part_b", "part_c")
UNITS = STEP_UNITS + DOCS
# The ResultsTable attribute (and status-endpoint name) of each document.
DOC_ATTRIBUTE = {"part_a": "summary", "part_b": "gp_letter", "part_c": "patient"}

VALUE_FIELDS = ("drug", "tag", "dose", "route", "frequency", "previous_dose", "previous_frequency")
MARK_CONFLICT, MARK_INFERRED, MARK_UNVERIFIED = "notes_disagree", "inferred", "unverified"
CLINICIAN_STATES = ("confirmed", "edited", "added")

MAX_ENTRIES = 60
MAX_FIELD_CHARS = 120
MAX_ADVICE_CHARS = 4000
MAX_DOCUMENT_CHARS = 60_000
# Never in a clinician-typed 5a field or 5b advice: square brackets are the pipeline's
# mark for a note to the reviewing clinician (render.py), braces are its placeholders.
_FORBIDDEN = re.compile(r"[\[\]{}]")
_PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")
_BANNER_OPENING = AS.C_BANNER.split("—", 1)[0].rstrip()      # "[DRAFT FOR CLINICIAN REVIEW"

# A discharge status that says there are no discharge medicines to list cannot stand
# beside an active entry: 5a's own rule, reconcile.active_where_none_documented.
# ... and the one status that says there IS a list cannot stand over no entry at all.
STATUS_NEEDS_ENTRY = "listed"
REASON_ACTIVE, REASON_EMPTY = "active_entry_under_no_list", "listed_without_entries"

# Blocks a whole-document edit may not remove or alter (CSO, 4 Dec 2026; Codex round 1,
# finding 3, and the ruling on its list). ONE CLASS: text that code renders from an
# attested step unit or straight from the notes' structured facts, and the fixed lines
# that are completed in the patient record, not here. Names are fixed words, safe in a
# refusal. Not in the class: the "(source not verified — check the notes)" marks and
# "Not documented" in prose and header fields, which the review exists to resolve.
BLOCK_PINNED, BLOCK_TRANSLATION = "pinned_line", "translation_header"
BLOCK_CONFLICTS, BLOCK_RESUS = "contradictions", "resuscitation_status"
BLOCK_MEDS, BLOCK_SAFETY_NET, BLOCK_LANGUAGE = "medications", "safety_net", "language_line"
BLOCK_HELD, BLOCK_IDENTIFIERS = "held_back", "identifiers_line"
BLOCK_RE, BLOCK_SIGN_OFF = "re_line", "sign_off"
BLOCK_NAMES = (BLOCK_IDENTIFIERS, BLOCK_RE, BLOCK_LANGUAGE, BLOCK_TRANSLATION, BLOCK_CONFLICTS,
               BLOCK_RESUS, BLOCK_HELD, BLOCK_MEDS, BLOCK_PINNED, BLOCK_SAFETY_NET, BLOCK_SIGN_OFF)
# The blocks whose content a review can change (5a re-renders the medicines box, 5b the
# safety-net block, in A, B and C). Each must END where the rendered one ends (the author's
# ruling of 11 Dec 2026): without that, the current block is also the first lines of a longer
# EARLIER one, and a draft from before the edit, sent again as a hand edit, restored what the
# edit removed (Codex round 1 on PR #23, P1 1). The other blocks are fixed for a generation.
ENDING_BLOCKS = (BLOCK_MEDS, BLOCK_SAFETY_NET)

# Section keys a `changed` summary may name (fixed words; never text).
SECTION_HEADER, SECTION_CONFLICTS = "header", "contradictions"
SECTION_KEYS = tuple(dict.fromkeys(
    (SECTION_HEADER, SECTION_CONFLICTS) + A_HEADINGS + B_HEADINGS + RN.ORDER))


class ReviewError(Exception):
    """A refusal with a fixed code. `detail` holds indices and field names only."""

    def __init__(self, code: str, detail: dict | None = None):
        super().__init__(code)
        self.code, self.detail = code, detail or {}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(obj) -> str:
    """The content hash of a step unit: canonical JSON (sorted keys, no spaces)."""
    return sha256_text(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def _has_control(text: str, allow_newline: bool) -> bool:
    return any((ord(c) < 32 and not (allow_newline and c == "\n")) or ord(c) == 127 for c in text)


def encodable(text: str) -> bool:
    """False for a string UTF-8 cannot encode: one that holds a lone surrogate. JSON carries
    a surrogate as an escape and json.loads accepts it, so every string a caller typed is
    held to this BEFORE it is hashed or stored: the refusal is the bad field's own
    (edit_invalid), never an exception out of sha256_text (W10 follow-ups, follow-up 7)."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


# --- 5a: the reconciliation as review content ---------------------------------------------

def entry_marks(e: dict) -> list[str]:
    """The marks 8a / 8b print on a generated entry (assemble.med_line, render.medicine_line)."""
    marks = []
    if e.get("conflict"):
        marks.append(MARK_CONFLICT)
    if e.get("basis") == "inferred_from_dh":
        marks.append(MARK_INFERRED)
    # A fail-safe block is a mark whatever the citation_status beside it (CSO, 10 Dec
    # 2026): the page prints the fail-safe's wording on that entry, so the gate holds it.
    if e.get("citation_status") != "verified" or failsafe_marked(e):
        marks.append(MARK_UNVERIFIED)
    return marks


def _clean(value):
    if value is None:
        return None
    value = value.strip()
    return value or None


def entry_values(e: dict) -> dict:
    prev = e.get("previous") or {}
    return {"drug": _clean(e.get("drug")), "tag": e.get("tag"), "dose": _clean(e.get("dose")),
            "route": _clean(e.get("route")), "frequency": _clean(e.get("frequency")),
            "previous_dose": _clean(prev.get("dose")), "previous_frequency": _clean(prev.get("frequency"))}


def generated_5a(recon: dict) -> dict:
    """5a's stored output -> review content: one row per entry, in order."""
    return {"discharge_status": recon["discharge_status"],
            "entries": [dict(entry_values(e), entry_id=e["entry_id"], marks=entry_marks(e), clinician=None)
                        for e in recon["reconciliation"]]}


def unresolved(content: dict) -> list[int]:
    return [i for i, e in enumerate(content["entries"]) if e["marks"]]


def status_conflict(content: dict) -> dict | None:
    """How a discharge status contradicts its list, or None. The class is every status
    against every kind of list (CSO, 4 Dec 2026):
      none_required / not_documented  say there is nothing to list: refused beside an
                                      ACTIVE entry (any tag but stopped / withheld) —
                                      PART C would say "no medicines are needed" and print
                                      a medicine under it;
      listed                          says there is a list: refused over NO entry — an
                                      empty list under "listed" is ambiguous, and the
                                      clinician chooses none_required or not_documented;
      referenced_not_listed           contradicts nothing: a pointer to a separate list
                                      can stand beside entries, or beside none."""
    status, entries = content["discharge_status"], content["entries"]
    # The pipeline's one function for this half (CSO, 10 Dec 2026, R2): the rule that
    # refuses 5a here is the rule that prints the "disagree" note in A, B and C.
    active = active_where_none_documented(status, entries)
    if active:
        return {"reason": REASON_ACTIVE, "entries": active}
    if status == STATUS_NEEDS_ENTRY and not entries:
        return {"reason": REASON_EMPTY, "entries": []}
    return None


def check_5a(content: dict) -> None:
    """The two things 5a's final content may never hold, however it was reached (accept or
    edit): an entry still marked, and a status that contradicts its list."""
    if unresolved(content):
        raise ReviewError("marks_unresolved", {"entries": unresolved(content)})
    conflict = status_conflict(content)
    if conflict:
        raise ReviewError("status_contradicts_entries", conflict)


def _field_error(index: int, field: str) -> ReviewError:
    return ReviewError("edit_invalid", {"entry": index, "field": field})


def _text_field(raw, index: int, field: str, required: bool):
    if raw is None:
        if required:
            raise _field_error(index, field)
        return None
    if not isinstance(raw, str) or len(raw) > MAX_FIELD_CHARS or _has_control(raw, False) \
            or _FORBIDDEN.search(raw) or not encodable(raw):
        raise _field_error(index, field)
    value = _clean(raw)
    if required and value is None:
        raise _field_error(index, field)
    return value


def apply_5a_edit(generated: dict, payload) -> dict:
    """The clinician's edit of the medicines list -> review content.

    payload: {"discharge_status", "entries": [{"entry_id" (a generated id, or null for an
    added entry), drug, tag, dose, route, frequency, previous_dose, previous_frequency,
    "confirmed"}]} — the FINAL list, in order. A generated entry that is left out is
    removed. A generated entry sent back with its values unchanged stays as generated; if
    it carries a mark it must come with "confirmed": true, or the edit is refused
    (marks_unresolved): every marked entry is confirmed, changed or removed."""
    if not isinstance(payload, dict) or set(payload) != {"discharge_status", "entries"}:
        raise ReviewError("edit_invalid", {"field": "edit"})
    status, rows = payload["discharge_status"], payload["entries"]
    # Types first, everywhere: a list or an object in a field must never reach a lookup.
    if not isinstance(status, str) or status not in AS.MED_STATUSES:
        raise ReviewError("edit_invalid", {"field": "discharge_status"})
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise ReviewError("edit_invalid", {"field": "entries"})
    by_id = {e["entry_id"]: e for e in generated["entries"]}
    seen, out, unconfirmed = set(), [], []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not set(row) <= set(VALUE_FIELDS) | {"entry_id", "confirmed"}:
            raise _field_error(i, "entry")
        values = {f: _text_field(row.get(f), i, f, required=(f == "drug")) for f in VALUE_FIELDS if f != "tag"}
        values["tag"] = row.get("tag")
        if not isinstance(values["tag"], str) or values["tag"] not in AS.TAG_WORD:
            raise _field_error(i, "tag")
        if "confirmed" in row and not isinstance(row["confirmed"], bool):
            raise _field_error(i, "confirmed")
        entry_id = row.get("entry_id")
        if entry_id is not None and not isinstance(entry_id, str):
            raise _field_error(i, "entry_id")
        if entry_id is None:
            out.append(dict(values, entry_id=None, marks=[], clinician="added"))
            continue
        if entry_id not in by_id or entry_id in seen:
            raise _field_error(i, "entry_id")
        seen.add(entry_id)
        g = by_id[entry_id]
        if any(values[f] != g[f] for f in VALUE_FIELDS):
            out.append(dict(values, entry_id=entry_id, marks=[], clinician="edited"))
        elif not g["marks"]:
            out.append(dict(g))
        elif row.get("confirmed") is True:
            out.append(dict(g, marks=[], clinician="confirmed"))
        else:
            unconfirmed.append(i)
    if unconfirmed:
        raise ReviewError("marks_unresolved", {"entries": unconfirmed})
    content = {"discharge_status": status, "entries": out}
    check_5a(content)
    return content


def stored_5a(generated: dict, stored) -> dict:
    """A STORED 5a edit, held to the rules in force exactly as a fresh request would be
    (Codex round 1 on PR #24, P1 1). The stored content is turned back into the edit a
    clinician would send for it and put through `apply_5a_edit`: the types, each text field
    (its length, its characters, that it can be encoded), the tags and the status, every
    generated entry confirmed, changed or removed, and `check_5a`. What comes out must be the
    stored content to the letter; anything else is not content this function would store."""
    if not isinstance(stored, dict) or set(stored) != {"discharge_status", "entries"} \
            or not isinstance(stored["entries"], list):
        raise ReviewError("edit_invalid", {"field": "edit"})
    rows = []
    for i, e in enumerate(stored["entries"]):
        # Only what is needed to rebuild the edit is asked for here. An entry with any other
        # key, or without its marks, is refused below: it is not what comes back out.
        if not isinstance(e, dict) or not set(VALUE_FIELDS) | {"entry_id", "clinician"} <= set(e):
            raise _field_error(i, "entry")
        row = dict({f: e[f] for f in VALUE_FIELDS}, entry_id=e["entry_id"])
        if e["clinician"] == "confirmed":
            row["confirmed"] = True
        rows.append(row)
    content = apply_5a_edit(generated, {"discharge_status": stored["discharge_status"], "entries": rows})
    if content != stored:
        raise ReviewError("edit_invalid", {"field": "edit"})
    return content


def stored_advice(stored) -> str | None:
    """STORED advice, held to the rules in force: null (the draft's own advice), or a string
    that `clean_advice` accepts and returns unchanged. Anything else — false, a list, an
    object, text this function would not store — is refused (Codex round 1, P1 1 and P2 5)."""
    if stored is None:
        return None
    if not isinstance(stored, str) or clean_advice(stored) != stored:
        raise ReviewError("edit_invalid", {"field": "advice"})
    return stored


def recon_for_render(stored: dict, content: dict) -> dict:
    """Review content -> the 5a shape 8a and the PART C box read. A generated entry the
    clinician did not touch is passed as stored. An entry the clinician confirmed, edited
    or added is passed with no mark fields set, so the unchanged renderers print it
    without a mark: the stored content keeps what the model wrote and what was done."""
    by_id = {e["entry_id"]: e for e in stored["reconciliation"]}
    entries = []
    for i, e in enumerate(content["entries"]):
        if e["clinician"] is None:
            entries.append(by_id[e["entry_id"]])
            continue
        prev = {"dose": e["previous_dose"], "frequency": e["previous_frequency"]}
        entries.append({"entry_id": e["entry_id"] or f"clinician.{i}", "drug": e["drug"], "tag": e["tag"],
                        "dose": e["dose"], "route": e["route"], "frequency": e["frequency"],
                        "previous": prev if (prev["dose"] or prev["frequency"]) else None,
                        "conflict": False, "basis": "clinician", "citation_status": "verified"})
    return dict(stored, discharge_status=content["discharge_status"], reconciliation=entries)


def changed_5a(generated: dict, final: dict) -> dict:
    index = {e["entry_id"]: i for i, e in enumerate(generated["entries"])}
    kept = {e["entry_id"] for e in final["entries"] if e["entry_id"] is not None}
    edited = []
    for e in final["entries"]:
        if e["clinician"] == "edited":
            g = generated["entries"][index[e["entry_id"]]]
            edited.append({"entry": index[e["entry_id"]], "fields": [f for f in VALUE_FIELDS if e[f] != g[f]]})
    return {"kind": "reconciliation",
            "entries_before": len(generated["entries"]), "entries_after": len(final["entries"]),
            "edited": sorted(edited, key=lambda x: x["entry"]),
            "added": sum(1 for e in final["entries"] if e["clinician"] == "added"),
            "removed": sorted(i for eid, i in index.items() if eid not in kept),
            "confirmed": sorted(index[e["entry_id"]] for e in final["entries"] if e["clinician"] == "confirmed"),
            "status_changed": generated["discharge_status"] != final["discharge_status"]}


# --- 5b: the safety-net advice -------------------------------------------------------------

def generated_advice(sn: dict) -> str:
    """The advice above the pinned line, as PART C shows it (5b's verified quotes)."""
    return "\n".join(a["quote"] for a in sn.get("advice") or [])


def clean_advice(raw) -> str:
    if not isinstance(raw, str) or len(raw) > MAX_ADVICE_CHARS or _has_control(raw, True) \
            or _FORBIDDEN.search(raw) or not encodable(raw):
        raise ReviewError("edit_invalid", {"field": "advice"})
    return "\n".join(line.rstrip() for line in raw.strip().split("\n"))


def safety_net_for_render(stored: dict, advice: str | None) -> dict:
    """advice None -> 5b's stored unit. Otherwise the clinician's advice, with the pinned
    line kept: PART C always carries it (CSO, 1 Oct 2026), and A / B show it under its
    label as 5b does on the documented route."""
    if advice is None:
        return stored
    pinned = stored["pinned_line"]
    if not advice:
        return dict(stored, part_ab=pinned, part_c=pinned)
    return dict(stored, part_ab=advice + "\n\n" + SN.AB_PINNED_LABEL + "\n" + pinned,
                part_c=advice + "\n\n" + pinned)


# How 5b prints a documented quote in PART A and PART B (safety_net.select_safety_net and its
# _span): `- "<quote>" [L007]`, or `- "<quote>" [L007–L009]` for a quote across lines — the first
# and the last line id, joined by an en dash. PART C prints the quote bare. The line id is the
# pipeline's own (validate._LINE_ID, the id step 3 verifies a citation against); nothing else may
# stand in the brackets (Codex round 1 on PR #24, P2 4).
_ID = VL._LINE_ID.pattern.lstrip("^").rstrip("$")
_CITED = re.compile(r'- "(.*)" \[' + _ID + "(?:–" + _ID + r")?\]")


def advice_shown(rendered: dict, pinned: str, advice_text: str, *, edited: bool) -> bool:
    """True when every document SHOWS the advice the view records as `advice_text` (Codex
    re-check 3 on PR #22, finding 1; the author's rulings of 6 and 11 Dec 2026). The view
    says what the advice is in one field and prints it in three documents; a clinician who
    confirms 5b is shown the documents. They must be the same advice:

      PART A and PART B   the safety-net block is its heading and then: the pinned line
                          alone, exactly when there is no advice; otherwise the advice
                          lines, a blank line, the label line and the pinned line. A line of
                          the draft's own advice is `- "<quote>" [<line ids>]` and the quote
                          is the advice line; a line the clinician typed is printed as typed.
      PART C              the advice section is its heading and then: the pinned line alone,
                          exactly when there is no advice; otherwise the advice lines, a
                          blank line and the pinned line.

    The blocks are read where `render` located them. Matching ignores space at the ends of
    a line, as `locate` does. A draft's citation must have 5b's syntax (_CITED); WHICH lines
    it cites is not compared: the view does not carry them."""
    want = [line.strip() for line in advice_text.split("\n")] if advice_text else []
    for doc in DOCS:
        found = [b["lines"] for b in rendered["required"][doc] if b["block"] == BLOCK_SAFETY_NET]
        if len(found) != 1:
            return False
        body = [line.strip() for line in found[0][1:]]
        tail = ["", pinned] if doc == "part_c" else ["", SN.AB_PINNED_LABEL, pinned]
        if not want:
            if body != [pinned]:
                return False
            continue
        if len(body) != len(want) + len(tail) or body[len(want):] != tail:
            return False
        shown = body[:len(want)]
        if doc != "part_c" and not edited:
            cited = [_CITED.fullmatch(line) for line in shown]
            shown = [m.group(1) if m else None for m in cited]
        if shown != want:
            return False
    return True


def content_5b(sn: dict) -> dict:
    return {"part_ab": sn["part_ab"], "part_c": sn["part_c"]}


def changed_5b(generated: str, final: str) -> dict:
    return {"kind": "safety_net", "advice_changed": generated != final,
            "lines_before": len(generated.split("\n")) if generated else 0,
            "lines_after": len(final.split("\n")) if final else 0}


# --- the re-render --------------------------------------------------------------------------

def inputs_from(units: dict, templates: dict, generated_on: str) -> tuple[dict, dict]:
    """ResultsTable's stored units and templates -> (8a's input, step 7's output), the same
    wiring as orchestrate._coordinate."""
    try:
        return ({"facts": units["facts"], "flags": units["flags"],
                 "language": units["evidence"].get("language") or [], "resus": units["resus"],
                 "reconciliation": units["reconciliation"], "safety_net": units["safety_net"],
                 "composition": templates["composition"], "generated_on": generated_on},
                templates["patient"])
    except (KeyError, TypeError, AttributeError):
        raise ReviewError("render_failed") from None


class Located(list):
    """The document's own lines where a block was located. `start` is the index of the first."""
    start = -1


def _overlaps(start: int, end: int, taken) -> bool:
    return any(start < e and s < end for s, e in taken)


def occurrences(doc_lines: list[str], block_lines: list[str], *, taken=(), ends: bool = False,
                exact: bool = False) -> list[int]:
    """Where a block QUALIFIES in a document: the start of every run of lines that
      - is the block (ignoring space at the ends of a line, or to the letter with `exact`);
      - for a block that must end (`ends`), is followed by a blank line or by the end of the
        text. The ending is part of choosing the place: a run that reads as the block and
        does not end is not the block, and an earlier one never hides a later one that is;
      - lies wholly outside `taken`, the (start, end) spans of other required blocks. A
        required block is never found inside another one: a model-written 5a value can hold a
        line break, and advice is typed, so the medicines box and the safety-net block can
        carry lines that read as some other block (Codex round 1 on PR #24, P1 2 and P1 3)."""
    want = list(block_lines) if exact else [line.strip() for line in block_lines]
    n, out = len(want), []
    for i in range(len(doc_lines) - n + 1):
        have = doc_lines[i:i + n] if exact else [line.strip() for line in doc_lines[i:i + n]]
        if have != want:
            continue
        if ends and not (i + n == len(doc_lines) or blank(doc_lines[i + n])):
            continue
        if not _overlaps(i, i + n, taken):
            out.append(i)
    return out


def locate(doc_lines: list[str], block_lines: list[str], *, taken=(), ends: bool = False,
           exact: bool = False) -> Located | None:
    """ONE block by itself: the document's OWN lines at the FIRST place it qualifies (see
    `occurrences`), or None. Matching ignores space at the ends of a line (a step-7 box
    section may carry some) unless `exact`. The review function places blocks TOGETHER, with
    `arrange`; this and `has_lines` / `has_block` answer for a single block and are kept for
    the tests that hold those answers."""
    at = occurrences(doc_lines, block_lines, taken=taken, ends=ends, exact=exact)
    if not at:
        return None
    found = Located(doc_lines[at[0]:at[0] + len(block_lines)])
    found.start = at[0]
    return found


def location_order(blocks: list[dict]) -> list[int]:
    """The order in which `arrange` gives a document's required blocks their places (each the
    earliest place that leaves an arrangement for those after it), as indices into `blocks`:
    the medicines box, then the safety-net block, then the rest as listed.

    Why those two first: they are the two required blocks that carry free text (5a's values,
    one of which can hold a line break when the model wrote it; advice a clinician typed). A
    copy of another block can sit inside one of them and nowhere else that code renders. Each
    is located whole, by its full text, and every block after it is refused a place inside
    it. Why the box before the safety-net block: the box comes first in PART A, B and C, so a
    copy of the safety-net block inside the box is passed over, and a copy of the box inside
    typed advice comes after the real box. (Document order for every block would mean
    repeating 8a's layout here.)"""
    first = {BLOCK_MEDS: 0, BLOCK_SAFETY_NET: 1}
    return sorted(range(len(blocks)), key=lambda k: (first.get(blocks[k]["block"], 2), k))


def _share_lines(a: str, b: str) -> bool:
    """The one pair of required blocks that share a line by definition: PART C's pinned line
    is the last line of PART C's advice section."""
    return {a, b} == {BLOCK_PINNED, BLOCK_SAFETY_NET}


def _rides(blocks: list[dict], exact: list[bool]) -> set[int]:
    """The blocks that can never be the reason there is no arrangement: PART C's pinned line,
    when it is the last line of PART C's advice section (it always is: that is what the pinned
    line is). Wherever the section stands, the pinned line can stand on its last line. So it
    is left out when asking whether the blocks still to be placed CAN be placed; it takes its
    own turn, like any block, when the places are chosen."""
    out = set()
    for k, b in enumerate(blocks):
        if b["block"] != BLOCK_PINNED:
            continue
        for j, o in enumerate(blocks):
            if o["block"] != BLOCK_SAFETY_NET or len(o["lines"]) < len(b["lines"]):
                continue
            tail = o["lines"][-len(b["lines"]):]
            same = tail == b["lines"] if exact[k] and exact[j] else \
                [line.strip() for line in tail] == [line.strip() for line in b["lines"]]
            if same:
                out.add(k)
    return out


def _disjoint(candidates: list[list[int]], sizes: list[int]) -> bool:
    """Can every block be given one of its candidate places (sorted starts; a block's places
    all have its size) so that no two overlap? Exact, by the least end reachable for each SET
    of blocks placed left to right: 2^m sets of m blocks, each extended by one bisection."""
    m = len(candidates)
    least_end = {0: 0}
    for placed in range(1 << m):
        if placed not in least_end:
            continue
        after = least_end[placed]
        for j in range(m):
            if placed >> j & 1:
                continue
            i = bisect.bisect_left(candidates[j], after)
            if i < len(candidates[j]):
                end = candidates[j][i] + sizes[j]
                both = placed | (1 << j)
                if end < least_end.get(both, end + 1):
                    least_end[both] = end
    return (1 << m) - 1 in least_end


def arrange(doc_lines: list[str], blocks: list[dict], *, exact=True) -> list[int] | None:
    """THE RULE for where required blocks stand (the author's ruling of 12 Dec 2026; Codex
    re-check 1 on PR #24, P1 2): a text qualifies when there is an ARRANGEMENT — a qualifying
    place for every block (`occurrences`: its lines, and its ending if it must end) with no
    two places overlapping. One exemption: PART C's pinned line stands on the last line of
    PART C's advice section. Returns the start of each block's place, in the blocks' own
    order, or None when there is no arrangement.

    Taking each block's first place in a fixed order is NOT the rule: it refuses a text in
    which the first place that reads as the medicines box is a quotation inside the advice
    section, although the real box stands further down.

    WHICH arrangement, when there is more than one: the first in `location_order` — the
    medicines box at the earliest place that still leaves an arrangement for the rest, then
    the safety-net block likewise, and so on. It is the arrangement first fit finds whenever
    first fit finds one, so nothing that was located before is located elsewhere now. The
    places are places in `doc_lines`; the lines a caller keeps are the document's own.

    The search is exact and bounded. Each choice is checked by asking whether the blocks
    still to be placed can be placed (`_can_place`): first fit answers yes at once in an
    ordinary text; otherwise the blocks that have a place clear of every other block's places
    are set aside (they can always take it), and the e that are left are settled by
    `_disjoint` in at most 2^e × e steps. e is 0 where no text reads as two blocks at once,
    and can never pass the number of required blocks in a document (19 at most)."""
    n = len(blocks)
    how = list(exact) if isinstance(exact, (list, tuple)) else [exact] * n
    size = [len(b["lines"]) for b in blocks]
    places = [occurrences(doc_lines, b["lines"], ends=b["ends"], exact=e) for b, e in zip(blocks, how)]
    rides = _rides(blocks, how)
    order = location_order(blocks)
    chosen: dict[int, int] = {}

    def taken_for(k: int) -> list[tuple[int, int]]:
        return [(s, s + size[j]) for j, s in chosen.items() if not _share_lines(blocks[k]["block"], blocks[j]["block"])]

    def _can_place(rest: list[int]) -> bool:
        rest = [k for k in rest if k not in rides]
        free = {k: [s for s in places[k] if not _overlaps(s, s + size[k], taken_for(k))] for k in rest}
        if not all(free.values()):
            return False
        spans, first_fit = [], True                      # first fit: the ordinary text
        for k in rest:
            s = next((s for s in free[k] if not _overlaps(s, s + size[k], spans)), None)
            if s is None:
                first_fit = False
                break
            spans.append((s, s + size[k]))
        if first_fit:
            return True
        tangled = [k for k in rest
                   if not any(not _overlaps(s, s + size[k], [(t, t + size[j]) for j in rest if j != k for t in free[j]])
                              for s in free[k])]
        return _disjoint([free[k] for k in tangled], [size[k] for k in tangled])

    for at, k in enumerate(order):
        for s in places[k]:
            if _overlaps(s, s + size[k], taken_for(k)):
                continue
            chosen[k] = s
            if _can_place(order[at + 1:]):
                break
            del chosen[k]
        else:
            return None
    return [chosen[k] for k in range(n)]


def fused_blocks(blocks: list[dict]) -> list[tuple[str, str]]:
    """The pairs (x, y) of different blocks where the last lines of x are the first lines of y.
    Only such a pair can stand in a text overlapping WITHOUT one lying inside the other. No
    block this code renders is one of a pair (tests/test_review_render.py holds that for the
    fixture renders); `missing_block` relies on it for which block it names."""
    out = []
    for x in blocks:
        for y in blocks:
            if x is y or _share_lines(x["block"], y["block"]):
                continue
            if any(x["lines"][-n:] == y["lines"][:n] for n in range(1, min(len(x["lines"]), len(y["lines"])))):
                out.append((x["block"], y["block"]))
    return out


def missing_block(doc_lines: list[str], required: list[dict]) -> str | None:
    """None when a final text holds every required block (there is an arrangement: `arrange`,
    with every block's lines to the letter). Otherwise the ONE block the refusal names:

      the first block, in the view's order, that has no place of its own — no qualifying place
      that is not inside a qualifying place of another required block (PART C's pinned line on
      the last line of its advice section excepted).

    Why the sentence is true of that block ("The {block} is missing or changed. Put it back
    exactly as it was ..."): nowhere in the text does it stand as a block. Either its lines
    are not there, or do not end as they must, or every place they stand is inside another
    block — the copy of a pointer inside the medicines box is the box's text; the quotation of
    the box inside typed advice is advice. Putting the block back as it was gives it a place.

    Why there is always such a block when there is no arrangement: if every block had a place
    of its own, those places would be an arrangement. Two of them could only overlap by one
    lying inside the other (`fused_blocks`: no block's last lines are another's first), and
    then the inner one would not be a place of its own.

    The last line of this function is for a set of blocks of which that is not true. None is
    rendered. It keeps the answer single: the first block, in the order located, that cannot
    be given a place once the blocks before it have theirs.

    What is NOT refused: a copy inside a SECOND copy of a block that the clinician pasted
    elsewhere. An arrangement exists; the second copy is free text. That is the recorded
    residual of 4 Dec 2026 (a second list elsewhere in the text)."""
    if arrange(doc_lines, required) is not None:
        return None
    size = [len(b["lines"]) for b in required]
    places = [occurrences(doc_lines, b["lines"], ends=b["ends"], exact=True) for b in required]
    for k, block in enumerate(required):
        others = [(t, t + size[j]) for j, o in enumerate(required)
                  if j != k and not _share_lines(block["block"], o["block"]) for t in places[j]]
        if not any(not any(t <= s and s + size[k] <= e for t, e in others) for s in places[k]):
            return block["block"]
    order = location_order(required)
    return next(required[k]["block"] for at, k in enumerate(order)
                if arrange(doc_lines, [required[j] for j in order[:at + 1]]) is None)


def has_lines(doc_lines: list[str], block_lines: list[str]) -> bool:
    """True when the block is in the document verbatim: every line of it, whole, in order
    and next to each other. Text added to the end of one of its lines is not verbatim."""
    n = len(block_lines)
    return any(doc_lines[i:i + n] == block_lines for i in range(len(doc_lines) - n + 1))


def held_pointers(comp: dict) -> dict[str, list[str]]:
    """The headings under which 8a prints the "Held back" pointer, per document, in the
    order it prints them. DERIVED from step 6's decision, never found by reading what 8a
    printed (W10 follow-ups, follow-up 2): a heading that step 6 says was held back
    (a `section_held_back` check) and that has no section.

    This REPEATS 8a's condition (`assemble.build_clinical` computes `held_heads` inline
    and `_render_sections` applies `not secs and h in held_headings`), because neither can
    be called for this alone. tests/test_review_render.py runs the real 8a over every shape
    of composition and fails when the two part."""
    held = {(c["part"], c["heading"]) for c in comp["checks"] if c.get("check") == "section_held_back"}
    have = {(s["part"], s["heading"]) for s in comp["sections"]}
    return {part: [h for h in headings if (part, h) in held and (part, h) not in have]
            for part, headings in (("part_a", A_HEADINGS), ("part_b", B_HEADINGS))}


def blank(line: str) -> bool:
    """Empty, or spaces only: the one meaning of "blank", at render and in a final text.
    (PART C's case: step 7's box section is the token and may carry space around it.)"""
    return line.strip(" ") == ""


def has_block(doc_lines: list[str], block: dict) -> bool:
    """True when ONE required block is in a document by itself: verbatim and, for a block
    that must end, followed by a blank line or by the end of the text. Any one such place
    is enough: a second, conflicting list elsewhere in the text is not refused here (the
    recorded residual of 4 Dec 2026). A final text is judged by `missing_block`, which also
    keeps the blocks apart."""
    return bool(occurrences(doc_lines, block["lines"], ends=block["ends"], exact=True))


def _block(doc_lines: list[str], block_lines: list[str]) -> dict:
    n = len(block_lines)
    hits = [i for i in range(len(doc_lines) - n + 1) if doc_lines[i:i + n] == block_lines]
    if len(hits) != 1:
        raise ReviewError("block_not_found")
    return {"start_line": hits[0], "end_line": hits[0] + n}


def render(inputs: dict, step7: dict) -> dict:
    """8a, then PART C as 8b assembles it, then the 8b checks that need no notes. Returns
    {part_a, part_b, part_c, banner, c_body, warnings, blocks, required}. `blocks` are the
    line ranges (0-based, end exclusive) of the two step units inside PART A. `required`
    names, per document, the fixed safety blocks its final text must keep: each
    {block, lines (the document's own), ends (must a blank line or the end follow it),
    start (the index of its first line in the document; PART C's without the banner)}.
    They are placed together, by `arrange`: no block inside another."""
    try:
        clinical = AS.assemble_clinical(inputs)
        part_a, part_b = clinical["part_a"], clinical["part_b"]
        comp, recon, sn = inputs["composition"], inputs["reconciliation"], inputs["safety_net"]
        # 8b step 4, repeated (see the module docstring).
        unverified_a = {s["section_id"] for s in comp["sections"] if s.get("unverified_fact_ids")}
        marked = dict(step7)
        marked["sections"] = [
            dict(s, text=s["text"].rstrip() + "\n" + AS.C_UNVERIFIED_NOTE)
            if s["heading"] not in BOXES_7 and set(s["source_ids"]) & unverified_a else s
            for s in step7["sections"]]
        c_body = RN.assemble_part_c(marked, recon, sn, inputs["language"])
        warnings = clinical["warnings"] + AS.warnings_c(comp, step7, recon)
        n_c = sum(1 for w in warnings if w["part"] == "C")
        banner = AS.C_BANNER.format(n=n_c, s="" if n_c == 1 else "s")
        part_c = banner + "\n\n" + c_body
        meds_block = [AS.label("medications")] + AS.meds_box_a(recon).split("\n")
        advice_lines = [AS.label("safety_net")] + sn["part_ab"].split("\n")
        conflicts = AS.conflict_block(AS.contradictions(inputs["facts"], inputs["flags"]))
        audience = step7["audience"]
        header = RN.translation_header(inputs["language"], audience)
        language = AS.language_line(inputs["language"])
        resus_box = inputs["resus"]["rendered"]
        resus_in_b = clinical["resus_in_b"]["shown"]
        meds_b = AS.label("medications") + "\n" + AS.meds_box_b(recon)
        meds_c = RN.HEADINGS[audience]["medicines"] + "\n" + RN.medicines_box(recon)
        advice_c = RN.HEADINGS[audience]["safety_net"] + "\n" + sn["part_c"]
        pointers = held_pointers(comp)
    except StepError as exc:
        raise ReviewError("render_failed", {"step_code": exc.code}) from None
    except (KeyError, TypeError, AttributeError, ValueError):
        raise ReviewError("render_failed") from None

    if any(_PLACEHOLDER.search(d) for d in (part_a, part_b, part_c)):
        raise ReviewError("placeholder_unfilled")
    if (len(_ADVICE_HEADING.findall(part_a)) != 1
            or " ".join(advice_block(part_a).split()) != " ".join(sn["part_ab"].split())):
        raise ReviewError("advice_not_readable")
    if sn["pinned_line"] not in (SN.ADULT_LINE, SN.PAEDIATRIC_LINE) or sn["pinned_line"] not in c_body:
        raise ReviewError("pinned_line_missing")
    a_lines = part_a.split("\n")
    doc_lines = {"part_a": a_lines, "part_b": part_b.split("\n"), "part_c": c_body.split("\n")}
    # What each document renders from an attested step unit, from the notes' structured
    # facts, or as a fixed line completed in the record. None = this generation does not
    # render it (no language need, no conflict, the box not shown in B ...).
    expected = {
        "part_a": [(BLOCK_IDENTIFIERS, AS.IDENTIFIERS_LINE), (BLOCK_LANGUAGE, language),
                   (BLOCK_CONFLICTS, conflicts), (BLOCK_RESUS, resus_box),
                   (BLOCK_MEDS, "\n".join(meds_block)), (BLOCK_SAFETY_NET, "\n".join(advice_lines))],
        "part_b": [(BLOCK_RE, AS.B_RE), (BLOCK_CONFLICTS, conflicts),
                   (BLOCK_RESUS, resus_box if resus_in_b else None),
                   (BLOCK_MEDS, meds_b), (BLOCK_SAFETY_NET, "\n".join(advice_lines)),
                   (BLOCK_SIGN_OFF, "\n".join(AS.B_SIGN_OFF))],
        "part_c": [(BLOCK_TRANSLATION, header), (BLOCK_MEDS, meds_c),
                   (BLOCK_PINNED, sn["pinned_line"]), (BLOCK_SAFETY_NET, advice_c)],
    }
    required = {}
    for doc, blocks in expected.items():
        lines_of = doc_lines[doc]
        # (name, the block's lines, are they matched to the letter). The pointer to the
        # resuscitation box, with its heading, is derived from step 6's decision like every
        # block above it; its two lines are matched to the letter, as 8a prints them.
        wanted = [(name, text.split("\n"), False) for name, text in blocks if text is not None]
        wanted += [(BLOCK_HELD, [AS.label(heading), AS.HELD_BACK_LINE], True) for heading in pointers.get(doc, [])]
        # Placed by search (`arrange`): an arrangement of all of them, or the render is closed
        # — code should have rendered each one, apart from the others: fail closed, never
        # unprotected. The lines kept are the document's own at each place.
        blocks = [{"block": name, "lines": block_lines, "ends": name in ENDING_BLOCKS}
                  for name, block_lines, _exact in wanted]
        starts = arrange(lines_of, blocks, exact=[exact for _name, _lines, exact in wanted])
        if starts is None:
            raise ReviewError("block_not_found")
        located = [dict(block, lines=lines_of[at:at + len(block["lines"])], start=at)
                   for block, at in zip(blocks, starts)]
        # A pointer that is there and was not derived closes the render too: never fewer
        # protected pointers than the document shows. Counted as they are located: the line
        # to the letter, and not where it stands inside another required block (there it is
        # that block's text — a medicine value that holds the line — and protected with it).
        if doc in pointers:
            others = [(b["start"], b["start"] + len(b["lines"])) for b in located if b["block"] != BLOCK_HELD]
            shown = [i for i, line in enumerate(lines_of)
                     if line == AS.HELD_BACK_LINE and not _overlaps(i, i + 1, others)]
            if len(shown) != len(pointers[doc]):
                raise ReviewError("block_not_found")
        required[doc] = located
    return {"part_a": part_a, "part_b": part_b, "part_c": part_c, "banner": banner, "c_body": c_body,
            "warnings": warnings, "required": required,
            "blocks": {UNIT_5A: _block(a_lines, meds_block), UNIT_5B: _block(a_lines, advice_lines)}}


def generated(item_docs: dict, item_hashes: dict, units: dict, templates: dict, generated_on: str) -> dict:
    """Re-render the unedited units and require the released documents back, byte for
    byte and by hash. Anything else is rerender_mismatch: the stored units are not what
    the documents were made from, so no edit may be propagated from them."""
    inputs, step7 = inputs_from(units, templates, generated_on)
    try:
        out = render(inputs, step7)
    except ReviewError:
        raise ReviewError("rerender_mismatch") from None
    for doc in DOCS:
        if out[doc] != item_docs.get(doc) or sha256_text(out[doc]) != item_hashes.get(doc):
            raise ReviewError("rerender_mismatch")
    return out


# --- documents -------------------------------------------------------------------------------

def final_document(doc: str, rendered: dict, text) -> str:
    """The text a document review releases. `text` None = accepted as rendered. PART C is
    released WITHOUT its draft banner, and never with a note to the clinician in it: a
    square bracket anywhere in PART C's final text is refused (render.py: square-bracketed
    lines and notes are addressed to the reviewing clinician, not the patient).

    A whole-document edit may change the prose and the header fields, but not the blocks
    in `rendered["required"]`: what code renders from an attested step unit (the medicines
    box and the safety-net block in A, B and C — those change through 5a and 5b, which
    re-render all three), what it renders from the notes' structured facts (the
    contradictions block, the RESUSCITATION STATUS box and the line that points to it,
    the LANGUAGE line and the translation header), and the fixed lines completed in the
    patient record (the identifiers line, PART B's "Re:" line and sign-off). Each must
    still be there verbatim, as whole lines (required_block_missing). A document that
    needs one of them changed is rejected and written by hand.

    The two blocks a review can change (ENDING_BLOCKS: the medicines box and the safety-net
    block) must also END where the rendered one ends: the line after the block is blank, or
    the text ends there. A line typed directly under one, or the blank line under it
    deleted, is required_block_missing: the block's end is part of the block.

    And the blocks must all be there TOGETHER, each apart from the others (missing_block,
    arrange): lines that read as a block and stand inside the medicines box or the safety-net
    block are that block's text. The order of the blocks in the text is free."""
    if text is None:
        final = rendered["c_body"] if doc == "part_c" else rendered[doc]
    else:
        if not isinstance(text, str) or len(text) > MAX_DOCUMENT_CHARS or _has_control(text, True) \
                or _PLACEHOLDER.search(text) or not encodable(text):
            raise ReviewError("edit_invalid", {"field": "text"})
        final = text
        if doc == "part_c" and final.startswith(rendered["banner"]):
            final = final[len(rendered["banner"]):].lstrip("\n")
        final = final.rstrip() + "\n"
    # Every check below is on the text that would be released — after the banner is gone.
    if not final.strip():
        raise ReviewError("edit_invalid", {"field": "text"})
    if doc == "part_c" and (_BANNER_OPENING in final or "[" in final or "]" in final):
        raise ReviewError("clinician_note_in_part_c")
    final_lines = final.split("\n")
    missing = missing_block(final_lines, rendered["required"][doc])
    if missing is not None:
        raise ReviewError("required_block_missing", {"block": missing})
    return final


_AS_RENDERED, _EDITED = "accepted_unchanged", "edited"     # review_record's two words for a released text


def stored_final(doc: str, rendered: dict, action: str, text) -> str:
    """A STORED final text, judged by the path that made it (the author's ruling of 12 Dec
    2026; Codex re-check 1 on PR #24, P1 1). The check on load must accept everything this
    function stores, and it stores what no clinician could send:

      accepted_unchanged   the RENDERED text. It may hold what a typed edit may not: a
                           character the model wrote (a tab in a medicine), more characters
                           than an edit may have. It is re-derived — `final_document` with
                           no text, which keeps the required-block and PART C checks — and
                           the stored text must be it, to the letter.
      edited               the canonical form the edit path stores: what was typed, without
                           PART C's banner, with space at the end taken off and ONE final
                           newline added by the server. So a text typed at the limit is
                           stored one character over it. The stored text less that newline
                           is put through `final_document` as the edit it came from (the
                           limit, the characters, the blocks, PART C's rules), and what
                           comes back must be the stored text. And it is not the rendered
                           text: that would have been recorded as accepted_unchanged.

    Anything else — another action, a value that is not a string — is refused."""
    if not isinstance(text, str):
        raise ReviewError("edit_invalid", {"field": "text"})
    if action == _AS_RENDERED:
        ok = text == final_document(doc, rendered, None)
    elif action == _EDITED:
        # text[:-1]: without the newline the server added. (A text that does not end with one
        # cannot come back equal: final_document always ends its result with a newline.)
        ok = final_document(doc, rendered, text[:-1]) == text and text != generated_body(doc, rendered)
    else:
        ok = False
    if not ok:
        raise ReviewError("edit_invalid", {"field": "text"})
    return text


def generated_body(doc: str, rendered: dict) -> str:
    """What `final_document` is compared with to tell accepted_unchanged from edited: the
    rendered text, and for PART C the text below the banner (ADR-013)."""
    return rendered["c_body"] if doc == "part_c" else rendered[doc]


def _section_labels() -> dict[str, str]:
    labels = {AS.label(h): h for h in A_HEADINGS + B_HEADINGS}
    labels[AS.CONFLICT_HEAD] = SECTION_CONFLICTS
    labels["RESUSCITATION STATUS"] = "resuscitation_status"
    for audience in RN.AUDIENCES:
        labels.update({title: key for key, title in RN.HEADINGS[audience].items()})
    return labels


def changed_document(doc: str, generated_text: str, final_text: str) -> dict:
    """Counts and fixed section keys — never a line of text."""
    labels = _section_labels()
    before, after = generated_text.split("\n"), final_text.split("\n")
    keys, key = [], SECTION_HEADER
    for line in before:
        key = labels.get(line.strip(), key)
        keys.append(key)
    added = removed = 0
    sections = set()
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        removed += i2 - i1
        added += j2 - j1
        sections.update(keys[i1:i2] or [keys[max(i1 - 1, 0)]])
    out = {"kind": "document", "lines_before": len(before), "lines_after": len(after),
           "lines_added": added, "lines_removed": removed,
           "sections_changed": [k for k in SECTION_KEYS if k in sections]}
    if doc == "part_c":
        out["banner_removed"] = True
    return out
