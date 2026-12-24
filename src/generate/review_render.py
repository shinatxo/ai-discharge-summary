"""The review gate's content rules and re-render (W10; ADR-013). Pure code: no AWS, no
model, never the notes.

This module is deliberately OUTSIDE the `pipeline` package. `pipeline_version` hashes the
.py files directly in that package, so nothing here moves it. It calls the package's
rendering code — 8a's layout and PART C's, through the two side functions that also say
where each protected block stands (`assemble.clinical_with_spans`,
`render.part_c_with_spans`; their documents are `assemble.assemble_clinical`'s and
`render.assemble_part_c`'s, one layout each) — on the structured units and templates the
worker stored in ResultsTable (ADR-009 (c)).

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

W10 follow-ups (ADR-013, "The review follow-ups, PR A"): every required block is derived
from the decision that made it, the "Held back" pointer included (`held_pointers`); a block
a review can change must end where the rendered one ends (`ENDING_BLOCKS`); the documents
must show the advice the view records (`advice_shown`); and no string a caller typed is
hashed before it is known to be encodable (`encodable`).
After Codex round 1 on PR #24: a stored 5a edit and stored advice are held to the rules in
force (`stored_5a`, `stored_advice`). After re-check 1: a stored final text is judged by the
path that made it (`stored_final`).

After Codex re-check 2 on PR #24 — THE ANCHORED-BLOCK DESIGN (the author's ruling of 12 Dec
2026; the tripwire of re-check 1 fired). Three times a required block was SEARCHED FOR in
the rendered text and the search chose a place that was not the block. So:
  - at render NO block is searched for. The code that lays a document out says where it put
    each protected block; `render` checks that the lines at each reported place are the
    block's (`_anchored`: a self-check, never a search) and fails closed otherwise. PART C's
    pinned line is the last line of its advice section, derived from that section's place
    and never found by itself. (One count is kept, which only refuses: the medicines box and
    the safety-net block must each stand exactly once in a document — `_stands_once`; in
    PART A only until W10 PR B, in every document since);
  - a final text must hold the blocks to the letter IN THE RENDERED ORDER, each after the
    one before it ends (`missing_block`). The earliest place for each, in order, decides it
    exactly; there is no search for an arrangement.

W10 PR B — A VALUE THE DRAFT WROTE (ADR-013, "PR B: a value the draft wrote"; the author's
rules R1-R6 and rulings of 13 Dec 2026). The model writes values and prose, and a value it wrote
can hold what no clinician could have typed into the same box. So:
  - ONE function says what can be typed (`typed_faults`): a typed field or advice, and a value
    the draft wrote, are the same call. It refuses the flag wording too (`FLAG_WORDING`, one list
    built from the pipeline's own constants);
  - a generated 5a entry that fails carries the review's own mark (`MARK_NOT_TYPABLE`): never
    confirmed, only changed or removed. The draft's advice that fails cannot be accepted
    (`advice_faults`; the handler's `advice_not_typable`);
  - PART C's final text holds no square bracket and none of that wording (R4); a typed document
    may keep a tab, and another control character only where its draft holds it (R5);
  - the medicines box and the safety-net block stand once in EVERY document, counted outside the
    other of the two (R6): a draft whose model prose copies one is closed at load.
For the counts-only measurement, pure functions that take step outputs only: `generated_5a`,
`not_typable_fields`, `typed_faults`, `flag_wording_in`, `advice_faults`, `block_copies`,
`draft_controls`.

W10 PR B2 — THE VIEW'S SENTENCES AND LINE RANGES (ADR-013, "PR B2: the view's sentences and line
ranges"; S9 and S10 are the author's, 13 Dec 2026; the rulings on the plan and D, E and F on Codex
round 1 are of 14 Dec). What a final text must hold does not change. What a refusal says of it does
(`_named`): which block, by its place in the view's list; and, in a review where NEITHER STEP UNIT WAS
EVER CHANGED (ruling D), that the block is out of the order it was rendered in and between which two it
stood (S9), or that only its blank line is missing (S10). In any other review a refusal says exactly
what it said before: an earlier text may still hold what the clinician took out, and no S9 or S10 may
lead back to it. (What stands there outside the required blocks is free text, then as now: putting back
only the block a refusal names can let it through. Recorded in the ADR, not fixed.) And the view gives
each required block with its line range (`block_ranges`), so the screen names a block from its own first
line and searches for nothing.

Fixed codes (ReviewError.code): rerender_mismatch, render_failed, placeholder_unfilled,
advice_not_readable, pinned_line_missing, block_not_found, edit_invalid,
marks_unresolved, status_contradicts_entries, clinician_note_in_part_c,
required_block_missing. (`advice_not_typable` is raised by the handler, review_app.py.)
"""

from __future__ import annotations

import bisect
import difflib
import hashlib
import json
import re
import unicodedata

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
TEXT_FIELDS = tuple(f for f in VALUE_FIELDS if f != "tag")
# The keys of a medicines edit, and those one of its entries may hold.
LIST_EDIT_KEYS = ("discharge_status", "entries")
ROW_KEYS = VALUE_FIELDS + ("entry_id", "confirmed")
MARK_CONFLICT, MARK_INFERRED, MARK_UNVERIFIED = "notes_disagree", "inferred", "unverified"
# The review's own mark (W10 PR B, R2): an entry the draft wrote with something no clinician
# could have typed into the same box. Not one 8a / 8b print, so `entry_marks` does not give it:
# `generated_5a` adds it. It is never confirmed: the entry is changed or removed.
MARK_NOT_TYPABLE = "not_typable"
CLINICIAN_STATES = ("confirmed", "edited", "added")

MAX_ENTRIES = 60
MAX_FIELD_CHARS = 120
MAX_ADVICE_CHARS = 4000
MAX_DOCUMENT_CHARS = 60_000
# Never in a clinician-typed 5a field or 5b advice: square brackets are the pipeline's
# mark for a note to the reviewing clinician (render.py), braces are its placeholders.
_FORBIDDEN = re.compile(r"[\[\]{}]")
_PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")
# Unicode Bidi_Control. These can change the visual order of a dose or instruction.
# Ban the controls themselves, including in a draft accepted as written. Ordinary
# right-to-left text and the other format characters keep their existing rules.
_BIDI_CONTROL = re.compile(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")
_BANNER_OPENING = AS.C_BANNER.split("—", 1)[0].rstrip()      # "[DRAFT FOR CLINICIAN REVIEW"

# --- the flag wording (W10 PR B, R3; the author's rulings of 13 Dec 2026) ----------------------
# ONE list of the wording the pipeline adds to flag something for the reviewing clinician, built
# from the pipeline's own constants (imported, never edited: nothing here moves pipeline_version).
# It is held against two things only: a value (a typed 5a field or advice, and a value the draft
# wrote: `typed_faults`) and PART C's final text (`final_document`). Never against PART A or
# PART B, whose marks the review exists to resolve. So the list holds no text that a released
# PART C must keep.
#
# Each entry is (where the constant lives, the note with its outer bracket or parenthesis
# removed). MATCHING (`flag_wording_in`): LETTERS AND DIGITS ONLY, as `match_form` keeps them. The
# value and the note are both put in that one form, and the value holds the note when the note's
# form is a substring of the value's form.
def _bare(note: str) -> str:
    note = note.strip()
    if note[:1] in "[(":
        note = note[1:]
    if note[-1:] in "])":
        note = note[:-1]
    return note


FLAG_WORDING = tuple((name, _bare(note)) for name, note in (
    # PART C's notes (render.py): each names a gap to close before the leaflet is handed over
    ("render.NOTE_CONFLICT", RN.NOTE_CONFLICT),
    ("render.NOTE_INFERRED", RN.NOTE_INFERRED),
    ("render.NOTE_UNVERIFIED", RN.NOTE_UNVERIFIED),
    ("render.NOTE_FAILSAFE", RN.NOTE_FAILSAFE),
    ("render.NOTE_STATUS_DISAGREES", RN.NOTE_STATUS_DISAGREES),
    ("render.STATUS_LINES.not_documented", RN.STATUS_LINES["not_documented"]),
    ("render.STATUS_LINES.referenced_not_listed", RN.STATUS_LINES["referenced_not_listed"]),
    ("render.REVIEW_STATUS_LINES.not_documented", RN.REVIEW_STATUS_LINES["not_documented"]),
    ("render.REVIEW_STATUS_LINES.referenced_not_listed", RN.REVIEW_STATUS_LINES["referenced_not_listed"]),
    # PART A's and PART B's marks and notes (assemble.py)
    ("assemble.INFERRED_MARK", AS.INFERRED_MARK),
    ("assemble.STATUS_INCONSISTENT", AS.STATUS_INCONSISTENT),
    ("assemble.UNVERIFIED_MARK", AS.UNVERIFIED_MARK),
    ("assemble.FAILSAFE_MARK", AS.FAILSAFE_MARK),
    ("assemble.NOT_EXTRACTED", AS.NOT_EXTRACTED),
    ("assemble.NOTE_CONFLICT", AS.NOTE_CONFLICT),
    ("assemble.NOTE_INFERRED", AS.NOTE_INFERRED),
    ("assemble.NOTE_STATUS_DISAGREES", AS.NOTE_STATUS_DISAGREES),
    ("assemble.C_UNVERIFIED_NOTE", AS.C_UNVERIFIED_NOTE),
    ("assemble.C_BANNER", AS.C_BANNER.split("{", 1)[0]),      # the banner's opening: before its first placeholder
    # Taken in on the plan (ruling 4): the two status lines of the A / B medicines box that are
    # the twins of PART C's two above, and two notes assemble.py prints from another module.
    ("assemble.MED_STATUS.not_documented", AS.MED_STATUS["not_documented"]),
    ("assemble.MED_STATUS.referenced_not_listed", AS.MED_STATUS["referenced_not_listed"]),
    ("assemble.REVIEW_MED_STATUS.not_documented", AS.REVIEW_MED_STATUS["not_documented"]),
    ("assemble.REVIEW_MED_STATUS.referenced_not_listed", AS.REVIEW_MED_STATUS["referenced_not_listed"]),
    ("route.FLAGGED_NOT_QUOTED", AS.FLAGGED_NOT_QUOTED),
    ("compose.HELD_MARK", AS.HELD_MARK),
))

# EVERY OTHER STRING of render.py and assemble.py, written down BY ITS PLACE AND ITS EXACT VALUE,
# a table's members one by one, under its constant's reason (the author's ruling 2 on Codex
# re-check 1 on PR #25, 13 Dec 2026, about 18:50). Each constant: (the reason, {where in it: the
# string to the letter}). "" is the constant itself; "new" a dict's value under that key and
# "new:key" the key; "0" a tuple's first member; a set's member stands under itself.
#
# tests/test_review_values.py reads every module-level string of the two files (by itself, or as
# a key or a value in a tuple, a list, a set or a dict at any depth, or imported by name) and
# fails unless it is a constant the list was built from, to the letter, or is here with this
# very value. So a new string, a new member of a table, or a changed value fails until someone
# classifies it. There is NO exclusion by rule: a lower-case word may be an identifier or an
# instruction ("confirm"), and no rule tells them apart (until then one rule passed every
# lower-case identifier, and a table was excluded whole). Outside that test: a note written
# inline in a function body; a compiled pattern; a docstring.
_REQUIRED = "required block of PART A or PART B: it must stay in the document, and the list is never held against A or B"
_PATIENT = "wording for the patient (and the keys or shorthand it is looked up by), not a flag for the clinician"
_LABEL = "a title, heading or label (and the keys it is looked up by), not a note"
_KEY = "a key, an enum word or a block's name that code compares; no document prints it as a note"
_TOKEN = "a placeholder that code fills, and its key; its braces are refused in a value anyway"
FLAG_WORDING_EXCLUDED = {
    # --- render.py --------------------------------------------------------------------------------
    "render.AUDIENCES": (_KEY, {"0": "adult", "1": "parent_or_carer"}),
    "render.TITLES": (_LABEL, {
        "adult:key": "adult", "adult": "Your discharge information", "parent_or_carer:key": "parent_or_carer",
        "parent_or_carer": "Discharge information for parents and carers",
    }),
    "render.HEADINGS": (_LABEL, {
        "adult:key": "adult", "adult.why_in_hospital:key": "why_in_hospital",
        "adult.why_in_hospital": "Why you were in hospital", "adult.what_we_did:key": "what_we_did",
        "adult.what_we_did": "What we did", "adult.medicines:key": "medicines", "adult.medicines": "Your medicines",
        "adult.next_steps:key": "next_steps", "adult.next_steps": "What happens next",
        "adult.safety_net:key": "safety_net", "adult.safety_net": "Advice and getting help",
        "parent_or_carer:key": "parent_or_carer", "parent_or_carer.why_in_hospital:key": "why_in_hospital",
        "parent_or_carer.why_in_hospital": "Why your child was in hospital",
        "parent_or_carer.what_we_did:key": "what_we_did", "parent_or_carer.what_we_did": "What we did",
        "parent_or_carer.medicines:key": "medicines", 'parent_or_carer.medicines': "Your child's medicines",
        "parent_or_carer.next_steps:key": "next_steps", "parent_or_carer.next_steps": "What happens next",
        "parent_or_carer.safety_net:key": "safety_net", "parent_or_carer.safety_net": "Advice and getting help",
    }),
    "render.ORDER": (_KEY, {
        "0": "why_in_hospital", "1": "what_we_did", "2": "medicines", "3": "next_steps", "4": "safety_net",
    }),
    "render.BOX_TOKENS": (_TOKEN, {
        "medicines:key": "medicines", "medicines": "{{MEDICATIONS}}", "safety_net:key": "safety_net",
        "safety_net": "{{SAFETY_NET}}",
    }),
    "render.TRANSLATION_HEADER": ("required block of PART C: a released PART C must keep it (and the audiences' keys)", {
        "adult:key": "adult",
        "adult": "FOR TRANSLATION — do not hand to the patient untranslated. The notes record an interpreter or language need. Arrange a translated copy, or go through this leaflet with an interpreter, before it is given.",
        "parent_or_carer:key": "parent_or_carer",
        "parent_or_carer": "FOR TRANSLATION — do not hand to the parent or carer untranslated. The notes record an interpreter or language need. Arrange a translated copy, or go through this leaflet with an interpreter, before it is given.",
    }),
    "render.TAG_TEXT": (_PATIENT, {
        "new:key": "new", "new": "new medicine", "continued:key": "continued", "continued": "keep taking as before",
        "increased:key": "increased", "increased": "dose increased", "decreased:key": "decreased",
        "decreased": "dose lowered", "changed:key": "changed", "changed": "changed", "stopped:key": "stopped",
        "stopped": "stop taking this", "withheld:key": "withheld", "withheld": "do not take this for now",
    }),
    "render.WITH_PREVIOUS": (_KEY, {"0": "increased", "1": "decreased", "2": "changed"}),
    "render.NAME_ONLY": (_KEY, {"0": "stopped", "1": "withheld"}),
    "render.STATUS_LINES": ("the statuses' keys, and the statement for the patient under none_required; the two bracketed lines are on the list", {
        "not_documented:key": "not_documented", "referenced_not_listed:key": "referenced_not_listed",
        "none_required:key": "none_required",
        "none_required": "The notes say no medicines are needed on discharge.",
    }),
    "render.REVIEW_STATUS_LINES": (_PATIENT, {
        "not_documented:key": "not_documented", "referenced_not_listed:key": "referenced_not_listed",
        "none_required:key": "none_required", "none_required": "No medicines are needed on discharge.",
    }),
    "render.FREQUENCY": (_PATIENT, {
        "od:key": "od", "od": "once a day", "bd:key": "bd", "bd": "twice a day", "tds:key": "tds",
        "tds": "three times a day", "qds:key": "qds", "qds": "four times a day", "on:key": "on", "on": "at night",
        "nocte:key": "nocte", "nocte": "at night", "prn:key": "prn", "prn": "when needed", "mane:key": "mane",
        "mane": "in the morning",
    }),
    "render.ROUTE_OMIT": ("shorthand the renderer reads in a route, never printed", {
        "0": "oral", "1": "po", "2": "by mouth",
    }),
    "render.ROUTE": (_PATIENT, {
        "subcut:key": "subcut", "subcut": "injection under the skin", "sc:key": "sc",
        "sc": "injection under the skin", "s/c:key": "s/c", "s/c": "injection under the skin",
        "subcutaneous:key": "subcutaneous", "subcutaneous": "injection under the skin", "iv:key": "iv",
        "iv": "into a vein", "intravenous:key": "intravenous", "intravenous": "into a vein",
    }),
    "render.SPAN_TRANSLATION": (_KEY, {"": "translation_header"}),
    "render.SPAN_OF_BOX": (_KEY, {
        "medicines:key": "medicines", "medicines": "medications", "safety_net:key": "safety_net",
        "safety_net": "safety_net",
    }),
    # --- assemble.py --------------------------------------------------------------------------------
    "assemble.A_HEADINGS": (_KEY, {
        "0": "presenting_complaint", "1": "diagnosis", "2": "key_investigations", "3": "treatment",
        "4": "resuscitation_status", "5": "risk_assessment", "6": "medications", "7": "medication_conflicts",
        "8": "allergies", "9": "follow_up", "10": "gp_actions", "11": "safety_net", "12": "vte_assessment",
    }),
    "assemble.B_HEADINGS": (_KEY, {
        "0": "opening", "1": "admission_summary", "2": "diagnosis", "3": "resuscitation_status", "4": "medications",
        "5": "medication_conflicts", "6": "gp_actions", "7": "follow_up", "8": "pending_results", "9": "safety_net",
    }),
    "assemble.BOXES_6": (_TOKEN, {
        "medications:key": "medications", "medications": "{{MEDICATIONS}}",
        "resuscitation_status:key": "resuscitation_status", "resuscitation_status": "{{RESUS}}",
        "safety_net:key": "safety_net", "safety_net": "{{SAFETY_NET}}",
    }),
    "assemble.RESUS_CONFLICT_TEXT": (_REQUIRED + " (a line of the contradictions block; step 6 is told to write it too)", {
        "": "Notes conflict about resuscitation status — requires clarification.",
    }),
    "assemble.BOXES_7": (_TOKEN, {
        "medicines:key": "medicines", "medicines": "{{MEDICATIONS}}", "safety_net:key": "safety_net",
        "safety_net": "{{SAFETY_NET}}",
    }),
    "assemble.GUARD_RULES": ("the names of step 1's rules (the values are compiled patterns, never printed)", {
        "override_instructions:key": "override_instructions", "role_claim:key": "role_claim",
        "output_control:key": "output_control", "delimiter_markup:key": "delimiter_markup",
    }),
    "assemble.FIELD_NAMES": (_KEY, {
        "0": "age_sex", "1": "specialty", "2": "legal_status", "3": "weight", "4": "admission_date",
        "5": "discharge_date", "6": "presenting_complaint", "7": "diagnosis_primary", "8": "diagnosis_secondary",
        "9": "diagnosis_background", "10": "key_investigations", "11": "treatment", "12": "risk_assessment",
        "13": "allergies", "14": "follow_up", "15": "gp_actions", "16": "vte_assessment",
    }),
    "assemble.TITLE_A": (_LABEL, {"": "PART A — CLINICAL SUMMARY"}),
    "assemble.TITLE_B": (_LABEL, {"": "PART B — LETTER TO THE GP"}),
    "assemble.IDENTIFIERS_LINE": (_REQUIRED, {
        "": "PATIENT IDENTIFIERS: not extracted — confirm from the patient record",
    }),
    "assemble.NOT_DOCUMENTED": ("ordinary words a clinician may type in a field (a dose that is not documented)", {
        "": "Not documented",
    }),
    "assemble.HELD_BACK_LINE": (_REQUIRED, {
        "": "Held back — these facts concern resuscitation and are shown in the RESUSCITATION STATUS box.",
    }),
    "assemble.LANGUAGE_LINE": (_REQUIRED, {
        "": "LANGUAGE: the notes record an interpreter or language need ({ids}) — arrange an interpreter; the patient version is marked for translation.",
    }),
    "assemble.CONFLICT_HEAD": (_REQUIRED, {
        "": "NOTES CONFLICT — requires clarification before relying on these entries:",
    }),
    "assemble.B_DEAR": (_LABEL, {"": "Dear Colleague,"}),
    "assemble.B_RE": (_REQUIRED, {"": "Re: patient identifiers not extracted — confirm from the patient record"}),
    "assemble.B_SIGN_OFF": (_REQUIRED, {
        "0": "Yours sincerely,", "1": "[Responsible clinician — name, grade, contact — to be completed]",
    }),
    "assemble.SPAN_IDENTIFIERS": (_KEY, {"": "identifiers_line"}),
    "assemble.SPAN_LANGUAGE": (_KEY, {"": "language_line"}),
    "assemble.SPAN_CONFLICTS": (_KEY, {"": "contradictions"}),
    "assemble.SPAN_HELD": (_KEY, {"": "held_back"}),
    "assemble.SPAN_RE": (_KEY, {"": "re_line"}),
    "assemble.SPAN_SIGN_OFF": (_KEY, {"": "sign_off"}),
    "assemble.TAG_WORD": ("the tags' keys, and the word PART A and PART B print for each (NEW, STOPPED): a label, not a note", {
        "new:key": "new", "new": "NEW", "continued:key": "continued", "continued": "CONTINUED",
        "increased:key": "increased", "increased": "INCREASED", "decreased:key": "decreased",
        "decreased": "DECREASED", "changed:key": "changed", "changed": "CHANGED", "stopped:key": "stopped",
        "stopped": "STOPPED", "withheld:key": "withheld", "withheld": "WITHHELD",
    }),
    "assemble.MED_STATUS": ("the statuses' keys, and the statement for the GP under none_required; the other two lines are on the list", {
        "not_documented:key": "not_documented", "referenced_not_listed:key": "referenced_not_listed",
        "none_required:key": "none_required", "none_required": "No medicines required on discharge (as documented)",
    }),
    "assemble.REVIEW_MED_STATUS": ("the status keys and the clinician's statement for the GP under none_required", {
        "not_documented:key": "not_documented", "referenced_not_listed:key": "referenced_not_listed",
        "none_required:key": "none_required", "none_required": "No medicines required on discharge.",
    }),
    "assemble.MED_STATUSES": (_KEY, {
        "0": "listed", "1": "not_documented", "2": "referenced_not_listed", "3": "none_required",
    }),
    "assemble.B_NO_CHANGES": ("a statement for the GP in PART B's medicines box, not a flag", {
        "": "No changes to regular medicines.",
    }),
    "assemble.B_CONTINUED": ("a statement for the GP in PART B's medicines box, not a flag", {
        "": "Continued unchanged: {n} medicine{s} — full list in the discharge summary.",
    }),
    "assemble.HEADER_LABELS": (_LABEL, {
        "0.0": "age_sex", "0.1": "AGE / SEX", "1.0": "specialty", "1.1": "SPECIALTY", "2.0": "legal_status",
        "2.1": "LEGAL STATUS", "3.0": "weight", "3.1": "WEIGHT",
    }),
    "assemble.WARNING_KINDS": (_KEY, {
        "0": "unit_added", "1": "dose_outside_box", "2": "drug_not_in_cited_facts", "3": "cause_added",
        "4": "certainty_added", "5": "qualifier_dropped", "6": "test_term_added", "7": "diagnosis_unreached",
    }),
    "assemble.CONTRADICTION_KINDS": (_KEY, {
        "0": "resus_pointer", "1": "flagged", "2": "quotes", "3": "value_unverified",
    }),
    "assemble.KINDS_KEY": (_KEY, {"": "contradiction_kinds"}),
    "assemble.INPUT_KEYS_8A": (_KEY, {
        "composition": "composition", "facts": "facts", "flags": "flags", "generated_on": "generated_on",
        "language": "language", "reconciliation": "reconciliation", "resus": "resus", "safety_net": "safety_net",
    }),
    "assemble.INPUT_KEYS_8B": (_KEY, {
        "clinical": "clinical", "composition": "composition", "facts": "facts", "flags": "flags",
        "generated_on": "generated_on", "language": "language", "lines": "lines", "patient": "patient",
        "reconciliation": "reconciliation", "resus": "resus", "safety_net": "safety_net",
    }),
}


def excluded_strings() -> dict[str, tuple[str, str]]:
    """FLAG_WORDING_EXCLUDED, one string at a time: its place -> (its exact value, the reason)."""
    return {constant + ("." + where if where else ""): (value, reason)
            for constant, (reason, members) in FLAG_WORDING_EXCLUDED.items() for where, value in members.items()}


def nfkc(text: str) -> str:
    """Unicode's compatibility form: a full-width or small or vertical form of a character is
    the character. The bracket and brace check of the typed check, and the bracket check of
    PART C's final text, read this form, so "［" is a square bracket."""
    return unicodedata.normalize("NFKC", text)


def match_form(text: str) -> str:
    """THE form the flag-wording match reads: LETTERS AND DIGITS ONLY (the author's ruling 2 on
    Codex round 1 on PR #25, as revised on 13 Dec 2026 at about 18:00). It keeps the characters
    for which `str.isalnum()` is true after NFKC and casefold, in order, and nothing else.

    So the match ignores every other character, inside a word or between words: a space, a
    punctuation mark, a dash, a control character, a format character. "source not
    veri<U+001F>fied – check the notes" and "SOURCE-NOT-VERIFIED/CHECK THE NOTES" both read
    "sourcenotverifiedcheckthenotes". What is kept is judged AFTER the two steps, not before
    (Codex re-check 2 on PR #25): "™" is kept, as "tm", which NFKC makes of it; and U+0345, a
    combining mark, is kept as the Greek iota that casefold makes of it. (Only it and U+037A,
    which NFKC turns into a space and U+0345, are kept because of casefold alone.)

    Why the design and not a third patch. The first rule listed seven dashes and missed
    U+2011. The second removed format characters and folded Unicode's dashes and white space,
    and still let a note through with U+001F inside a word, because Python counts U+001C to
    U+001F, U+0085, the vertical tab and the form feed as white space. A list of what to
    ignore is never complete; what is KEPT is one closed rule.

    THE COST, recorded (ADR-013): a text that repeats a note's words in order, with only
    characters the match does not keep between them, is the note, and so is one in
    which that sequence starts or ends inside a longer word. It is refused in a value and in
    PART C's final text; S4, S5 and S7 stay true of that refusal.

    NOT SEEN, recorded as one class (the author's ruling 4 on Codex re-check 1, 13 Dec 2026):
    a character the match keeps, inserted into a note's wording or put in place of its letters.
    Look-alike letters of other scripts (Cyrillic, Greek); a digit for a letter; letters that
    look like a dash (U+30FC, U+4E00); a Latin letter with an accent; blank letters (the Hangul
    fillers U+115F, U+1160, U+3164, U+FFA0); symbols NFKC expands into letters ("™"); the two
    marks casefold makes letters of (U+0345, U+037A). Closing it needs Unicode's
    confusable-skeleton data (UTS #39), for later."""
    return "".join(c for c in nfkc(text).casefold() if c.isalnum())


_FLAG_FORMS = tuple((name, match_form(note)) for name, note in FLAG_WORDING)


def flag_wording_in(text: str) -> list[str]:
    """The entries of FLAG_WORDING that `text` holds, by name, in the list's order: those whose
    form is a substring of the text's form (`match_form`)."""
    form = match_form(text)
    return [name for name, note in _FLAG_FORMS if note in form]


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
# What a refusal says of the block it names (W10 PR B2; ADR-013, "PR B2: the view's sentences and line
# ranges"): the fixed words of `reason`. With no reason the block is missing or changed, the one thing
# said until then. The sentences, S9 and S10, are Shina's (author/CSO), 13 Dec 2026.
REASON_OUT_OF_ORDER = "out_of_order"              # S9: it stands, and not where it was rendered
REASON_NO_BLANK_LINE = "no_blank_line_after"      # S10: it stands to the letter, and no blank line follows it
# The kinds of line the medicines box prints after its first lines, in A, B and C: a medicine; the note
# that the status and the list disagree; PART B's count of the medicines continued. With one of these
# straight under the box S10 is not said (ruling E of 14 Dec 2026, what stays of ruling 2): the sentence
# that points to the medicines list is the one a medicine needs.
_BOX_LINES = (AS.NOTE_STATUS_DISAGREES, RN.NOTE_STATUS_DISAGREES)
_BOX_LINE_OPENINGS = ("- ", AS.B_CONTINUED.split("{", 1)[0])

# Section keys a `changed` summary may name (fixed words; never text).
SECTION_HEADER, SECTION_CONFLICTS = "header", "contradictions"
SECTION_KEYS = tuple(dict.fromkeys(
    (SECTION_HEADER, SECTION_CONFLICTS) + A_HEADINGS + B_HEADINGS + RN.ORDER))


class ReviewError(Exception):
    """A refusal with a fixed code. `detail` holds indices, field names and fixed words only."""

    def __init__(self, code: str, detail: dict | None = None):
        super().__init__(code)
        self.code, self.detail = code, detail or {}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(obj) -> str:
    """The content hash of a step unit: canonical JSON (sorted keys, no spaces)."""
    return sha256_text(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))


def other_controls(text: str) -> frozenset[str]:
    """The control characters of `text` other than the tab and the line break: code points
    below 32, and 127. (U+0085, U+2028 and U+2029 are not control characters here.)"""
    return frozenset(c for c in text if (ord(c) < 32 or ord(c) == 127) and c not in "\t\n")


# WHAT CAN BE TYPED (W10 PR B, R1). The fixed words `typed_faults` answers with.
FAULTS = ("not_text", "too_long", "tab", "line_break", "other_control", "bracket_or_brace", "flag_wording",
          "not_encodable")


def typed_faults(raw, *, max_chars: int, newline: bool) -> list[str]:
    """Why `raw` could not have been typed into a box of the review screen: fixed words, in
    FAULTS' order; an empty list when it could. ONE function (R1): a typed 5a field
    (`_text_field`), typed advice (`clean_advice`), a field of an entry the draft wrote
    (`not_typable_fields`) and the draft's advice (`advice_faults`) are all this call, so what
    may be typed and what may be confirmed as written cannot drift apart.

    `max_chars`: the box's limit. `newline`: may it hold a line break (the advice box)."""
    if not isinstance(raw, str):
        return ["not_text"]
    found = set()
    if len(raw) > max_chars:
        found.add("too_long")
    if "\t" in raw:
        found.add("tab")
    if "\n" in raw and not newline:
        found.add("line_break")
    if other_controls(raw) or _BIDI_CONTROL.search(raw):
        found.add("other_control")
    if _FORBIDDEN.search(nfkc(raw)):          # in any width (ruling 2 on Codex round 1)
        found.add("bracket_or_brace")
    if flag_wording_in(raw):
        found.add("flag_wording")
    if not encodable(raw):
        found.add("not_encodable")
    return [f for f in FAULTS if f in found]


def advice_faults(raw) -> list[str]:
    """`typed_faults` with the advice box's limits: line breaks allowed, MAX_ADVICE_CHARS."""
    return typed_faults(raw, max_chars=MAX_ADVICE_CHARS, newline=True)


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


def as_written(e: dict) -> dict:
    """The six text fields of a stored 5a entry exactly as the draft wrote them: not stripped."""
    prev = e.get("previous") or {}
    return {"drug": e.get("drug"), "dose": e.get("dose"), "route": e.get("route"), "frequency": e.get("frequency"),
            "previous_dose": prev.get("dose"), "previous_frequency": prev.get("frequency")}


def not_typable_fields(e: dict) -> list[str]:
    """The text fields of a stored 5a entry whose value, AS THE DRAFT WROTE IT, the typed check
    refuses (R1, R2): field names only, in TEXT_FIELDS' order. The check is the typed check
    itself (`_text_field`), on the value before anything is stripped: PART C prints a dose
    as written, so a tab or a line break at its end is in the document."""
    raw, held = as_written(e), []
    for f in TEXT_FIELDS:
        try:
            _text_field(raw[f], 0, f, required=(f == "drug"))
        except ReviewError:
            held.append(f)
    return held


def generated_5a(recon: dict) -> dict:
    """5a's stored output -> review content: one row per entry, in order.

    An entry with a field that could not have been typed carries MARK_NOT_TYPABLE, and that
    field's value is given AS THE DRAFT WROTE IT, not stripped (the author's ruling 9 of 13 Dec
    2026): a hidden character at the end of a value is then shown, and the same text typed
    again is a change of it. Every other value is stripped, as before."""
    entries = []
    for e in recon["reconciliation"]:
        values, marks = entry_values(e), entry_marks(e)
        held = not_typable_fields(e)
        if held:
            raw = as_written(e)
            values.update({f: raw[f] for f in held})
            marks.append(MARK_NOT_TYPABLE)
        entries.append(dict(values, entry_id=e["entry_id"], marks=marks, clinician=None))
    return {"discharge_status": recon["discharge_status"], "entries": entries}


def unresolved(content: dict) -> list[int]:
    return [i for i, e in enumerate(content["entries"]) if e["marks"]]


def _still_marked(indices: list[int], not_typable: list[int]) -> ReviewError:
    """marks_unresolved. `entries`: every entry still marked. `not_typable`: those of them that
    can never be confirmed, only changed or removed; the key is there only when one is (so the
    refusal is as it was where none is). Indices only."""
    detail = {"entries": indices}
    if not_typable:
        detail[MARK_NOT_TYPABLE] = not_typable
    return ReviewError("marks_unresolved", detail)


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
        raise _still_marked(unresolved(content), [i for i, e in enumerate(content["entries"])
                                                  if MARK_NOT_TYPABLE in e["marks"]])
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
    if typed_faults(raw, max_chars=MAX_FIELD_CHARS, newline=False):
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
    (marks_unresolved): every marked entry is confirmed, changed or removed.

    An entry with MARK_NOT_TYPABLE is never confirmed (W10 PR B, R2). Sent back as the view
    gives it, it is refused by the typed check on its held field (edit_invalid). Sent with
    values that pass the typed check it is recorded as edited, even where they are the held
    value with its ends stripped: the value as written fails the check, so one that passes is
    a change (ruling 9)."""
    if not isinstance(payload, dict) or set(payload) != set(LIST_EDIT_KEYS):
        raise ReviewError("edit_invalid", {"field": "edit"})
    status, rows = payload["discharge_status"], payload["entries"]
    # Types first, everywhere: a list or an object in a field must never reach a lookup.
    if not isinstance(status, str) or status not in AS.MED_STATUSES:
        raise ReviewError("edit_invalid", {"field": "discharge_status"})
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise ReviewError("edit_invalid", {"field": "entries"})
    by_id = {e["entry_id"]: e for e in generated["entries"]}
    seen, out, unconfirmed, never = set(), [], [], []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not set(row) <= set(ROW_KEYS):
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
        elif MARK_NOT_TYPABLE in g["marks"]:
            # The guard behind the construction above: whatever its values and its tick, an
            # entry that carries this mark and reaches here unchanged is not confirmed.
            unconfirmed.append(i)
            never.append(i)
        elif row.get("confirmed") is True:
            out.append(dict(g, marks=[], clinician="confirmed"))
        else:
            unconfirmed.append(i)
    if unconfirmed:
        raise _still_marked(unconfirmed, never)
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
    # Compare with the original, even after a second edit or a reload. The flag is
    # derived for rendering only. An entry edit alone leaves the status as generated.
    status = content["discharge_status"]
    return dict(stored, discharge_status=status, reconciliation=entries,
                status_overridden=status != stored["discharge_status"])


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
    if advice_faults(raw):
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

    The blocks are read where `render` anchored them. Matching ignores space at the ends of
    a line, as `_anchored` does. A draft's citation must have 5b's syntax (_CITED); WHICH lines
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


def occurrences(doc_lines: list[str], block_lines: list[str], *, ends: bool = False) -> list[int]:
    """Every place a block's lines STAND in a text, in order: the start of each run of lines
    that is the block TO THE LETTER and, for a block that must end (`ends`), is followed by a
    blank line or by the end of the text. A run that reads as the block and does not end is
    not the block. This lists places; it chooses none."""
    n, total = len(block_lines), len(doc_lines)
    first = block_lines[0]
    return [i for i in range(total - n + 1)
            if doc_lines[i] == first and doc_lines[i:i + n] == block_lines
            and (not ends or i + n == total or blank(doc_lines[i + n]))]


def _inside(start: int, size: int, places: list[int], other_size: int) -> bool:
    """Is the place (start, size) inside one of another block's places (its sorted starts,
    each `other_size` lines)? t <= start and start + size <= t + other_size, for some t."""
    i = bisect.bisect_left(places, start + size - other_size)
    return i < len(places) and places[i] <= start


def _shares_a_line(start: int, size: int, places: list[int], other_size: int) -> bool:
    """Does the place (start, size) share a line with one of another block's places (its sorted
    starts, each `other_size` lines)? t < start + size and start < t + other_size, for some
    t. Of the places that start before this one ends, the last reaches furthest."""
    i = bisect.bisect_left(places, start + size)
    return i > 0 and places[i - 1] + other_size > start


def _first_at(places: list[int], line: int) -> int | None:
    """The first of a block's places (its sorted starts) at or after a line, or None."""
    i = bisect.bisect_left(places, line)
    return places[i] if i < len(places) else None


def _longest_run(places: list[list[int]], size: list[int], first: int = 0, line: int = 0) -> int:
    """How many of the blocks `first`, `first` + 1 ... can stand in that order from `line` on: each at one
    of its places, each starting at or after the line where the one before it ends. `ends[m]` is the
    earliest line at which a run of m of them can end. Nothing else is kept: of two runs of the same
    length, the one that ends earlier leaves open every place the other does."""
    ends = [line]
    for k in range(first, len(size)):
        for m in reversed(range(len(ends))):
            start = _first_at(places[k], ends[m])
            if start is None:
                continue
            if m + 1 == len(ends):
                ends.append(start + size[k])
            else:
                ends[m + 1] = min(ends[m + 1], start + size[k])
    return len(ends) - 1


def _longest_runs(places: list[list[int]], size: list[int]):
    """The longest runs of blocks still in the rendered order, each as (the first block outside it, the
    first two blocks of the run after that one): all that S9 can say of a run. The blocks before the first
    one outside are all in the run: that is what "the first" means. So for each block that could be the
    first, the blocks before it stand at their earliest places, and every choice of the next two that
    leaves room for as many more as the longest run needs is given.

    THE TIE RULE. Runs can be equally long: two neighbours changed places, and either may be called the
    one that moved. The run that keeps the draft's earlier blocks comes first, and so on down. EVERY
    distinct one is given, also where two leave the same block out: what is untrue of one can be true of
    the other (Codex round 1 on PR #26, finding 9). Their number is at most cubic in the number of blocks:
    each is given once, as one, two or three of them."""
    n = len(size)
    ends = [0]                                     # ends[k]: the earliest line at which the first k blocks, in order, can end
    for k in range(n):
        start = _first_at(places[k], ends[k])
        if start is None:
            break
        ends.append(start + size[k])
    counted: dict[tuple[int, int], int] = {}

    def more(first: int, line: int) -> int:
        """The longest run of the blocks from `first` on, from `line` on; each asked once."""
        if (first, line) not in counted:
            counted[first, line] = _longest_run(places, size, first, line)
        return counted[first, line]
    longest = {k: k + more(k + 1, line) for k, line in enumerate(ends[:n])}
    most = max(longest.values())
    for k in sorted(longest, reverse=True):
        if longest[k] < most:
            continue
        left = most - k                            # how many blocks of the run stand after k
        if left == 0:
            yield k, []
            continue
        for j in range(k + 1, n):
            start = _first_at(places[j], ends[k])
            if start is None:
                continue
            if left == 1:
                yield k, [j]
                continue
            for i in range(j + 1, n):
                second = _first_at(places[i], start + size[j])
                if second is not None and 2 + more(i + 1, second + size[i]) == left:
                    yield k, [j, i]


def _out_of_order(places: list[list[int]], seen: list[list[int]], size: list[int]) -> tuple | None:
    """S9: the block that is out of order and its neighbours before and after, by their rank in the
    rendered order (None: it has none on that side); or None, where S9 would be true of nothing.

    THE RULING (13 Dec 2026). The block: the first one outside the longest run of blocks still in the
    rendered order. The neighbours: its nearest in that run. "The {block} is not where it was in the
    draft, between the {before} and the {after}" is then true: had one of its places fitted between
    them, the run would be longer. {before} is always the block rendered just before it, because every
    earlier block is in the run; and only the document's first block has no {before}.

    A PASTED SECOND COPY is free text, and nothing tells which of two copies is the block. So the
    sentence is held to every copy: `seen` is each place where a clinician sees the block, with or
    without its blank line. It is said only if no place of the block starts between a place of {before}
    and a place of {after} (which also leaves out a block that shares lines with a neighbour: that one
    is in order, and is told it has changed). Where the nearest neighbour fails, the next one in the run
    on that side is named instead, once on each side (ruling 3 of 14 Dec 2026). Where that run's
    sentence is untrue even so, the next equally long run is taken (confirmed the same day). With ONE
    pasted copy one of these is always true (tests/test_review_blocks.py tries every order of up to six
    blocks). With two there may be none, and the refusal then says what it said before: 70 of the 16,800
    texts that hold five different one-line blocks and two more copies of them, in every order (`COUNTED`,
    in the same file). Recorded, with the residual of 4 Dec 2026."""
    for k, after in _longest_runs(places, size):
        before = list(range(k - 1, -1, -1))
        for back, on in ((0, 0), (1, 0), (0, 1), (1, 1)):
            if back >= max(1, len(before)) or on >= max(1, len(after)):
                continue
            x, y = before[back] if before else None, after[on] if after else None
            start = _first_at(seen[k], 0 if x is None else seen[x][0])
            if start is None or (y is not None and start > seen[y][-1]):
                return k, x, y
    return None


def missing_block(doc_lines: list[str], required: list[dict], *, unchanged: bool = False) -> dict | None:
    """None when a final text holds every required block; otherwise what the refusal says: the ONE block
    it names and, where more may be said than that it is missing or changed, why (`_named`). (The author's
    rulings of 12 Dec 2026, after Codex re-check 2 on PR #24; the naming, of 13 and 14 Dec 2026.)
    `unchanged`: neither step unit was ever changed in this review (ruling D; `State.steps_unchanged`). It
    has a part in what a refusal says, and none in whether the text is refused. A caller that does not
    pass it gets what a changed review is told.

    THE RULE. The blocks are taken in the order code rendered them (`start`). Each must
    stand in the text to the letter, ending as it must (`occurrences`), and start at or
    after the line where the one before it ends: no overlap, and no block before one it was
    rendered after. Free text may stand before, between and after them. PART C's pinned
    line is not placed by itself: it is the last line of the advice section, so where the
    section stands to the letter, the line is in it.

    HOW IT IS DECIDED: each block takes the EARLIEST place at or after the end of the one
    before. That is exact, not a first guess. Whether a place qualifies depends on the text
    alone (the block's lines there, and the line after them), never on where another block
    was put. So take any ordered arrangement t(1) < t(2) < ... that exists: the earliest
    place for block 1 ends no later than t(1) ends; then t(2) is still at or after that end,
    so the earliest place for block 2 exists and ends no later than t(2) ends; and so on.
    If an arrangement exists, the earliest places are one. One pass per block; no search
    for an arrangement, and nothing exponential. The naming has no part in this: it runs on a text
    that is already refused.

    What is NOT refused: a second copy of a block pasted elsewhere, with the blocks still in
    order (the recorded residual of 4 Dec 2026). The second copy is free text."""
    order = sorted((b for b in required if b["block"] != BLOCK_PINNED), key=lambda b: b["start"])
    size = [len(b["lines"]) for b in order]
    places = [occurrences(doc_lines, b["lines"], ends=b["ends"]) for b in order]
    after, unplaced = 0, None
    for k, where in enumerate(places):
        i = bisect.bisect_left(where, after)
        if i == len(where):
            unplaced = k
            break
        after = where[i] + size[k]
    if unplaced is None:
        return None
    return _named(doc_lines, required, order, size, places, unplaced, unchanged)


def _named(doc_lines: list[str], required: list[dict], order: list[dict], size: list[int],
           places: list[list[int]], unplaced: int, unchanged: bool) -> dict:
    """What a refused text is told: {"block", "at"} and, for S9 and S10, "reason"; for S9 also "before"
    and "after", each {"block", "at"}, one of them left out where there is no such neighbour. `at` is the
    block's place in `required`, which is the view's `required_blocks`: two "Held back" pointers of one
    document share their fixed word, and their place tells them apart. Fixed words and indices only.

    IN A CHANGED REVIEW (ruling D of 14 Dec 2026, after Codex round 1 on PR #26) it is what was said before
    S9 and S10: the block these two steps name, as missing or changed.
      1. the first block, in the rendered order, that has NO PLACE OF ITS OWN — no place
         where it stands that is not inside a place where another required block stands.
         Nowhere in the text does it stand as a block. Its lines are not there, or do
         not end as they must, or stand only inside another block, where they are that
         block's text (the copy of a line inside the medicines box; the quotation of the
         box inside typed advice). Putting it back gives it a place.
      2. only if every block has one: the first that cannot be placed after the ones before it.
    `pinned_line` is named instead of the advice section only when the section is the block
    to name, stands nowhere whole, and its other lines stand at a place that SHARES NO LINE
    with any place where another required block stands (the author's rulings of 12 Dec
    2026, about 14:55 and 15:55; Codex re-check 3, P1). There the section's lines are in the
    text and only the last differs. A copy of those lines inside the medicines box is the
    box's text; so are the box's last lines where they read as the section's first lines.
    With only the real heading deleted, the pinned sentence is unchanged and the section is
    what is named. This test is stricter than step 1's "not inside", and may be: naming
    the whole section is never untrue, so it can only fall back to the true name.

    WHY NO MORE IS SAID THERE. A text the clinician saw before a change still holds what the change took
    out. S9 and S10 tell them how to make a text pass, and such a text would pass with that in it. Eight
    ways were found, one after another, each by a text that the rules written for the ones before it did
    not recognise; and the review cannot recognise every one, because it does not keep every version it
    has shown (advice that was typed and then replaced is stored nowhere). So what is asked is not what
    the text is, but whether anything was ever changed.

    IN AN UNCHANGED REVIEW every text shown carries the draft's own boxes, and more can be said (`_more`)."""
    ranks = range(len(order))
    at = {id(b): i for i, b in enumerate(required)}

    def entry(k: int) -> dict:
        return {"block": order[k]["block"], "at": at[id(order[k])]}

    def outside(k: int, start: int, others: list[list[int]]) -> bool:
        """Is this place of block k inside no place of another block?"""
        return not any(j != k and _inside(start, size[k], others[j], size[j]) for j in ranks)

    letters = [occurrences(doc_lines, b["lines"]) if b["ends"] else places[k] for k, b in enumerate(order)]
    own = [[s for s in places[k] if outside(k, s, places)] for k in ranks]
    if unchanged:
        said = _more(doc_lines, order, size, places, letters, own, outside, entry)
        if said is not None:
            return said

    k = next((k for k in ranks if not own[k]), unplaced)
    block = order[k]

    def apart(start: int, n: int) -> bool:
        """Does the place (start, n) share no line with a place where another required block stands?"""
        return not any(j != k and _shares_a_line(start, n, places[j], size[j]) for j in ranks)

    pinned = next((i for i, b in enumerate(required) if b["block"] == BLOCK_PINNED), None)
    if (block["block"] == BLOCK_SAFETY_NET and pinned is not None and not letters[k]
            and any(apart(s, size[k] - 1) for s in occurrences(doc_lines, block["lines"][:-1]))):
        return {"block": BLOCK_PINNED, "at": pinned}
    return entry(k)


def _more(doc_lines: list[str], order: list[dict], size: list[int], places: list[list[int]],
          letters: list[list[int]], own: list[list[int]], outside, entry) -> dict | None:
    """What is said of a refused text in a review where neither step unit was ever changed, if more can be
    said truly than that a block is missing or changed; else None. (`letters`: where each block stands to
    the letter, with or without its blank line. `own`: where it stands as a block of its own.) In order:
      1. the first block with no place of its own. If it is one of the two boxes that must end and it stands
         to the letter outside every other block, only its blank line is missing: S10. Otherwise nothing more.
      2. every block has a place of its own, and a box that stands to the letter with no blank
         line after it would put more blocks in order if it had one: that box, with S10. (It
         stands where it was, less its blank line, and a copy WITH one stands elsewhere. "Is not
         where it was" is what the clinician can see is untrue.)
      3. every block has a place of its own, and they are not in the rendered order: S9
         (`_out_of_order`), if it is true of some block and its neighbours. With two or more pasted
         copies it may be true of none. Nor is it where a block's first lines are the last lines of the
         one before it; no decided document has two such blocks (a medicine would hold a line break)."""
    ranks = range(len(order))

    def unended(k: int) -> list[int]:
        """Where a box stands to the letter with no blank line after it. Not inside another block's lines,
        whether or not that one ends: a quotation of the box inside typed advice is never the box."""
        ended = set(places[k])
        return [s for s in letters[k] if s not in ended and outside(k, s, letters)]

    def no_blank_line(k: int, starts: list[int]) -> dict:
        under = [doc_lines[s + size[k]] for s in starts]
        if order[k]["block"] == BLOCK_MEDS and any(line in _BOX_LINES or line.startswith(_BOX_LINE_OPENINGS) for line in under):
            return entry(k)                        # ruling E: "To change a medicine, use the medicines list."
        return dict(entry(k), reason=REASON_NO_BLANK_LINE)

    missing = next((k for k in ranks if not own[k]), None)
    if missing is not None:
        starts = unended(missing)
        return no_blank_line(missing, starts) if starts else None

    loose = {k: starts for k in ranks if (starts := unended(k))}
    for use in [[k] for k in loose] + ([list(loose)] if len(loose) > 1 else []):
        if _longest_run([sorted(own[k] + loose[k]) if k in use else own[k] for k in ranks], size) > _longest_run(own, size):
            return no_blank_line(use[0], loose[use[0]])

    found = _out_of_order(own, [[s for s in letters[k] if outside(k, s, places)] for k in ranks], size)
    if found is None:
        return None
    k, before, after = found
    said = dict(entry(k), reason=REASON_OUT_OF_ORDER)
    if before is not None:
        said["before"] = entry(before)
    if after is not None:
        said["after"] = entry(after)
    return said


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


def _anchored(lines_of: list[str], blocks: list, held: list[str], spans: list) -> list[dict]:
    """A document's required blocks, each AT THE PLACE THE LAYOUT CODE REPORTS (`spans`), or
    block_not_found. Nothing is searched for. `blocks` is what the review derives for the
    document, (name, text or None); `held` the headings it derives a "Held back" pointer for.

    The self-check, all of it fail-closed:
      - the layout reports exactly the blocks derived here, each once: none missing, none
        more. For the pointers, the headings reported, in the order printed, are the
        headings derived from step 6's decision — so a pointer 8a fails to print closes the
        review, and so does one it prints that was not derived (W10 follow-up 2). "In the
        order printed" is held on the document, not on the report alone: the pointers'
        reported places must rise in the derived order (Codex re-check 3 on PR #24, P3);
      - at each span, the document's lines are the block's lines: ignoring space at the
        ends of a line (a step-7 box section may carry some), the pointer pair to the
        letter. The lines KEPT are the document's own;
      - the medicines box and the safety-net block end there: a blank line or the end of
        the text follows (`ENDING_BLOCKS`);
      - PART C's pinned line is the LAST LINE of the advice section's span — derived from
        the section, never found by itself — and that line is the pinned sentence;
      - no two spans overlap (the pinned line inside its section excepted).
    The list is in the view's order: the blocks as derived, then the pointers."""
    wanted = [(name, None, text.split("\n"), False) for name, text in blocks
              if text is not None and name != BLOCK_PINNED]
    wanted += [(BLOCK_HELD, heading, [AS.label(heading), AS.HELD_BACK_LINE], True) for heading in held]
    try:
        told = [(s["block"], s.get("heading"), s["start"], s["end"]) for s in spans]
        where = {(name, heading): (start, end) for name, heading, start, end in told}
        ok = (len(where) == len(told) and set(where) == {(name, heading) for name, heading, _l, _x in wanted}
              and [heading for name, heading, _s, _e in told if name == BLOCK_HELD] == list(held)
              and all(type(start) is int and type(end) is int and 0 <= start < end <= len(lines_of)
                      for start, end in where.values()))
        if ok:      # the pointers stand in the document in the order derived
            at = [where[(BLOCK_HELD, heading)][0] for heading in held]
            ok = all(earlier < later for earlier, later in zip(at, at[1:]))
    except (KeyError, TypeError):
        ok = False
    if not ok:
        raise ReviewError("block_not_found")
    located = []
    for name, heading, block_lines, exact in wanted:
        start, end = where[(name, heading)]
        have = lines_of[start:end]
        same = have == block_lines if exact else \
            [line.strip() for line in have] == [line.strip() for line in block_lines]
        ends = name in ENDING_BLOCKS
        if not same or (ends and not (end == len(lines_of) or blank(lines_of[end]))):
            raise ReviewError("block_not_found")
        # The two step blocks can be corrected through 5a/5b. Any other protected
        # block must survive verbatim, so a direction control there cannot be fixed.
        if name not in (BLOCK_MEDS, BLOCK_SAFETY_NET) and any(_BIDI_CONTROL.search(line) for line in have):
            raise ReviewError("render_failed")
        located.append({"block": name, "lines": have, "ends": ends, "start": start})
    apart = sorted((b["start"], b["start"] + len(b["lines"])) for b in located)
    if any(later[0] < earlier[1] for earlier, later in zip(apart, apart[1:])):
        raise ReviewError("block_not_found")
    pinned = next((text for name, text in blocks if name == BLOCK_PINNED), None)
    if pinned is not None:
        at = next((k for k, b in enumerate(located) if b["block"] == BLOCK_SAFETY_NET), None)
        last = None if at is None else located[at]["start"] + len(located[at]["lines"]) - 1
        if last is None or lines_of[last].strip() != pinned:
            raise ReviewError("block_not_found")
        located.insert(at, {"block": BLOCK_PINNED, "lines": [lines_of[last]], "ends": False, "start": last})
    return located


def _places_outside(doc_lines: list[str], block_lines: list[str], outside: tuple[int, int] | None) -> list[int]:
    """Where a block's lines stand in a document, to the letter (`occurrences`, with no end
    rule), leaving out every place that lies whole inside `outside`: the place (start, end,
    end exclusive) of the OTHER of the two blocks a review can change. Lines that read as a
    block and stand inside the other one are that block's text."""
    n = len(block_lines)
    return [at for at in occurrences(doc_lines, block_lines)
            if outside is None or not (outside[0] <= at and at + n <= outside[1])]


def _stands_once(doc_lines: list[str], block_lines: list[str], outside: tuple[int, int] | None = None) -> None:
    """The medicines box and the safety-net block must each stand EXACTLY ONCE in a document,
    to the letter, or the render closes. This only REFUSES: a block's place comes from the
    layout code and is never chosen here. It is matched as the search it replaced matched
    (`_block`, to `cfb55a0`): every line of the block, whole, next to each other, with no end
    rule.

    First for PART A's two step units (the author's ruling of 12 Dec 2026, about 12:45): model
    prose in PART A can hold the medicines block to the letter, label and all. With the copy
    the draft would open; a 5a edit would then render the real box again and leave the copy as
    generated, and the summary the clinician signs would show two medicines boxes, one of them
    stale.

    Since W10 PR B (R6; the author's rules and ruling 3 of 13 Dec 2026) in EVERY document, A, B
    and C alike, and counted OUTSIDE the other of the two blocks (`outside`): a copy of one
    inside the other is that block's text. A copy of PART C's advice section inside a medicine
    the model wrote with line breaks is the box's: that entry carries the review's mark (R2),
    so no decided document can hold the copy. A quotation of PART C's medicines box inside typed
    advice is the advice's. Every other required block is fixed for a generation: a copy of
    one stays the accepted residual of 4 Dec 2026."""
    if len(_places_outside(doc_lines, block_lines, outside)) != 1:
        raise ReviewError("block_not_found")


def _step_block(located: list[dict], name: str, block_lines: list[str]) -> dict:
    """The line range of a step unit inside PART A: the anchored block of that name, whose
    lines are the unit's to the letter. (`render` also holds those lines to standing once in
    every document: `_stands_once`.)"""
    block = next(b for b in located if b["block"] == name)
    if block["lines"] != block_lines:
        raise ReviewError("block_not_found")
    return {"start_line": block["start"], "end_line": block["start"] + len(block["lines"])}


def _two_blocks(required: dict):
    """Per document, each of the two blocks a review can change with the place of the other:
    (doc, the block, the other block's (start, end)). A, B and C each anchor both."""
    for doc in DOCS:
        two = {b["block"]: b for b in required[doc] if b["block"] in ENDING_BLOCKS}
        for name, other in ((BLOCK_MEDS, BLOCK_SAFETY_NET), (BLOCK_SAFETY_NET, BLOCK_MEDS)):
            yield doc, two[name], (two[other]["start"], two[other]["start"] + len(two[other]["lines"]))


# The warnings about medicines named in prose. The prose is the original templates', but these are
# worked out from the 5a list, so a change to the list can drop one while its sentence stays. A
# render made after an edit keeps the original ones (Codex round 1 on PR #34, finding 5).
MEDICATION_WARNINGS = ("dose_outside_box", "drug_not_in_cited_facts")


def medication_warnings(rendered: dict) -> list[dict]:
    """The medication warnings of every part of an earlier render, in its order."""
    return [w for w in rendered["warnings"] if w["kind"] in MEDICATION_WARNINGS]


def render(inputs: dict, step7: dict, *, keep: list[dict] = (), kinds: dict | None = None) -> dict:
    """8a, then PART C as 8b assembles it, then the 8b checks that need no notes. Returns
    {part_a, part_b, part_c, banner, c_body, warnings, blocks, required}. `blocks` are the
    line ranges (0-based, end exclusive) of the two step units inside PART A. `required`
    names, per document, the fixed safety blocks its final text must keep: each
    {block, lines (the document's own), ends (must a blank line or the end follow it),
    start (the index of its first line in the document; PART C's without the banner)}.
    Each stands where the layout code reports it (`_anchored`); none is searched for.
    And the medicines box and the safety-net block each stand once in every document
    (`_stands_once`, R6): a draft whose model prose copies one is closed. `keep`: warnings of
    an earlier render that stay, each once, after this render's own, and are counted in C's
    banner before PART C (and so its hash) is made. `kinds`: the contradiction kinds the worker
    stored (units["contradiction_kinds"]); the scrubbed facts cannot give them again."""
    out, doc_lines = _laid_out(inputs, step7, keep, kinds)
    for doc, block, other in _two_blocks(out["required"]):      # refuses a second copy; chooses no place
        _stands_once(doc_lines[doc], block["lines"], other)
    return out


def block_copies(inputs: dict, step7: dict, *, kinds: dict | None = None) -> list[dict]:
    """For a count, not for the gate (W10 PR B, the measurement): where R6 would close a draft.
    One {"doc", "block", "places"} for each of the two blocks, in each document, that does not
    stand exactly once outside the other; `places` is how often it stands there. An empty list
    for a draft R6 leaves open. Fixed words and numbers only. Raises what `render` raises for
    any other fault of the draft. `kinds`: as for `render` (without it, the facts given are classified)."""
    out, doc_lines = _laid_out(inputs, step7, kinds=kinds)
    found = []
    for doc, block, other in _two_blocks(out["required"]):
        places = len(_places_outside(doc_lines[doc], block["lines"], other))
        if places != 1:
            found.append({"doc": doc, "block": block["block"], "places": places})
    return found


def draft_controls(inputs: dict, step7: dict, *, kinds: dict | None = None) -> dict[str, list[int]]:
    """For a count (the measurement, (d)): per document, the code points of the control
    characters, other than the tab and the line break, that its draft holds: the text a
    clinician is shown to edit (`generated_body`). R5 lets an edit keep exactly these."""
    out, _doc_lines = _laid_out(inputs, step7, kinds=kinds)
    return {doc: sorted(ord(c) for c in other_controls(generated_body(doc, out))) for doc in DOCS}


def _laid_out(inputs: dict, step7: dict, keep: list[dict] = (), kinds: dict | None = None) -> tuple[dict, dict]:
    """`render`'s result and each document's lines, with every check but the count of copies
    (`_stands_once`), so that `block_copies` can count where `render` refuses."""
    try:
        clinical, spans = AS.clinical_with_spans(inputs, kinds=kinds)
        part_a, part_b = clinical["part_a"], clinical["part_b"]
        comp, recon, sn = inputs["composition"], inputs["reconciliation"], inputs["safety_net"]
        # 8b step 4, repeated (see the module docstring).
        unverified_a = {s["section_id"] for s in comp["sections"] if s.get("unverified_fact_ids")}
        marked = dict(step7)
        marked["sections"] = [
            dict(s, text=s["text"].rstrip() + "\n" + AS.C_UNVERIFIED_NOTE)
            if s["heading"] not in BOXES_7 and set(s["source_ids"]) & unverified_a else s
            for s in step7["sections"]]
        c_body, spans_c = RN.part_c_with_spans(marked, recon, sn, inputs["language"])
        warnings = clinical["warnings"] + AS.warnings_c(comp, step7, recon)
        for w in keep:
            if w not in warnings:
                warnings.append(w)
        n_c = sum(1 for w in warnings if w["part"] == "C")
        banner = AS.C_BANNER.format(n=n_c, s="" if n_c == 1 else "s")
        part_c = banner + "\n\n" + c_body
        meds_block = [AS.label("medications")] + AS.meds_box_a(recon).split("\n")
        advice_lines = [AS.label("safety_net")] + sn["part_ab"].split("\n")
        conflicts = AS.conflict_block(AS.contradictions(inputs["facts"], inputs["flags"], kinds))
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
    try:
        reported = {"part_a": spans["part_a"], "part_b": spans["part_b"], "part_c": spans_c}
    except (KeyError, TypeError):
        raise ReviewError("block_not_found") from None
    required = {doc: _anchored(doc_lines[doc], blocks, pointers.get(doc, []), reported[doc])
                for doc, blocks in expected.items()}
    return ({"part_a": part_a, "part_b": part_b, "part_c": part_c, "banner": banner, "c_body": c_body,
             "warnings": warnings, "required": required,
             "blocks": {UNIT_5A: _step_block(required["part_a"], BLOCK_MEDS, meds_block),
                        UNIT_5B: _step_block(required["part_a"], BLOCK_SAFETY_NET, advice_lines)}}, doc_lines)


def generated(item_docs: dict, item_hashes: dict, units: dict, templates: dict, generated_on: str) -> dict:
    """Re-render the unedited units and require the released documents back, byte for
    byte and by hash. Anything else is rerender_mismatch: the stored units are not what
    the documents were made from, so no edit may be propagated from them."""
    inputs, step7 = inputs_from(units, templates, generated_on)
    try:
        # Without the kinds the worker decided, the contradiction rows cannot be built again.
        out = render(inputs, step7, kinds=units["contradiction_kinds"])
    except (ReviewError, KeyError, TypeError):
        raise ReviewError("rerender_mismatch") from None
    for doc in DOCS:
        if out[doc] != item_docs.get(doc) or sha256_text(out[doc]) != item_hashes.get(doc):
            raise ReviewError("rerender_mismatch")
    return out


# --- documents -------------------------------------------------------------------------------

def final_document(doc: str, rendered: dict, text, *, unchanged: bool = False) -> str:
    """The text a document review releases. `text` None = accepted as rendered. PART C is
    released WITHOUT its draft banner, and never with a note to the clinician in it: a
    square bracket anywhere in PART C's final text is refused (render.py: square-bracketed
    lines and notes are addressed to the reviewing clinician, not the patient), and so is
    any of the flag wording, with or without its brackets (W10 PR B, R4: FLAG_WORDING). Both
    on the text that would be released, accepted or typed. The bracket is one in any width
    (`nfkc`); a single brace stays allowed in a document, as before. The wording is matched on
    the characters `match_form` keeps. Neither is asked of PART A or B.

    THE CONTROL CHARACTERS OF A TYPED TEXT (R5, as amended by the author on 13 Dec 2026). A
    line break, always. A tab, anywhere. Any other control character only if the draft of
    that document already holds that character: the text the clinician was shown to edit
    (`generated_body` of this render). The test is per character, not per place. So a
    character the model wrote can be kept, and one that was typed or pasted is refused.
    Direction controls are always refused, even in the draft accepted as written.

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

    And the blocks must stand IN THE ORDER THEY WERE RENDERED, each after the one before it
    ends (missing_block): lines that read as a block and stand inside the medicines box or
    the safety-net block are that block's text, and a block moved above one it was rendered
    below is refused (the author's ruling of 12 Dec 2026). The refusal's detail says which block and,
    where `unchanged` (neither step unit was ever changed: ruling D of 14 Dec 2026), for a block out of
    the order or without its blank line, why (`_named`; W10 PR B2). It has no part in what is refused."""
    if text is None:
        final = rendered["c_body"] if doc == "part_c" else rendered[doc]
    else:
        if not isinstance(text, str) or len(text) > MAX_DOCUMENT_CHARS \
                or other_controls(text) - other_controls(generated_body(doc, rendered)) \
                or _PLACEHOLDER.search(text) or not encodable(text):
            raise ReviewError("edit_invalid", {"field": "text"})
        final = text
        if doc == "part_c" and final.startswith(rendered["banner"]):
            final = final[len(rendered["banner"]):].lstrip("\n")
        final = final.rstrip() + "\n"
    # Every check below is on the text that would be released — after the banner is gone.
    if not final.strip() or _BIDI_CONTROL.search(final):
        raise ReviewError("edit_invalid", {"field": "text"})
    if doc == "part_c":
        compatible = nfkc(final)                  # a square bracket in any width (ruling 2 on Codex round 1)
        if _BANNER_OPENING in final or "[" in compatible or "]" in compatible or flag_wording_in(final):
            raise ReviewError("clinician_note_in_part_c")
    final_lines = final.split("\n")
    missing = missing_block(final_lines, rendered["required"][doc], unchanged=unchanged)
    if missing is not None:
        raise ReviewError("required_block_missing", missing)
    return final


_AS_RENDERED, _EDITED = "accepted_unchanged", "edited"     # review_record's two words for a released text


def stored_final(doc: str, rendered: dict, action: str, text) -> str:
    """A STORED final text, judged by the path that made it (the author's ruling of 12 Dec
    2026; Codex re-check 1 on PR #24, P1 1). The check on load must accept everything this
    function stores, and it stores what no clinician could send:

      accepted_unchanged   the RENDERED text. It may hold what a typed edit may not: more
                           characters than an edit may have. (Until W10 PR B also a
                           character the model wrote; an edit may now keep one: R5.) It is re-derived — `final_document` with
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


def block_ranges(doc: str, rendered: dict) -> list[dict]:
    """Each required block of a document and the lines it stands on IN THE TEXT THE VIEW SENDS: 0-based,
    end exclusive, in the order of `required` (ruling a2 of 4 Dec 2026; W10 PR B2). One convention for
    the three documents, and the one PART A's `blocks` has: PART C is sent with its draft banner, and a
    block's `start` counts below it, so PART C's ranges are that many lines further down. The screen
    names a block from the first of its lines and looks for nothing."""
    above = rendered[doc].count("\n") - generated_body(doc, rendered).count("\n")
    return [{"block": b["block"], "start_line": above + b["start"], "end_line": above + b["start"] + len(b["lines"])}
            for b in rendered["required"][doc]]


def _section_labels() -> dict[str, str]:
    labels = {AS.label(h): h for h in A_HEADINGS + B_HEADINGS}
    labels[AS.CONFLICT_HEAD] = SECTION_CONFLICTS
    labels["RESUSCITATION STATUS"] = "resuscitation_status"
    for audience in RN.AUDIENCES:
        labels.update({title: key for key, title in RN.HEADINGS[audience].items()})
    return labels


def _prefix_lengths(a: list[str], b: list[str]) -> list[int]:
    """LCS lengths against every prefix of b, with one bit per column.

    A set bit marks where the length rises by one. For each row, match a
    column as early as possible between consecutive rises. Subtraction
    borrows up to the first available bit in each such interval. This is the
    bit-vector LCS recurrence of Allison and Dix. Never build a line matrix.
    """
    positions = {}
    for j, line in enumerate(b):
        positions[line] = positions.get(line, 0) | (1 << j)
    rises = 0
    for line in a:
        available = rises | positions.get(line, 0)
        rises = available & ~(available - ((rises << 1) | 1))
    packed = rises.to_bytes((len(b) + 7) // 8, "little")
    lengths = [0]
    for j in range(len(b)):
        lengths.append(lengths[-1] + ((packed[j // 8] >> (j % 8)) & 1))
    return lengths


def _dense_matches(a: list[str], b: list[str], i: int = 0, j: int = 0):
    """Yield ordered matching line pairs by Hirschberg's divide and conquer."""
    if not a or not b:
        return
    if len(a) == 1:
        if a[0] in b:
            yield i, j + b.index(a[0])
        return
    mid = len(a) // 2
    left = _prefix_lengths(a[:mid], b)
    right = _prefix_lengths(a[mid:][::-1], b[::-1])
    split = max(range(len(b) + 1), key=lambda k: left[k] + right[len(b) - k])
    del left, right
    yield from _dense_matches(a[:mid], b[:split], i, j)
    yield from _dense_matches(a[mid:], b[split:], i + mid, j + split)


def _changes(before: list[str], after: list[str]):
    """Changed half-open ranges. Preserve ordinary audit summaries. Repeated
    lines on both sides make an unbounded SequenceMatcher too slow for Lambda."""
    if before == after:
        return
    if len(before) * len(after) <= 250_000:
        for op, i, end_i, j, end_j in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
            if op != "equal":
                yield i, end_i, j, end_j
        return
    i = j = 0
    end_a, end_b = len(before), len(after)
    while i < end_a and j < end_b and before[i] == after[j]:
        i += 1
        j += 1
    while end_a > i and end_b > j and before[end_a - 1] == after[end_b - 1]:
        end_a -= 1
        end_b -= 1
    for x, y in _dense_matches(before[i:end_a], after[j:end_b], i, j):
        if i != x or j != y:
            yield i, x, j, y
        i, j = x + 1, y + 1
    if i != end_a or j != end_b:
        yield i, end_a, j, end_b


def changed_document(doc: str, generated_text: str, final_text: str, *, required=()) -> dict:
    """Counts and fixed section keys — never a line of text."""
    labels = _section_labels()
    before, after = generated_text.split("\n"), final_text.split("\n")
    keys, key = [], SECTION_HEADER
    # The heading of a required block can name a section. Its contents cannot,
    # even when a line of advice or a medicine name happens to equal a heading.
    inside = {i for block in required for i in range(block["start"] + 1, block["start"] + len(block["lines"]))}
    for i, line in enumerate(before):
        if i not in inside:
            key = labels.get(line.strip(), key)
        keys.append(key)
    added = removed = 0
    sections = set()
    for i1, i2, j1, j2 in _changes(before, after):
        removed += i2 - i1
        added += j2 - j1
        sections.update(keys[i1:i2] or [keys[max(i1 - 1, 0)]])
    out = {"kind": "document", "lines_before": len(before), "lines_after": len(after),
           "lines_added": added, "lines_removed": removed,
           "sections_changed": [k for k in SECTION_KEYS if k in sections]}
    if doc == "part_c":
        out["banner_removed"] = True
    return out
