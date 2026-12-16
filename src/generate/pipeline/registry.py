"""Step registry and run_step (ADR-009: "every step is a function with JSON in
and JSON out — run_step(name, input) -> output").

The ADR-009 generation steps and the offline-only checks share run_step and
the trace sequence namespace. The orchestrator defines their execution order.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable

from . import protected
from .assemble import assemble_clinical, assemble_patient
from .context import StepContext
from .compose import compose_clinical
from .compose_patient import compose_patient
from .errors import StepError
from .extract import extract_facts
from .guard import guard_input
from .reconcile import reconcile_medications
from .retrieve import retrieve_evidence
from .route import route_resus
from .safety_net import select_safety_net
from .validate import validate_facts
from .verify_patient import verify_patient

# The line-indexed notes travel under this key in step inputs and outputs. It is
# the one key the trace writer must never persist (ADR-009 (b), [A6]).
NOTES_KEY = "lines"


@dataclass(frozen=True)
class Step:
    name: str
    seq: str    # zero-padded, sorts in step order: "01", "02", "03", "03b", ... (trace SK)
    kind: str   # "code" or "model" (trace attribute)
    fn: Callable[..., dict]   # code: fn(input); model: fn(input, ctx)


# The generation step table (including optional 7v). Trace compatibility
# checks compare this table to the producer of the frozen worked example.
_ALL_STEPS = (
    Step("guard_input", "01", "code", guard_input),
    Step("extract_facts", "02", "model", extract_facts),
    Step("validate_facts", "03", "code", validate_facts),
    Step("retrieve_evidence", "03b", "code", retrieve_evidence),
    Step("route_resus", "04", "code", route_resus),
    Step("reconcile_medications", "05a", "model", reconcile_medications),
    Step("select_safety_net", "05b", "code", select_safety_net),
    Step("compose_clinical", "06", "model", compose_clinical),
    Step("compose_patient", "07", "model", compose_patient),
    Step("verify_patient", "07v", "model", verify_patient),     # ADR-010 (4 Nov 2026)
    Step("assemble_clinical", "08a", "code", assemble_clinical),   # piece 4 (5 Nov 2026)
    Step("assemble_patient", "08b", "code", assemble_patient),     # piece 4: the release check
)

# ADR-014 has its own source_check outcome and never emits a generation.
# Move 03a into the generation table only when that path actually runs it.
_OFFLINE_CHECKS = (Step(protected.STEP, "03a", "code", protected.validate_protected_facts),)

STEPS: dict[str, Step] = {
    s.name: s for s in sorted((*_ALL_STEPS, *_OFFLINE_CHECKS), key=lambda s: s.seq)
}


def _json_round_trip(value, code: str):
    # allow_nan=False: NaN/Infinity are not JSON, and a fixture file could never
    # contain them, so a step must not depend on them either.
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError):
        raise StepError(code) from None


def run_step(name: str, input: dict, *, ctx: StepContext | None = None) -> dict:
    """Run one named step on a JSON-shaped input; return its JSON-shaped output.

    The round trips make "JSON in, JSON out" true rather than aspirational: a
    step sees exactly what it would see if its input came from a fixture file,
    and tuples/sets/datetimes are caught here, not in the W4 harness.

    `ctx` carries what a model step needs besides data (its Bedrock client);
    code steps never receive it, and a model step without it fails closed.
    """
    step = STEPS.get(name)
    if step is None:
        raise StepError("unknown_step")
    payload = _json_round_trip(input, "input_not_json")
    if step.kind == "model":
        if ctx is None:
            raise StepError("no_client")
        output = step.fn(payload, ctx)
    else:
        output = step.fn(payload)
    return _json_round_trip(output, "output_not_json")


def trace_view(output: dict) -> dict:
    """The part of a step output that may be written to a trace: everything but the notes."""
    if {"plan_sha256", "slots", "confirmations"} & output.keys():
        return protected.summary(output)
    return {k: v for k, v in output.items() if k != NOTES_KEY}
