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

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "ui-spa" / "src" / "test" / "fixtures" / "review-views.json"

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
        evt = http_api_event(user, body=body, method=method, path="/generations/{id}/review",
                             path_params={"id": job})
        evt["requestContext"]["requestId"] = "req-fixture"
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

    return copy.deepcopy({
        "about": "Built by tests/build_review_views.py from the real review function on an invented "
                 "generation. Do not edit by hand.",
        "views": views, "refusals": refusals, "released_final_sha256": released, "inputs": inputs,
        "notes_hash_cases": notes_hash_cases(), "strip_code_points": strip_code_points(),
        "normal_cases": {"documents": documents, "advice": advice, "fields": fields, "fields_refused": fields_refused},
    })


def dumps(data: dict) -> str:
    return json.dumps(data, sort_keys=True, indent=1, ensure_ascii=True) + "\n"
