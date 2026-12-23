"""Stray step-7 tokens and Unicode direction controls. All inputs are invented."""

import copy
import re

import pytest

import review_fixture as F
from test_pipeline_assemble import code_of, make_inp, make_step7, run8b
from test_review import (  # noqa: F401  (gate is a fixture)
    U5A, U5B, _body_of, _clean_entries, _recon, _refused_everywhere, confirm_all, finalise,
    gate, post, snapshot, through_steps, view)

import review_render as RR
from pipeline import render as RN


@pytest.mark.parametrize("token", ["{{MEDICATIONS}}", "{{SAFETY_NET}}"])
@pytest.mark.parametrize("section", [0, 1, 3])
def test_a_box_token_in_prose_never_expands_in_generation_or_review(section, token):
    inputs, patient = make_inp(), make_step7()
    patient["sections"][section]["text"] = "See " + token + " below."
    text = RN.assemble_part_c(patient, inputs["reconciliation"], inputs["safety_net"], [])
    assert text.count(token) == 1 and "See " + token + " below." in text
    assert code_of(run8b, inputs, step7=patient) == "placeholder_unfilled"
    with pytest.raises(RR.ReviewError) as refused:
        RR.render(inputs, patient)
    assert refused.value.code == "placeholder_unfilled"


def test_a_box_value_is_never_itself_a_template():
    inputs = make_inp()
    inputs["reconciliation"]["reconciliation"][0]["dose"] = "{{SAFETY_NET}}"
    text = RN.assemble_part_c(make_step7(), inputs["reconciliation"], inputs["safety_net"], [])
    assert "{{SAFETY_NET}}" in text and text.count(inputs["safety_net"]["pinned_line"]) == 1


@pytest.mark.parametrize("value", ["{{SAFETY_NET}}", "{{MEDICATIONS}} {{MEDICATIONS}}", "See {{MEDICATIONS}}"])
def test_a_box_expands_only_its_own_token_alone(value):
    inputs, patient = make_inp(), make_step7()
    patient["sections"][2]["text"] = value
    text = RN.assemble_part_c(patient, inputs["reconciliation"], inputs["safety_net"], [])
    assert value in text and code_of(run8b, inputs, step7=patient) == "box_structure"


def test_a_previously_expanded_token_closes_even_a_finalised_review(monkeypatch, gate, fake_ddb):
    patient = F.patient_version()
    patient["sections"][3]["text"] = "See {{MEDICATIONS}} below."
    layout = RN.part_c_with_spans

    def old_layout(step7, recon, sn, language):
        # The earlier renderer inserted a second, unprotected list in this prose.
        step7 = copy.deepcopy(step7)
        prose = step7["sections"][3]
        prose["text"] = prose["text"].replace("{{MEDICATIONS}}", RN.medicines_box(recon))
        return layout(step7, recon, sn, language)

    with monkeypatch.context() as old:
        old.setattr(RN, "part_c_with_spans", old_layout)
        app, _ = gate(patient=patient)
        released = finalise(app)["units"]["part_c"]
        assert released["can_release"] and released["final_text"].count("500mg") == 2
    _refused_everywhere(app, fake_ddb, 409, "rerender_mismatch")


# All twelve Bidi_Control characters, including marks, embeddings, overrides and isolates.
CONTROLS = (0x061C, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069)


@pytest.mark.parametrize("point", CONTROLS, ids=hex)
def test_direction_controls_are_never_allowed_in_review_text(point):
    value = "5" + chr(point) + "0mg"
    assert RR.typed_faults(value, max_chars=RR.MAX_FIELD_CHARS, newline=False) == ["other_control"]
    assert RR.advice_faults(value) == ["other_control"]
    rendered = RR.render(make_inp(), make_step7())
    for doc in RR.DOCS:
        sent = value + "\n\n" + RR.generated_body(doc, rendered)
        with pytest.raises(RR.ReviewError) as refused:
            RR.final_document(doc, rendered, sent)
        assert (refused.value.code, refused.value.detail) == ("edit_invalid", {"field": "text"})


def test_generated_medicine_and_advice_require_correction_and_cannot_be_ticked(gate, fake_ddb):
    entries = _clean_entries("amoxicillin")
    entries[0].update(dose="5\u202e01mg", route="by\u200e mouth", previous={"frequency": "\u2066OD"})
    app, _ = gate(recon=_recon("listed", entries), advice="Call if worse\u2069.")
    v = view(app)
    entry = v["units"][U5A]["entries"][0]
    assert entry["marks"] == ["not_typable"]
    assert entry["not_typable_fields"] == ["dose", "route", "previous_frequency"]
    assert v["units"][U5B]["can_confirm"] is False
    before = snapshot(fake_ddb)
    edit = confirm_all(v)
    assert post(app, v, U5A, "accept")[1]["error"] == "marks_unresolved"
    assert post(app, v, U5A, "edit", edit) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"entry": 0, "field": "dose"}})
    assert post(app, v, U5B, "accept") == (409, {"ok": False, "error": "advice_not_typable"})
    assert post(app, v, U5B, "edit", {"advice": "Call\u200f."}) == (
        422, {"ok": False, "error": "edit_invalid", "detail": {"field": "advice"}})
    assert fake_ddb.items == before

    # Ordinary right-to-left text and a joiner are not direction controls.
    edit["entries"][0].update(dose="500mg", route="oral", previous_frequency=None)
    status, v = post(app, v, U5A, "edit", edit)
    assert status == 201 and v["units"][U5A]["unresolved"] == []
    advice = "مرحبا שלום \u200d"
    status, v = post(app, v, U5B, "edit", {"advice": advice})
    assert status == 201 and v["documents_open"]
    for doc in RR.DOCS:
        status, v = post(app, v, doc, "accept")
        assert status == 201 and advice in v["units"][doc]["final_text"]
    assert view(app)["finalised"]


@pytest.mark.parametrize("doc", RR.DOCS)
def test_prose_with_a_direction_control_must_be_corrected_or_rejected(doc, gate, fake_ddb):
    comp, patient = F.composition(), F.patient_version()
    prose = (patient["sections"][3] if doc == "part_c" else
             next(s for s in comp["sections"] if s["part"] == doc and s["heading"] == "follow_up"))
    prose["text"] += " Review in \u202e12 days."
    app, _ = gate(patient=patient, composition_=comp)
    v = through_steps(app)
    body = _body_of(v, doc)
    assert "\u202e" in body
    before = snapshot(fake_ddb)
    refusal = (422, {"ok": False, "error": "edit_invalid", "detail": {"field": "text"}})
    assert post(app, v, doc, "accept") == refusal
    assert post(app, v, doc, "edit", {"text": body.replace("days", "weeks")}) == refusal
    assert fake_ddb.items == before
    corrected = body.replace("\u202e12", "12")
    status, v = post(app, v, doc, "edit", {"text": corrected})
    assert status == 201 and view(app)["units"][doc]["final_text"] == corrected


def test_a_direction_control_in_a_fixed_protected_block_closes_the_review(gate, fake_ddb):
    app, outcome = gate(contradiction=[F._cite("L004", "5\u202e01mg"), F._cite("L005", "2mg")])
    assert "\u202e" in outcome.bundle["part_a"]
    _refused_everywhere(app, fake_ddb, 409, "rerender_mismatch")


@pytest.mark.parametrize("location", ["medicine", "advice", "edited_medicine", "edited_advice",
                                      "accepted_prose", "edited_prose"])
def test_a_previously_released_direction_control_closes_on_load(location, gate, fake_ddb, monkeypatch):
    entries, patient = _clean_entries("amoxicillin"), F.patient_version()
    if location == "medicine":
        entries[0]["dose"] = "5\u202e01mg"
    if location == "accepted_prose":
        patient["sections"][3]["text"] += " Review in \u202e12 days."
    with monkeypatch.context() as old:
        # Persist real decisions and their original hashes under the earlier permissive rule.
        old.setattr(RR, "_BIDI_CONTROL", re.compile(r"(?!)"))
        app, _ = gate(recon=_recon("listed", entries), patient=patient,
                      advice="Call if worse\u202e." if location == "advice" else False)
        v = through_steps(app)
        if location == "edited_medicine":
            edit = confirm_all(v)
            edit["entries"][0]["dose"] = "5\u202e01mg"
            status, v = post(app, v, U5A, "edit", edit)
            assert status == 201
        if location == "edited_advice":
            status, v = post(app, v, U5B, "edit", {"advice": "Call if worse\u202e."})
            assert status == 201
        for doc in RR.DOCS:
            if doc == "part_c" and location == "edited_prose":
                status, v = post(app, v, doc, "edit", {"text": "Review in \u202e12 days.\n\n" + _body_of(v, doc)})
            else:
                status, v = post(app, v, doc, "accept")
            assert status == 201
        assert v["finalised"] and "\u202e" in v["units"]["part_c"]["final_text"]
    _refused_everywhere(app, fake_ddb, 409, "not_reviewable")
