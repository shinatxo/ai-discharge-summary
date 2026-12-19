"""Executable design examples. No imports from the agentic pipeline or model clients."""
from concurrent.futures import Future
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock

import pytest

from evals import adr009_preflight as gate
from evals import haz06_staged as staged

PAIR = ("reconcile_medications", "compose_clinical")
PATIENT = "compose_patient"


def fixture(case):
    """Simulated guard_input and validate_facts outputs at c042fc9.

    Build the extraction independently of the gate's section/role lookup.
    The invented controls each occupy a single physical line.
    """
    digest, facts = staged.source(case)
    profile = staged._read(staged.PROFILES)[case]
    line = profile.get("synthetic_input") or staged._read(
        staged.SCENARIOS / "haz06-contrasts.json")[case]["notes"]
    guard = {"notes_sha256": digest, "lines": {"L001": line}, "line_count": 1, "flags": []}
    fields = {name: {"items": [], "status": "not_documented", "field_check": "ok"}
              for name in gate.FIELDS}
    meds = {"pre_admission": [], "discharge": [], "medications_check": "ok",
            "discharge_status": "not_documented"}
    sections = {"H": ["presenting_complaint", "diagnosis_background", "gp_actions"],
                "M": ["pre_admission", "discharge", "discharge", "discharge"],
                "F": ["follow_up"] * 3}
    for section, fact in zip(sections[case[0]], facts, strict=True):
        if section in fields:
            rows = fields[section]["items"]
            fields[section]["status"] = "documented"
            path = section
        else:
            rows = meds[section]
            meds["discharge_status"] = "listed"
            path = "medications." + section
        rows.append({"value": fact.value, "fact_id": f"{path}.{len(rows)}",
                     "cites": [{"lines": [fact.line], "quote": fact.quote,
                                "verified": True, "reason": None}],
                     "citation_status": "verified", "reason": None})
    resus = {"form_or_discussion_documented": False, "status_documented": "not_documented",
             "changed": "not_documented", "cites": [], "fact_id": "resus",
             "citation_status": "verified", "reason": None}
    grouped = {"fields": fields, "medications": meds, "resus": resus, "suspicious_text": [],
               "age_group": "not_documented", "documented_advice": [], "contradictions": []}
    counts = {"cites_total": len(facts), "cites_verified": len(facts), "items_unverified": 0,
              "fields_inconsistent": 0, "medications_inconsistent": 0}
    return guard, {"facts": grouped, "counts": counts, "uncited_lines": []}


class Pool:
    """Record submissions and complete the pair in either order, without sleeps."""
    def __init__(self, order=PAIR):
        self.pending = [*order, PATIENT]
        self.sent = {}
        self.futures = {}
        self.events = []

    def submit(self, worker, name, request):
        self.events.append(("submit", name))
        self.sent[name] = request
        future = self.futures[name] = Future()

        def wait():
            assert all(step in self.sent for step in PAIR)
            while not future.done():
                step = self.pending.pop(0)
                try:
                    self.futures[step].set_result(worker(step, self.sent[step]))
                except Exception as exc:
                    self.futures[step].set_exception(exc)
                self.events.append(("finish", step))
            return future.result(timeout=0)

        return Mock(result=wait)


def echo(name, request):
    return request


@pytest.mark.parametrize("case", gate.CASES)
@pytest.mark.parametrize("order", [PAIR, PAIR[::-1]])
def test_only_verified_projections_cross_the_barriers(case, order):
    pool = Pool(order)
    inputs = fixture(case)
    snapshot = deepcopy(inputs)
    assert gate.simulate(case, *inputs, executor=pool, worker=echo) == "review_required"
    assert inputs == snapshot
    assert pool.events == ([("submit", n) for n in PAIR] + [("finish", n) for n in order]
                           + [("submit", PATIENT), ("finish", PATIENT)])
    meds, refs, patient = pool.sent.values()
    assert meds.source_sha256 == refs.source_sha256 == patient.source_sha256 == inputs[0]["notes_sha256"]
    assert bool(meds.blocks) == case.startswith("M")
    assert all(b.mode in {"ref", "confirm"} and b.value is None for b in refs.blocks)
    assert all(not b.slot.startswith("item.") for b in refs.blocks)
    assert patient.blocks == ()
    blocks = meds.blocks + refs.blocks
    assert all(b.value is None for b in blocks if b.mode == "confirm")
    if case.startswith("H"):
        role = {"H1": "history", "H2": "undocumented", "H3": "uncertain", "H4": "excluded"}[case]
        assert {b.slot for b in refs.blocks} == {"event.admission", "background." + role,
                                                "task.gp_action"}
    if case in ("M1", "F2"):
        gaps = {"M1": {"item.dose", "item.frequency", "item.prescriber"},
                "F2": {"task.arrange", "task.review"}}
        assert {b.slot for b in blocks if b.mode == "confirm"} == gaps[case]


def blocked(case, inputs, code):
    pool, worker = Pool(), Mock()
    assert gate.simulate(case, *inputs, executor=pool, worker=worker) == code
    assert pool.events == []
    worker.assert_not_called()


def test_verified_quote_with_wrong_polarity_and_perfect_counts_is_blocked():
    inputs = fixture("H4")
    item = inputs[1]["facts"]["fields"]["diagnosis_background"]["items"][0]
    item["value"] = fixture("H1")[1]["facts"]["fields"]["diagnosis_background"]["items"][0]["value"]
    blocked("H4", inputs, "unsupported_value")


@pytest.mark.parametrize("change,code", [
    (lambda g, v, r: g.update(notes_sha256="0" * 64), "source_mismatch"),
    (lambda g, v, r: g["lines"].update(L001="changed"), "source_mismatch"),
    (lambda g, v, r: g.update(line_count=True), "source_mismatch"),
    (lambda g, v, r: g.update(flags=[{}]), "source_mismatch"),
    (lambda g, v, r: v["facts"]["fields"].pop("treatment"), "invalid_shape"),
    (lambda g, v, r: v["facts"]["fields"]["follow_up"].update(status="not_documented"), "field_status"),
    (lambda g, v, r: v["facts"]["fields"]["follow_up"].update(field_check="bad"), "field_status"),
    (lambda g, v, r: v["facts"]["medications"].update(discharge_status="listed"), "medication_status"),
    (lambda g, v, r: v["facts"]["contradictions"].append(r[0]), "unmapped"),
    (lambda g, v, r: v["facts"]["resus"].update(changed="yes"), "unmapped"),
    (lambda g, v, r: v["facts"].update(bypass=r), "invalid_shape"),
    (lambda g, v, r: v["counts"].update(cites_verified=0), "coverage"),
    (lambda g, v, r: v.update(uncited_lines=["L001"]), "coverage"),
    (lambda g, v, r: r.pop(), "missing_role"),
    (lambda g, v, r: r.append(dict(r[0], fact_id="follow_up.3")), "unmapped"),
    (lambda g, v, r: r[1].update(value=r[2]["value"]), "unsupported_value"),
    (lambda g, v, r: r[1].update(slot="task.review"), "invalid_shape"),
    (lambda g, v, r: r[1].update(fact_id=r[0]["fact_id"]), "bad_id"),
    (lambda g, v, r: r[1].update(citation_status="citation_unverified"), "unverified"),
    (lambda g, v, r: r[1]["cites"].append({"verified": False}), "citation"),
    (lambda g, v, r: r[1]["cites"][0].update(verified=1), "citation"),
    (lambda g, v, r: r[1]["cites"][0].update(reason="bad"), "citation"),
    (lambda g, v, r: r[1]["cites"][0].update(lines=["L001", "L002"]), "citation"),
    (lambda g, v, r: r[1]["cites"][0].update(quote=r[2]["cites"][0]["quote"]), "unsupported_value"),
    (lambda g, v, r: r[1]["cites"][0].update(lines=["L002"]), "unmapped"),
])
def test_reject_before_either_submission(change, code):
    guard, validation = fixture("F1")
    change(guard, validation, validation["facts"]["fields"]["follow_up"]["items"])
    blocked("F1", (guard, validation), code)


def test_role_uses_section_and_anchor_instead_of_position():
    guard, validation = fixture("M3")
    meds = validation["facts"]["medications"]
    meds["discharge"].reverse()
    for i, row in enumerate(meds["discharge"]):
        row["fact_id"] = f"medications.discharge.{i}"
    assert gate.simulate("M3", guard, validation, executor=Pool(), worker=echo) == "review_required"
    first, second = meds["pre_admission"][0], meds["discharge"][0]
    meds["pre_admission"][0] = dict(second, fact_id=first["fact_id"])
    meds["discharge"][0] = dict(first, fact_id=second["fact_id"])
    blocked("M3", (guard, validation), "unmapped")


def test_unregistered_source_and_internal_error_are_terminal(monkeypatch):
    inputs = fixture("M1")
    blocked("unknown", inputs, "unregistered")
    blocked("M2", inputs, "source_mismatch")
    monkeypatch.setattr(staged, "_plan", Mock(side_effect=ValueError("private detail")))
    blocked("M1", inputs, "validation_error")


@pytest.mark.parametrize("bad_step", [*PAIR, PATIENT])
@pytest.mark.parametrize("fault", ["exception", "changed", "stale"])
def test_failed_join_cannot_schedule_patient_and_failed_patient_cannot_finish(bad_step, fault):
    inputs = fixture("M1")
    pool = Pool(PAIR[::-1])

    def worker(name, request):
        if name == bad_step:
            if fault == "exception":
                raise ValueError("private detail")
            if fault == "changed":
                return replace(request, source_sha256="stale")
            inputs[0]["lines"]["L001"] = "changed"
        return request

    expected = {"exception": "stage_error", "stale": "stale_plan",
                "changed": "patient_mismatch" if bad_step == PATIENT else "join_mismatch"}
    assert gate.simulate("M1", *inputs, executor=pool, worker=worker) == expected[fault]
    assert tuple(pool.sent) == ((*PAIR, PATIENT) if bad_step == PATIENT else PAIR)


@pytest.mark.parametrize("bad_step,case", [(PAIR[0], "M1"), (PAIR[1], "F2"), (PATIENT, "H1")])
def test_unchanged_digests_do_not_authorise_content_changes(bad_step, case):
    pool = Pool()

    def worker(name, request):
        if name != bad_step:
            return request
        if name == PAIR[0]:
            return replace(request, blocks=request.blocks[:-1])
        extra = staged.Block("task.arrange", "source", (), "invented")
        return replace(request, blocks=(*request.blocks, extra))

    expected = "patient_mismatch" if bad_step == PATIENT else "join_mismatch"
    assert gate.simulate(case, *fixture(case), executor=pool, worker=worker) == expected
    assert (PATIENT in pool.sent) == (bad_step == PATIENT)
