"""A9 checks on the W10 integration candidate (18 Dec 2026).

Behaviour the hazard log relies on, pinned on the combined code: HAZ-11 (every REV# item
reaches the WORM ledger), HAZ-12 (a language need in A and C), HAZ-24 (a rejected summary
beside an approved GP letter) and HAZ-02 / HAZ-03 (the fixed resuscitation wording and the
pinned seek-help line). Nothing here changes what the code does. Every value is invented
(tests/review_fixture.py); the resuscitation line L009 is invented for these tests only.
"""

from __future__ import annotations

import json

import pytest
from botocore.exceptions import ClientError

import review_fixture as F
from test_ledger_recovery import _record, _resources, ledger  # noqa: F401
from test_review import _full_flow_with_edits, _names_of, finalise, gate, post, through_steps  # noqa: F401

import review_render as RR  # noqa: E402  (review_fixture put src/generate on the path)
from pipeline import assemble as AS  # noqa: E402
from pipeline import render as RN  # noqa: E402
from pipeline import route as RT  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402

RESUS_LINE = "Resuscitation discussed with the patient and family; form completed on the ward."


def _generation(gate, monkeypatch, *, language=False, paediatric=False, resus=None):
    """The invented generation, with a language need, a paediatric patient or a resuscitation
    block that the real route step rendered, where a test asks for one. For a paediatric
    patient only the age group changes (it chooses the audience and the pinned line); the
    invented notes still describe an adult."""
    if resus is not None:
        monkeypatch.setattr(F, "LINES", {**F.LINES, "L009": RESUS_LINE})
        monkeypatch.setattr(F, "RESUS", resus)
    kw = {"language": language}
    if paediatric:
        adult_facts = F.facts
        monkeypatch.setattr(F, "facts", lambda **k: dict(adult_facts(**k), age_group="child"))
        composition = F.composition()
        composition["age_group"] = "child"
        patient = F.patient_version()
        patient["audience"] = "parent_or_carer"
        kw.update(composition_=composition, patient=patient)
    app, _ = gate(**kw)
    return app


def _accept_all(app, v):
    for doc in RR.DOCS:
        status, v = post(app, v, doc, "accept")
        assert status == 201, v
    assert v["finalised"] is True
    return v


def _refused_for(app, v, doc, edited):
    status, out = post(app, v, doc, "edit", {"text": edited})
    assert status == 422, out
    return out["error"], out["detail"]["block"]


# --- HAZ-11: every REV# item the review function writes reaches the WORM ledger ---------------------

def test_every_rev_item_a_review_writes_reaches_the_ledger_verbatim_and_once(gate, fake_ddb, ledger):
    app, _ = gate()
    v = _full_flow_with_edits(app)
    revs = list(F.rev_rows(fake_ddb).values())
    assert len(revs) == v["review_rev"] == 5           # one REV# item for each recorded decision
    consumer, s3 = ledger
    records = [_record(n, row) for n, row in enumerate(revs, 1)]
    assert consumer.lambda_handler({"Records": records}, None) == {"batchItemFailures": []}
    written = [c.kwargs for c in s3.put_object.call_args_list]
    assert [json.loads(w["Body"])["new_image"] for w in written] == revs
    assert len({w["Key"] for w in written}) == len(revs)


def test_rev_items_whose_ledger_writes_fail_are_reported_and_then_recovered_by_event(gate, fake_ddb, ledger):
    app, _ = gate()
    _full_flow_with_edits(app)
    revs = list(F.rev_rows(fake_ddb).values())
    records = [_record(n, row) for n, row in enumerate(revs, 1)]
    consumer, s3 = ledger
    failure = ClientError({"Error": {"Code": "SlowDown", "Message": "synthetic"}}, "PutObject")
    s3.put_object.side_effect = [failure if n % 2 else None for n in range(1, len(revs) + 1)]
    failed = [f["itemIdentifier"] for f in consumer.lambda_handler({"Records": records}, None)["batchItemFailures"]]
    assert failed == ["1", "3", "5"]
    # The recovery path (ADR-015) replays the missing events, here every REV# item that failed.
    s3.reset_mock(side_effect=True)
    missing = [r for r in records if r["dynamodb"]["SequenceNumber"] in failed]
    assert consumer.lambda_handler({"Records": missing}, None) == {"batchItemFailures": []}
    assert [json.loads(c.kwargs["Body"])["new_image"] for c in s3.put_object.call_args_list] == \
        [r["dynamodb"]["NewImage"] for r in missing]


def test_the_ledger_reads_the_whole_audit_stream_with_no_filter():
    mapping = _resources()["LedgerStreamMapping"]
    assert "EventSourceArn: !GetAtt AuditTable.StreamArn" in mapping
    assert "FilterCriteria" not in mapping


# --- HAZ-12: a language need is in A and in C, and is released in both -------------------------------

@pytest.mark.parametrize("paediatric", [False, True])
def test_a_language_need_puts_its_line_in_a_and_its_header_in_c_and_both_are_released(
        gate, fake_ddb, monkeypatch, paediatric):
    app = _generation(gate, monkeypatch, language=True, paediatric=paediatric)
    v = through_steps(app)
    header = RN.TRANSLATION_HEADER["parent_or_carer" if paediatric else "adult"]
    language = AS.LANGUAGE_LINE.format(ids="L008")
    assert "language_line" in _names_of(v, "part_a") and "translation_header" in _names_of(v, "part_c")
    c = v["units"]["part_c"]["text"]
    assert c.count(header) == 1
    assert _refused_for(app, v, "part_c", c.replace(header, "Removed by the editor.")) == \
        ("required_block_missing", "translation_header")
    v = _accept_all(app, v)
    assert language in v["units"]["part_a"]["final_text"]
    assert header in v["units"]["part_c"]["final_text"]
    assert v["units"]["part_a"]["can_release"] and v["units"]["part_c"]["can_release"]


def test_without_a_language_need_neither_the_line_nor_any_header_is_released(gate, fake_ddb):
    app, _ = gate()
    v = finalise(app)
    assert not any(h in v["units"]["part_c"]["final_text"] for h in RN.TRANSLATION_HEADER.values())
    assert AS.LANGUAGE_LINE.split("{")[0] not in v["units"]["part_a"]["final_text"]


# --- HAZ-24: a rejected summary beside an approved GP letter ---------------------------------------

@pytest.mark.parametrize("actions,release", [
    (("reject", "accept", "accept"), [False, True, True]),
    (("reject", "accept", "reject"), [False, True, False]),
])
def test_rejecting_the_summary_withholds_it_and_releases_the_approved_documents(gate, fake_ddb, actions, release):
    app, _ = gate()
    v = finalise(app, actions)
    assert v["finalised"] is True
    assert F.gen_row(fake_ddb)["draft"] == {"BOOL": False}
    assert [v["units"][d]["can_release"] for d in RR.DOCS] == release
    assert v["units"]["part_a"]["final_text"] is None


# --- HAZ-02: the fixed resuscitation wording of route.py ------------------------------------------

def _routed(kind: str) -> dict:
    """The REAL route step's output for an invented line: a documented form with no status
    transcribed (FORM_NOT_TRANSCRIBED), or a status whose citation did not verify, which the
    route forces to NOT_CONFIRMED."""
    form = kind == "form_not_transcribed"
    cite = {"lines": ["L009"], "quote": RESUS_LINE, "verified": form}
    facts = {"resus": {"status_documented": "not_documented" if form else "for_resuscitation",
                       "changed": "not_documented", "form_or_discussion_documented": form, "cites": [cite]}}
    evidence = {"resus": [{"line": "L009", "flagged": False, "sources": ["cited"]}]}
    return RT.route_resus({"facts": facts, "evidence": evidence, "lines": {"L009": RESUS_LINE}})


@pytest.mark.parametrize("kind", ["form_not_transcribed", "not_confirmed"])
def test_fixed_resuscitation_wording_is_released_unchanged_and_cannot_be_edited_out(
        gate, fake_ddb, monkeypatch, kind):
    resus = _routed(kind)
    fixed = RT.FORM_NOT_TRANSCRIBED if kind == "form_not_transcribed" else RT.NOT_CONFIRMED
    assert resus["route"] == RT.DOCUMENTED_BUT_ABSENT
    assert all(part in resus["rendered"] for part in fixed.split("{sources}"))
    app = _generation(gate, monkeypatch, resus=resus)
    v = through_steps(app)
    body = resus["rendered"].split("\n", 1)[1]
    for doc in ("part_a", "part_b"):           # documented_but_absent shows the box in the GP letter too
        assert "resuscitation_status" in _names_of(v, doc)
        text = v["units"][doc]["text"]
        assert text.count(resus["rendered"]) == 1
        for edited in (text.replace(body, "Resuscitation: see the notes."),
                       text.replace(body, body.replace("before relying", "if relying"))):
            assert _refused_for(app, v, doc, edited) == ("required_block_missing", "resuscitation_status")
    v = _accept_all(app, v)
    for doc in ("part_a", "part_b"):
        assert v["units"][doc]["can_release"] is True
        assert resus["rendered"] in v["units"][doc]["final_text"]


# --- HAZ-03: the pinned seek-help line, adult and paediatric ---------------------------------------

@pytest.mark.parametrize("paediatric", [False, True])
def test_the_pinned_line_is_released_unchanged_and_a_hand_edit_cannot_remove_it(
        gate, fake_ddb, monkeypatch, paediatric):
    app = _generation(gate, monkeypatch, paediatric=paediatric)
    line, other = (SN.PAEDIATRIC_LINE, SN.ADULT_LINE) if paediatric else (SN.ADULT_LINE, SN.PAEDIATRIC_LINE)
    v = through_steps(app)
    assert "pinned_line" in _names_of(v, "part_c")
    c = v["units"]["part_c"]["text"]
    assert c.count(line) == 1 and other not in c
    for edited in (c.replace(line, "Removed by the editor."), c.replace(line, line + " Unless it can wait.")):
        assert _refused_for(app, v, "part_c", edited) == ("required_block_missing", "pinned_line")
    v = _accept_all(app, v)
    assert v["units"]["part_c"]["can_release"] is True and line in v["units"]["part_c"]["final_text"]
    for doc in ("part_a", "part_b"):           # no documented advice here: the line stands alone in A and B
        assert v["units"][doc]["final_text"].count(line) == 1 and other not in v["units"][doc]["final_text"]
