"""Builds the SPA's test fixtures from the REAL review function (W10 PR 2; ADR-013).

The SPA tests must not run on views somebody typed by hand: the view is the contract, and
a hand-made one drifts. `build(...)` seeds the invented generation of
`tests/review_fixture.py` (nothing in it comes from a real record or a saved batch),
drives the review function through each state the screen has to show, and returns the
views, some real refusals, the REV# items' final hashes, and the notes-hash cases as
Python's own `str.strip()` and hashlib compute them.

`tests/test_review_view_fixtures.py` holds the committed file equal to a fresh build. To
write it again after a deliberate change to the review API:

    REVIEW_FIXTURES_WRITE=1 python -m pytest -p no:cacheprovider -q tests/test_review_view_fixtures.py

Determinism (CSO ruling a7, 5 Dec 2026): the clock is fixed, every job id is fixed, and
the JSON is written with sorted keys and ASCII escapes, so the equality check cannot flap.
"""

from __future__ import annotations

import copy
import hashlib
import json
import time as _real_time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import review_fixture as F
from conftest import http_api_event

import review_render as RR  # noqa: E402  (review_fixture put src/generate on the path)
from pipeline import assemble as AS  # noqa: E402
from pipeline import reconcile as RC  # noqa: E402
from pipeline import render as RN  # noqa: E402
from pipeline import route as RT  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402
from pipeline.compose import A_HEADINGS, B_HEADINGS, BOXES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ui-spa" / "src" / "test" / "fixtures" / "review-views.json"
MESSAGES = ROOT / "ui-spa" / "src" / "review" / "messages.json"

COMPLETED = datetime(2026, 12, 4, 10, 1, 0, tzinfo=timezone.utc)
U5A, U5B = RR.UNIT_5A, RR.UNIT_5B
CONFLICT = [F._cite("L004", "ramipril 5mg OD"), F._cite("L005", "ramipril 2.5mg OD")]
# Every block of ADR-013 decision 15 is rendered by this generation.
RICH = dict(contradiction=CONFLICT, language=True, advice=True, held=True, resus_documented=True)
B_BEFORE, B_AFTER = "Right lower lobe pneumonia.", "Right lower lobe pneumonia, improving on treatment."
# W10 PR B: what the model is made to have written into a medicine, and into the notes' advice.
HELD_DOSE = "500mg (source not verified — check the notes)"       # the pipeline's own wording, in a value
HELD_FREQUENCY = "OD\tfor 5 days\nthen stop"                       # a tab and a line break
HELD_PREVIOUS_DOSE = "5mg\t"                                       # a tab at the end: Python's strip removes it
HELD_ADVICE = "return [see the leaflet] if breathing gets worse"


def two_pointers() -> dict:
    """W10 PR B2: step 6 held back two headings of PART A and two of PART B, so each of the two documents
    prints two "Held back" pointers."""
    comp = F.composition(held=True)
    comp["sections"] = [s for s in comp["sections"] if s["heading"] != "follow_up"]
    comp["checks"] += [{"check": "section_held_back", "part": part, "heading": "follow_up"} for part in ("part_a", "part_b")]
    return comp


POINTERS = dict({k: v for k, v in RICH.items() if k != "held"}, composition_=two_pointers())


def held_recon() -> dict:
    """The invented list with two entries no clinician could have typed: the first carries no mark
    of 8a's, the second does (the notes disagree). The other two are marked by 8a only."""
    recon = F.reconciliation()
    first, second = recon["reconciliation"][0], recon["reconciliation"][1]
    first["dose"] = HELD_DOSE
    second["frequency"] = HELD_FREQUENCY
    second["previous"] = {"dose": HELD_PREVIOUS_DOSE, "frequency": None}
    return recon


def same_names_recon() -> dict:
    """Codex round 1 on PR #25, P1 3: two entries marked by 8a whose names differ only by a tab.
    Only the second could not have been typed."""
    base = F.reconciliation()["reconciliation"][0]
    entries = [dict(copy.deepcopy(base), entry_id=f"reconciliation.{i}", drug=drug, citation_status="citation_unverified")
               for i, drug in enumerate(("Example SR", "Example\tSR"))]
    return dict(F.reconciliation(), reconciliation=entries)


def two_alike_recon() -> dict:
    """Codex re-check 1 on PR #25, P1: amoxicillin, then two entries both named ramipril. The first
    ramipril holds a tab in its dose (it cannot be confirmed as written); the second is marked by
    8a and can be confirmed."""
    base = F.reconciliation()["reconciliation"][0]
    entries = [dict(copy.deepcopy(base), entry_id=f"reconciliation.{i}", drug=drug)
               for i, drug in enumerate(("amoxicillin", "ramipril", "ramipril"))]
    entries[1]["dose"] = "2.5mg\tstat"
    entries[2].update(dose="5mg", citation_status="citation_unverified")
    return dict(F.reconciliation(), reconciliation=entries)


def clean_recon(*held: int) -> dict:
    """Three medicines with no mark of 8a's; those named hold a tab in the dose."""
    base = F.reconciliation()["reconciliation"][0]
    entries = [dict(copy.deepcopy(base), entry_id=f"reconciliation.{i}", drug=drug)
               for i, drug in enumerate(("amoxicillin", "ramipril", "paracetamol"))]
    for i in held:
        entries[i]["dose"] = "500mg\tstat"
    return dict(F.reconciliation(), reconciliation=entries)


# --- the names of the required blocks (W10 PR B2; ruling 1 of 14 Dec 2026, correction C1) ----------
# The screen names a block by the opening words of its own first line in the draft. Every name is what it
# was at 8730776, letter for letter, but the "Held back" pointer's. 8730776 found a name by a label it
# looked for in the whole text; this is its table (messages.json, blocks.names), copied from that commit.
NAMES_AT_8730776 = {     # block: {document: (what its name was found by, the name)}
    "medications": {
        "part_a": (["MEDICATIONS:"], "\"{found}\" box"),
        "part_b": (["MEDICATIONS:"], "\"{found}\" box"),
        "part_c": (["Your medicines", "Your child's medicines"], "\"{found}\" box"),
    },
    "safety_net": {
        "part_a": (["SAFETY NET:"], "\"{found}\" block"),
        "part_b": (["SAFETY NET:"], "\"{found}\" block"),
        "part_c": (["Advice and getting help"], "\"{found}\" section"),
    },
    "pinned_line": {"part_c": (["If you have been given a number to call"], "standard seek-help line (\"{found}…\")")},
    "contradictions": {
        "part_a": (["NOTES CONFLICT"], "\"{found}\" block"),
        "part_b": (["NOTES CONFLICT"], "\"{found}\" block"),
    },
    "resuscitation_status": {
        "part_a": (["RESUSCITATION STATUS"], "\"{found}\" box"),
        "part_b": (["RESUSCITATION STATUS"], "\"{found}\" box"),
    },
    "held_back": {
        "part_a": (["Held back —"], "\"{found}\" line and the heading above it"),
        "part_b": (["Held back —"], "\"{found}\" line and the heading above it"),
    },
    "language_line": {"part_a": (["LANGUAGE:"], "\"{found}\" line")},
    "translation_header": {"part_c": (["FOR TRANSLATION"], "\"{found}\" header")},
    "identifiers_line": {"part_a": (["PATIENT IDENTIFIERS:"], "\"{found}\" line")},
    "re_line": {"part_b": (["Re:"], "\"{found}\" line")},
    "sign_off": {"part_b": (["Yours sincerely,"], "sign-off (\"{found}\" and the line below it)")},
}


def name_at_8730776(block: str, doc: str, lines: list[str]) -> str:
    """text.ts at 8730776 (`blockName`): the first label some line of the text starts with, else the first."""
    find, name = NAMES_AT_8730776[block][doc]
    found = next((f for f in find if any(line.startswith(f) for line in lines)), find[0])
    return name.replace("{found}", found)


def first_lines() -> list[tuple[str, str, str]]:
    """(document, block, first line) for every first line the renderer can print, from its own constants
    and functions: the headings through `label`, PART C for both audiences, the LANGUAGE line with the ids
    of one note line, of three and of forty. tests/test_review_blocks.py holds this list to real renders."""
    out = []
    for doc, headings in (("part_a", A_HEADINGS), ("part_b", B_HEADINGS)):
        out += [(doc, RR.BLOCK_HELD, AS.label(h)) for h in headings if h not in BOXES]
        out += [(doc, RR.BLOCK_MEDS, AS.label("medications")), (doc, RR.BLOCK_SAFETY_NET, AS.label("safety_net")),
                (doc, RR.BLOCK_RESUS, RT.HEADING), (doc, RR.BLOCK_CONFLICTS, AS.CONFLICT_HEAD)]
    out += [("part_a", RR.BLOCK_IDENTIFIERS, AS.IDENTIFIERS_LINE), ("part_b", RR.BLOCK_RE, AS.B_RE),
            ("part_b", RR.BLOCK_SIGN_OFF, AS.B_SIGN_OFF[0])]
    out += [("part_a", RR.BLOCK_LANGUAGE, AS.language_line([{"line": f"L{n:03d}"} for n in ids]))
            for ids in ((8,), (8, 12, 103), range(1, 41))]
    for audience in RN.AUDIENCES:
        out += [("part_c", RR.BLOCK_TRANSLATION, RN.translation_header([{"line": "L008"}], audience)),
                ("part_c", RR.BLOCK_MEDS, RN.HEADINGS[audience]["medicines"]),
                ("part_c", RR.BLOCK_SAFETY_NET, RN.HEADINGS[audience]["safety_net"])]
    out += [("part_c", RR.BLOCK_PINNED, line) for line in (SN.ADULT_LINE, SN.PAEDIATRIC_LINE)]
    return list(dict.fromkeys(out))


def block_names() -> list[dict]:
    """Each of those lines with the name 8730776 showed for it and the name the screen must show now."""
    out = []
    for doc, block, line in first_lines():
        was = name_at_8730776(block, doc, [line, AS.HELD_BACK_LINE] if block == RR.BLOCK_HELD else [line])
        now = f'"{line}" heading with the "Held back" line under it' if block == RR.BLOCK_HELD else was
        out.append({"doc": doc, "block": block, "first_line": line, "name_at_8730776": was, "name": now})
    return out


class _Clock:
    """Stands in for the `time` module inside the worker and the review function: a fixed
    wall clock, everything else the real thing."""

    def __init__(self):
        self.now = COMPLETED

    def time(self) -> float:
        return self.now.timestamp()

    def iso(self) -> str:
        self.now += timedelta(seconds=30)        # each write is 30 seconds after the last
        return self.now.isoformat()

    def __getattr__(self, name):
        return getattr(_real_time, name)


def _job(n: int) -> str:
    return f"01HZZZAAAAAAAAAAAAAAAAAA{n:02d}"


def strip_code_points() -> list[int]:
    """Exactly the characters Python's str.strip() removes (the dispatcher's own call)."""
    return [c for c in range(0x110000) if not 0xD800 <= c <= 0xDFFF and (chr(c) + "a" + chr(c)).strip() == "a"]


# Codex re-check 2 on PR #34, finding 6: the contexts of str.lower's final-sigma rule, and the pair Node 22's Unicode 16
# calls one name and Python 3.13's Unicode 15.1 two (U+A7CB, which 16 added, lower-cases to U+0264 there).
SIGMA_CONTEXTS = ("\u03a3\u0391\u03a3", "\u0391\u03a3", "\u0391\u03a3 \u0391", "\u03a3", "\u0391\u03a3\u0391", "\u0391'\u03a3",
                  "\u0391\u0301\u03a3", "\u0391\u03a3\u0301", "\u0391\u03a3\u0301\u0391", "1\u03a3", "\u0391\u03a31",
                  "\u0391.\u03a3", "\u0391\u03a3.\u0391", "\u039f\u0394\u03a5\u03a3\u03a3\u0395\u03a5\u03a3")
UNICODE_16_PAIR = ("QZ\ua7cb", "QZ\u0264")


def lower_cases() -> list[dict]:
    """Python's own str.lower on: every character it changes, in one string; the final-sigma contexts; and the
    Unicode 16 pair. The SPA's pyLower must give the same, to the letter (pyLower.test.ts)."""
    every = " ".join(chr(c) for c in range(0x110000) if chr(c).lower() != chr(c))
    return [{"text": t, "lower": t.lower()} for t in (every, *SIGMA_CONTEXTS, *UNICODE_16_PAIR)]


def name_pairs() -> list[dict]:
    """Two names, and whether 5a calls them one name (`strip().lower()`): the SPA's duplicate check must agree
    (drafts.test.ts)."""
    pairs = [UNICODE_16_PAIR, ("\u03a3\u0391\u03a3", "\u03c3\u03b1\u03c2"), ("\u0391\u03a3", "\u03b1\u03c3"),
             ("\u0391'\u03a3", "\u03b1'\u03c2"), ("\u0130nsulin", "i\u0307nsulin"), (" Ramipril\u3000", "ramipril")]
    return [{"a": a, "b": b, "same": a.strip().lower() == b.strip().lower()} for a, b in pairs]


ROW_CHECKS = ("previous_missing", "previous_on_unchanged_tag")


def row_checks() -> list[dict]:
    """Step 5a's own answer (reconcile.group_reconciliation) to the two checks that read an entry's change word and its
    earlier values alone, for every change word and for boxes blank and not blank as Python reads them (U+FEFF is not
    blank to it; U+001C is). While an entry is edited the screen shows each only where 5a would still give it (Codex
    re-check 3 on PR #34, decision 61, ruling 3; recheck3pr34.test.tsx)."""
    cases = [(tag, dose, frequency) for tag in RC.record_reconciliation_schema()["properties"]["drugs"]["items"]["properties"]["tag"]["enum"]
             for dose in ("", " \u3000", "\x1c", "\ufeff", "5mg") for frequency in ("", "\u2003", "OD")]
    wire = {"drugs": [{"drug": f"invented {i}", "tag": tag, "basis": "documented", "dose": "", "route": "", "frequency": "",
                       "previous_dose": dose, "previous_frequency": frequency, "conflict": False, "cites": []}
                      for i, (tag, dose, frequency) in enumerate(cases)]}
    entries, _ = RC.group_reconciliation(wire, {"L001": "An invented line."}, frozenset())
    return [{"tag": tag, "previous_dose": dose, "previous_frequency": frequency,
             "checks": [c for c in entry["checks"] if c in ROW_CHECKS]}
            for (tag, dose, frequency), entry in zip(cases, entries, strict=True)]


def notes_hash_cases() -> list[dict]:
    def case(name, notes):
        stripped = notes.strip()
        return {"name": name, "notes": notes,
                "sha256": hashlib.sha256(stripped.encode("utf-8")).hexdigest() if stripped else None}
    body = "58F admitted with cough.\nPlan: home today."
    cases = [case("plain", body), case("interior whitespace kept", "a  b\t c\n\n d"),
             case("interior CRLF kept", "line one\r\nline two"),
             case("trailing newline", body + "\n"), case("leading spaces", "   " + body),
             case("U+FEFF at both ends is kept (JavaScript trim removes it)", "﻿" + body + "﻿"),
             case("U+200B at both ends is kept", "​" + body + "​"),
             case("an astral character", "Temp 38.2 \U0001F321 settled"),
             case("NFC is not normalised", "café"), case("NFD is not normalised", "café"),
             case("empty after strip", " \n\t\x1c\x85 "), case("only U+FEFF is not empty", "﻿")]
    for cp in strip_code_points():
        cases.append(case(f"U+{cp:04X} at both ends is removed", chr(cp) + body + chr(cp)))
    return cases


def build(fake_ddb, load_dispatcher, load_worker, load_review, monkeypatch) -> dict:
    clock = _Clock()
    dispatcher, worker = load_dispatcher(), load_worker()
    monkeypatch.setattr(worker, "time", clock)
    monkeypatch.setattr(worker, "_now_iso", lambda: COMPLETED.isoformat())
    counter = iter(range(1, 100))
    jobs: dict[str, str] = {}
    inputs: dict[str, dict] = {}
    app_box: list = []

    def app():
        if not app_box:                       # loaded after the worker: both are `src/generate` modules
            review = load_review()
            monkeypatch.setattr(review, "time", clock)
            monkeypatch.setattr(review, "_now_iso", clock.iso)
            app_box.append(review)
        return app_box[0]

    def seed(name, **kw):
        job = jobs[name] = _job(next(counter))
        outcome, notes, _trace = F.released(**kw)
        F.seed(fake_ddb, dispatcher, worker, outcome, notes, job=job)
        inputs[name] = {"job_id": job, "notes": notes,
                        "input_sha256": F.gen_row(fake_ddb, job=job)["input_sha256"]["S"]}
        return job

    def call(job, method, body=None, user=F.USER):
        evt = http_api_event(user, body=F.with_number(app(), body), method=method, path="/generations/{id}/review",
                             path_params={"id": job})
        evt["requestContext"]["requestId"] = "req-fixture"
        evt.update(F.contract_query(app()))
        resp = app().lambda_handler(evt, None)
        return resp["statusCode"], json.loads(resp["body"])

    def get(job):
        status, v = call(job, "GET")
        assert status == 200, v
        return v

    def post(job, v, unit, action, edit=None, expect=201):
        body = {"unit": unit, "action": action, "review_rev": v["review_rev"],
                "base_sha256": v["units"][unit]["sha256"]}
        if edit is not None:
            body["edit"] = edit
        status, out = call(job, "POST", body)
        assert status == expect, (unit, action, status, out)
        return out

    def rows(v, confirmed=True):
        return [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], confirmed=confirmed)
                for e in v["units"][U5A]["entries"]]

    def steps(job):
        v = get(job)
        v = post(job, v, U5A, "edit", {"discharge_status": v["units"][U5A]["discharge_status"],
                                        "entries": rows(v)})
        return post(job, v, U5B, "accept")

    def accepted(job):
        """Both step units accepted as drafted: a review in which neither was ever changed, the only kind that
        hears S9 and S10 (ruling D on Codex round 1 on PR #26). (`steps` confirms the marks, which is a change.)"""
        return post(job, post(job, get(job), U5A, "accept"), U5B, "accept")

    def edit_b(job, v):
        text = v["units"]["part_b"]["text"]
        assert text.count(B_BEFORE) == 1
        return post(job, v, "part_b", "edit", {"text": text.replace(B_BEFORE, B_AFTER)})

    def final_hashes(job, v) -> dict:
        out = {}
        for doc in RR.DOCS:
            state = v["units"][doc]["state"]
            item = F.rev_rows(fake_ddb, job=job)[f"REV#{job}#{doc}#{state['seq']:02d}"]
            out[doc] = item["rev_final_sha256"].get("S")       # None for a rejected document
        return out

    views, refusals, released = {}, {}, {}

    # --- the states of one review ---------------------------------------------------------
    views["fresh"] = get(seed("fresh", **RICH))

    job = seed("steps_decided", **RICH)
    views["steps_decided"] = steps(job)

    job = seed("one_document_decided", **RICH)
    views["one_document_decided"] = post(job, steps(job), "part_a", "accept")

    job = seed("two_documents_decided", **RICH)
    views["two_documents_decided"] = edit_b(job, post(job, steps(job), "part_a", "accept"))

    # ... then the advice is changed: every document's text changes, and the hand-edited
    # letter loses its decision whatever its text (ADR-013 decision 6).
    job = seed("after_step_edit", **RICH)
    v = edit_b(job, post(job, steps(job), "part_a", "accept"))
    views["before_step_edit"] = v
    views["after_step_edit"] = post(job, v, U5B, "edit", {"advice": "Come back if you feel worse."})

    # Codex re-check 2 on PR #34, finding 4: what review_app's reset rule keeps when a step unit is decided again, from
    # two_documents_decided (A accepted, B edited). The sequence test's model of the server is held to these
    # (sequence.test.tsx). A step rejection keeps every decision whose content is current; confirmed again
    # unchanged, the review can finish from it (A and B kept, C rejected).
    job = seed("reset_advice", **RICH)
    v = edit_b(job, post(job, steps(job), "part_a", "accept"))
    views["reset_advice_rejected"] = v = post(job, v, U5B, "reject")
    views["reset_advice_reconfirmed"] = v = post(job, v, U5B, "accept")
    views["reset_finished"] = v = post(job, v, "part_c", "reject")
    assert v["finalised"] is True
    job = seed("reset_medicines", **RICH)
    v = edit_b(job, post(job, steps(job), "part_a", "accept"))
    views["reset_medicines_rejected"] = post(job, v, U5A, "reject")
    job = seed("reset_medicines_changed", **RICH)
    v = edit_b(job, post(job, steps(job), "part_a", "accept"))
    changed = rows(v)
    changed[0]["dose"] = "250mg"
    views["reset_medicines_changed"] = post(job, v, U5A, "edit", {"discharge_status": v["units"][U5A]["discharge_status"],
                                                                  "entries": changed})

    job = seed("finalised_mixed", **RICH)
    v = post(job, edit_b(job, post(job, steps(job), "part_a", "accept")), "part_c", "reject")
    assert v["finalised"] is True
    views["finalised_mixed"], released["finalised_mixed"] = v, final_hashes(job, v)
    status, refusals["finalised"] = call(job, "POST", {
        "unit": "part_c", "action": "accept", "review_rev": v["review_rev"],
        "base_sha256": v["units"]["part_c"]["sha256"]})
    assert status == 409

    job = seed("finalised_all", **RICH)
    v = steps(job)
    for doc in RR.DOCS:
        v = post(job, v, doc, "accept")
    assert v["finalised"] is True and all(v["units"][d]["can_release"] for d in RR.DOCS)
    views["finalised_all"], released["finalised_all"] = v, final_hashes(job, v)

    job = seed("all_rejected", **RICH)
    v = steps(job)
    for doc in RR.DOCS:
        v = post(job, v, doc, "reject")
    assert v["finalised"] is False
    views["all_rejected"] = v

    job = seed("two_rejected", **RICH)          # the third decision flips the row unless it is a Reject
    v = steps(job)
    for doc in ("part_a", "part_b"):
        v = post(job, v, doc, "reject")
    views["two_rejected"] = v

    job = seed("step_rejected", **RICH)
    views["step_rejected"] = post(job, get(job), U5A, "reject")

    # A 5a edit: one dose changed, one entry added, the rest confirmed.
    job = seed("medicines_edited", **RICH)
    v = get(job)
    edited = rows(v)
    edited[0]["dose"] = "250mg"
    edited.append({"entry_id": None, "drug": F.SENTINEL_EDIT, "tag": "new", "dose": "40mg", "frequency": "OD"})
    views["medicines_edited"] = post(job, v, U5A, "edit", {"discharge_status": "listed", "entries": edited})

    # PART C cannot be final under this status (ADR-013 decision 15).
    recon = F.reconciliation("not_documented")
    recon["reconciliation"] = []
    job = seed("part_c_blocked", recon=recon)
    v = post(job, post(job, get(job), U5A, "accept"), U5B, "accept")
    views["part_c_blocked"] = v
    refusals["clinician_note_in_part_c"] = post(job, v, "part_c", "accept", expect=422)

    # --- real refusals ----------------------------------------------------------------------
    job, v = jobs["fresh"], views["fresh"]
    refusals["marks_unresolved"] = post(job, v, U5A, "accept", expect=409)
    refusals["marks_unresolved_one"] = post(job, v, U5A, "edit", expect=409, edit={
        "discharge_status": "listed",
        "entries": [dict(r, confirmed=(i != 1)) for i, r in enumerate(rows(v))]})
    refusals["unit_order"] = post(job, v, "part_a", "accept", expect=409)
    refusals["status_active"] = post(job, v, U5A, "edit", expect=409, edit={
        "discharge_status": "none_required", "entries": rows(v)})
    refusals["status_empty"] = post(job, v, U5A, "edit", expect=409, edit={
        "discharge_status": "listed", "entries": []})
    long_dose = rows(v)
    long_dose[2]["dose"] = "x" * (RR.MAX_FIELD_CHARS + 1)
    refusals["edit_invalid_field"] = post(job, v, U5A, "edit", expect=422, edit={
        "discharge_status": "listed", "entries": long_dose})
    refusals["edit_invalid_advice"] = post(job, v, U5B, "edit", expect=422, edit={"advice": "See [the] leaflet"})
    refusals["advice_not_readable"] = post(job, v, U5B, "edit", expect=422, edit={
        "advice": "Return if worse.\nFOLLOW UP: see the GP in 2 days."})

    job, v = jobs["steps_decided"], views["steps_decided"]
    a_text = v["units"]["part_a"]["text"]
    assert a_text.count("\nMEDICATIONS:\n") == 1
    refusals["required_block_missing"] = post(job, v, "part_a", "edit", expect=422, edit={
        "text": a_text.replace("\nMEDICATIONS:\n", "\nMEDICINES:\n")})
    refusals["edit_invalid_text"] = post(job, v, "part_a", "edit", expect=422, edit={"text": "  \n"})
    behind = dict(v, review_rev=v["review_rev"] - 1)
    refusals["stale"] = post(job, behind, "part_a", "accept", expect=409)

    status, refusals["not_found"] = call(jobs["fresh"], "GET", user=F.OTHER_USER)
    assert status == 404

    # The stored documents no longer match a re-render: the whole generation is closed.
    job = seed("rerender_mismatch", **RICH)
    res = F.res_row(fake_ddb, job=job)
    res["summary"] = {"S": res["summary"]["S"].replace("Cough and fever.", "Cough.")}
    status, refusals["rerender_mismatch"] = call(job, "GET")
    assert status == 409

    job = seed("expired", **RICH)
    clock.now = COMPLETED + timedelta(hours=25)
    status, refusals["outputs_unavailable"] = call(job, "GET")
    assert status == 410

    # How the review function itself normalises a document's final text and the advice. The
    # SPA compares a text it sent with the text in a later view (a decision whose answer was
    # lost), so its two normalising functions are held to these.
    clock.now = COMPLETED + timedelta(minutes=30)       # the scenario above left the clock past expiry
    st = app()._load(F.USER, jobs["steps_decided"], {})
    banner = st.render["banner"]
    b_text, c_body = st.render["part_b"], st.render["c_body"]
    endings = ["", "\n", "\n\n\n", "  \t\n", "\x0b\x0c", "\x1c\x1d\x1e\x1f", "\x85", "\xa0", "\u2028\u2029",
               "\u3000", "\ufeff", "\u200b"]
    def or_refused(fn, *args):
        """The server's result, or None where the server refuses the text: a control character,
        or a character it does not strip left on the end of a protected last line."""
        try:
            return fn(*args)
        except RR.ReviewError as exc:
            assert exc.code in ("edit_invalid", "required_block_missing"), exc.code
            return None

    documents = [{"doc": "part_b", "banner": None, "sent": b_text.rstrip() + e,
                  "final": or_refused(RR.final_document, "part_b", st.render, b_text.rstrip() + e)} for e in endings]
    documents += [{"doc": "part_c", "banner": banner, "sent": lead + c_body.rstrip() + e,
                   "final": or_refused(RR.final_document, "part_c", st.render, lead + c_body.rstrip() + e)}
                  for lead in ("", banner, banner + "\n", banner + "\n\n\n") for e in ("", "\n", " \x85\n")]
    advice = [{"sent": raw, "clean": or_refused(RR.clean_advice, raw)} for raw in (
        "Come back if worse.", "  Come back if worse.  \n", "\x1c\x85Come back.\x85", "\x85Come back.\x85",
        "One.  \nTwo.\xa0\n\nThree.", "\ufeffKept.\ufeff", "Line.\xa0\nNext.\u3000", "", "   \n ")]
    assert sum(1 for c in documents if c["final"] is not None) >= 15 and any(c["final"] is None for c in documents)

    # One medicines field, as the review function cleans it (apply_5a_edit -> _text_field). The
    # SPA decides between an accept and an edit, and whether to warn of lost edits, on fields
    # normalised the same way (Codex re-check 1, finding 9).
    def field(raw):
        return RR._text_field(raw, 0, "dose", False)

    typed = ["500mg", " 500mg", "500mg ", "  500mg  ", "\x85500mg\x85", "\xa0500mg\xa0", "\u3000500mg", "500mg\u2028",
             "500 mg  twice", "", "   ", " \xa0\u3000 ", None, "\ufeff500mg\ufeff", "\u200b500mg", "\x1c500mg", "500mg\t",
             "[500mg]", "x" * 121, HELD_DOSE]
    fields, fields_refused = [], []
    for raw in typed:
        try:
            fields.append({"sent": raw, "clean": field(raw)})
        except RR.ReviewError as exc:
            assert exc.code == "edit_invalid", exc.code
            fields_refused.append(raw)
    assert len(fields) >= 12 and len(fields_refused) >= 3

    # --- W10 PR B: a value the draft wrote ----------------------------------------------------
    # (Seeded last, so that every earlier generation keeps the job id it had.)
    # Entries the review marks because no clinician could have typed them, the refusal that names
    # them (S3 (c): several marked, some of them these), the same entries sent back as written
    # (S4), and the list once each has been changed.
    job = seed("held_entries", recon=held_recon(), advice=True)
    views["held_entries"] = v = get(job)
    assert [e["not_typable_fields"] for e in v["units"][U5A]["entries"]] == [
        ["dose"], ["frequency", "previous_dose"], [], []]
    refusals["marks_unresolved_not_typable_some"] = post(job, v, U5A, "accept", expect=409)
    refusals["edit_invalid_held_field"] = post(job, v, U5A, "edit", expect=422, edit={
        "discharge_status": "listed", "entries": rows(v)})
    fixed = rows(v)
    fixed[0]["dose"], fixed[1]["frequency"], fixed[1]["previous_dose"] = "500mg", "OD", "5mg"
    views["held_entries_changed"] = post(job, v, U5A, "edit", {"discharge_status": "listed", "entries": fixed})
    # S3 (a) and (b): one entry and it is such an entry; several and all are.
    job = seed("held_one", recon=clean_recon(1))
    views["held_one"] = v = get(job)
    refusals["marks_unresolved_not_typable_one"] = post(job, v, U5A, "accept", expect=409)
    job = seed("held_all", recon=clean_recon(0, 2))
    refusals["marks_unresolved_not_typable_all"] = post(job, get(job), U5A, "accept", expect=409)
    # The draft's advice that cannot be confirmed as written (S6), and its refusal.
    job = seed("advice_not_typable", advice=HELD_ADVICE)
    views["advice_not_typable"] = v = get(job)
    assert v["units"][U5B]["can_confirm"] is False
    refusals["advice_not_typable"] = post(job, v, U5B, "accept", expect=409)

    # --- Codex round 1 on PR #25 ---------------------------------------------------------------
    # P1 3: a refusal names entries by place. Two entries that read the same in a sentence; and the
    # places of a list sent with its first entry removed (every later entry is one place earlier,
    # as its heading on the screen is one number lower).
    job = seed("same_names", recon=same_names_recon())
    views["same_names"] = v = get(job)
    refusals["marks_unresolved_same_names"] = post(job, v, U5A, "accept", expect=409)
    job, v = jobs["fresh"], views["fresh"]
    refusals["marks_unresolved_first_removed"] = post(job, v, U5A, "edit", expect=409, edit={
        "discharge_status": "listed", "entries": rows(v, confirmed=False)[1:]})
    refusals["status_active_first_removed"] = post(job, v, U5A, "edit", expect=409, edit={
        "discharge_status": "none_required", "entries": rows(v)[1:]})

    # --- Codex re-check 1 on PR #25 ---------------------------------------------------------------
    # P1: a refusal describes the list as it was sent. Codex's list, the refusal of its accept,
    # and the refusal of the same list sent again with its first entry removed: the held ramipril
    # is entry 2 in the first and entry 1 in the second.
    job = seed("two_alike", recon=two_alike_recon())
    views["two_alike"] = v = get(job)
    refusals["marks_unresolved_two_alike"] = post(job, v, U5A, "accept", expect=409)
    refusals["edit_invalid_two_alike_first_removed"] = post(job, v, U5A, "edit", expect=422, edit={
        "discharge_status": "listed", "entries": rows(v, confirmed=False)[1:]})

    # --- W10 PR B2 ----------------------------------------------------------------------------------
    # What the review function says of a block that is missing, moved or without its blank line, in PART A, B
    # and C; and two "Held back" pointers in one document, each named for itself. `sent`: the exact edit a
    # refusal answers, where a screen test sends that edit itself.
    sent = {}

    def with_block_put(v, doc, i, above):
        """A document's text with its i-th required block put above another, or (None) at the end."""
        lines, blocks = v["units"][doc]["text"].split("\n"), v["units"][doc]["required_blocks"]
        at, end = blocks[i]["start_line"], blocks[i]["end_line"]
        gone = end + (lines[end] == "")                           # with the blank line under it, if it has one
        to = len(lines) if above is None else blocks[above]["start_line"]
        rest = lines[:at] + lines[gone:]
        to -= gone - at if to > at else 0
        return "\n".join(rest[:to] + lines[at:end] + [""] + rest[to:])

    def with_line_under(v, doc, i, line):
        """A document's text with `line` straight under its i-th required block, or (None) the blank line gone."""
        lines, end = v["units"][doc]["text"].split("\n"), v["units"][doc]["required_blocks"][i]["end_line"]
        assert lines[end] == ""
        return "\n".join(lines[:end] + ([] if line is None else [line]) + lines[end + (1 if line is None else 0):])

    def blocks_of(v, doc, name):
        return [i for i, b in enumerate(v["units"][doc]["required_blocks"]) if b["block"] == name]

    def refuse(name, job, v, doc, text):
        refusals[name] = post(job, v, doc, "edit", expect=422, edit={"text": text})
        assert refusals[name]["error"] == "required_block_missing", refusals[name]

    job = seed("two_pointers", **dict(POINTERS, recon=clean_recon()))
    views["two_pointers"] = v = accepted(job)
    [identifiers], [first, second] = blocks_of(v, "part_a", RR.BLOCK_IDENTIFIERS), blocks_of(v, "part_a", RR.BLOCK_HELD)
    refuse("pointer_moved", job, v, "part_a", with_block_put(v, "part_a", second, identifiers))
    changed = v["units"]["part_a"]["text"].split("\n")
    assert changed[v["units"]["part_a"]["required_blocks"][second]["start_line"] + 1] == AS.HELD_BACK_LINE
    changed[v["units"]["part_a"]["required_blocks"][second]["start_line"] + 1] = "See the notes."
    refuse("pointer_changed", job, v, "part_a", "\n".join(changed))

    # S9 and S10, in a review where neither step unit was ever changed, with every block there is. And a
    # medicine typed straight under the box, which keeps the sentence that points to the medicines list (E).
    unchanged = dict(RICH, recon=clean_recon())
    job = seed("steps_accepted", **unchanged)
    views["steps_accepted"] = v = accepted(job)
    [identifiers], [meds] = blocks_of(v, "part_a", RR.BLOCK_IDENTIFIERS), blocks_of(v, "part_a", RR.BLOCK_MEDS)
    [re_line], [sign_off] = blocks_of(v, "part_b", RR.BLOCK_RE), blocks_of(v, "part_b", RR.BLOCK_SIGN_OFF)
    [header], [meds_c] = blocks_of(v, "part_c", RR.BLOCK_TRANSLATION), blocks_of(v, "part_c", RR.BLOCK_MEDS)
    [advice_a] = blocks_of(v, "part_a", RR.BLOCK_SAFETY_NET)
    sent["block_moved_first_a"] = {"text": with_block_put(v, "part_a", identifiers, None)}
    sent["block_not_ended_a"] = {"text": with_line_under(v, "part_a", advice_a, "Ring the ward on Monday.")}
    refuse("block_moved_first_a", job, v, "part_a", sent["block_moved_first_a"]["text"])
    refuse("block_moved_between_a", job, v, "part_a", with_block_put(v, "part_a", meds, identifiers))
    refuse("block_moved_last_b", job, v, "part_b", with_block_put(v, "part_b", sign_off, re_line))
    refuse("block_moved_between_c", job, v, "part_c", with_block_put(v, "part_c", meds_c, header))
    refuse("block_not_ended_c", job, v, "part_c", with_line_under(v, "part_c", meds_c, None))
    refuse("block_not_ended_a", job, v, "part_a", sent["block_not_ended_a"]["text"])
    refuse("block_medicine_typed_under_a", job, v, "part_a", with_line_under(v, "part_a", meds, "- Ibuprofen 400mg PRN \u2014 NEW"))

    # Two of the same edits in a review that WAS changed (the marks were confirmed): today's sentence (D).
    job, v = jobs["steps_decided"], views["steps_decided"]
    [identifiers], [meds] = blocks_of(v, "part_a", RR.BLOCK_IDENTIFIERS), blocks_of(v, "part_a", RR.BLOCK_MEDS)
    [meds_c] = blocks_of(v, "part_c", RR.BLOCK_MEDS)
    refuse("block_moved_between_a_changed_review", job, v, "part_a", with_block_put(v, "part_a", meds, identifiers))
    refuse("block_not_ended_c_changed_review", job, v, "part_c", with_line_under(v, "part_c", meds_c, None))

    # K2: a step unit is decided again after a refusal, and the very same text of PART A is sent again.
    # The same generation twice more, so that each review is the one the screen would then be in.
    for name, unit, action, edit, after in (
            ("medicines_accepted_again", U5A, "accept", None, "after_the_medicines"),
            ("advice_changed_later", U5B, "edit", {"advice": "Come back if you feel worse."}, "after_the_advice")):
        job = seed(name, **unchanged)
        before = accepted(job)
        assert before["units"]["part_a"]["text"] == views["steps_accepted"]["units"]["part_a"]["text"]
        views[name] = v = post(job, before, unit, action, edit)
        for text in ("block_moved_first_a", "block_not_ended_a"):
            refuse(f"{text}_{after}", job, v, "part_a", sent[text]["text"])

    # Codex round 1 on PR #26, finding 4: every refusal of a document edit whose sentence is about the text.
    # (The others are above: a block, a note in PART C, a text that cannot be saved.) This one is longer than a
    # request may be.
    refusals["payload_too_large"] = post(jobs["steps_accepted"], views["steps_accepted"], "part_a", "edit", expect=413,
                                         edit={"text": "x" * 200_001})
    # ... and one that a request may carry and the record may not (Codex re-check 1 on PR #26, finding 3): the
    # document with 51,000 characters of three bytes each after it, sent as a browser writes it.
    v = views["steps_accepted"]
    status, refusals["review_state_too_large"] = call(jobs["steps_accepted"], "POST", json.dumps({
        "unit": "part_a", "action": "edit", "review_rev": v["review_rev"], "base_sha256": v["units"]["part_a"]["sha256"],
        "contract": app().CONTRACT, "edit": {"text": v["units"]["part_a"]["text"] + "\u20ac" * 51_000}}, ensure_ascii=False))
    assert status == 413, refusals["review_state_too_large"]

    # Codex re-check 2 on PR #25, P2: the retry after an entry was put back, with the list the medicines
    # editor then holds (drafts.ts, `payloadOf`), and the review function's answer to that very list.
    def retry(name, status, ticked, expect, change=lambda rows: None):
        rows_ = [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], confirmed=i in ticked)
                 for i, e in enumerate(views["fresh"]["units"][U5A]["entries"])]
        change(rows_)
        sent[name] = {"discharge_status": status, "entries": rows_}
        refusals[name] = post(jobs["fresh"], views["fresh"], U5A, "edit", expect=expect, edit=sent[name])

    retry("status_active_first_put_back", "none_required", (1, 2, 3), 409)
    retry("edit_invalid_first_put_back", "listed", (), 422, lambda rows_: rows_[3].update(dose="x" * (RR.MAX_FIELD_CHARS + 1)))

    # Codex re-check 3 on PR #34, finding 6: what review_app records when a unit is decided again, from
    # two_documents_decided. One counter per unit, kept when a reset drops its decision; "edited" or "accepted_unchanged"
    # from the content and not from the button; and a document accepted is the text rendered now, never an earlier
    # correction. The sequence test's model is held to these (sequence.test.tsx). Last, so that no job id above moves.
    def two_decided(name):
        job = seed(name, **RICH)
        return job, edit_b(job, post(job, steps(job), "part_a", "accept"))

    job, v = two_decided("counted_medicines")
    listed = rows(v)
    listed[0]["dose"] = "250mg"
    v = post(job, v, U5A, "edit", {"discharge_status": v["units"][U5A]["discharge_status"], "entries": listed})
    views["counted_advice_confirmed"] = v = post(job, v, U5B, "accept")
    views["counted_medicines_confirmed"] = post(job, v, U5A, "accept")
    job, v = two_decided("counted_letter")
    views["counted_letter_rejected"] = v = post(job, v, "part_b", "reject")
    views["counted_letter_accepted"] = post(job, v, "part_b", "accept")
    job, v = two_decided("counted_letter_typed_back")
    views["counted_letter_typed_back"] = post(job, v, "part_b", "edit", {"text": v["units"]["part_b"]["text"]})
    job, v = two_decided("counted_advice")
    drafted = v["units"][U5B]["advice_text"]
    v = post(job, v, U5B, "edit", {"advice": "Come back if you feel worse."})
    views["counted_advice_edited_confirmed"] = v = post(job, v, U5B, "accept")
    views["counted_advice_typed_back"] = post(job, v, U5B, "edit", {"advice": drafted})

    # Codex re-check 4 on PR #34 (decisions 63 and 65). A saved rename: amoxicillin taken out and ramipril's entry
    # given its name. And one name in the list twice, by hand both times (one entry renamed, one added), as saved and
    # in a finished review. Last again, so that no job id above moves.
    job = seed("renamed", **RICH)
    v = get(job)
    _, *kept = rows(v)
    kept[0]["drug"] = "amoxicillin"
    views["renamed"] = post(job, v, U5A, "edit", {"discharge_status": "listed", "entries": kept})
    job = seed("named_twice", **RICH)
    v = get(job)
    listed = rows(v)
    listed[0]["drug"] = F.SENTINEL_EDIT
    listed.append({"entry_id": None, "drug": F.SENTINEL_EDIT, "tag": "new"})
    views["named_twice"] = v = post(job, v, U5A, "edit", {"discharge_status": "listed", "entries": listed})
    v = post(job, v, U5B, "accept")
    for doc, action in (("part_a", "accept"), ("part_b", "reject"), ("part_c", "reject")):
        v = post(job, v, doc, action)
    assert v["finalised"] is True
    views["named_twice_finished"], released["named_twice_finished"] = v, final_hashes(job, v)

    return copy.deepcopy({
        "about": "Built by tests/build_review_views.py from the real review function on an invented "
                 "generation. Do not edit by hand.",
        "views": views, "refusals": refusals, "released_final_sha256": released, "inputs": inputs,
        "sent": sent, "block_names": block_names(),
        "notes_hash_cases": notes_hash_cases(), "strip_code_points": strip_code_points(),
        "lower_cases": lower_cases(), "name_pairs": name_pairs(), "row_checks": row_checks(),
        "normal_cases": {"documents": documents, "advice": advice, "fields": fields, "fields_refused": fields_refused},
    })


def dumps(data: dict) -> str:
    return json.dumps(data, sort_keys=True, indent=1, ensure_ascii=True) + "\n"
