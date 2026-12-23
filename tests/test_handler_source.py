"""Rules the three HTTP handlers keep, read from their source (W10 follow-ups, PR A, 11 Dec 2026;
ADR-013 "The review follow-ups, PR A"). Each is a CLASS that a behaviour test can only sample:

  1. No log call takes an AWS error or an AWS reply. A handler names an error by its code
     (`_aws_code(exc)`) or its type; never the exception, its `response` or a cancellation reason,
     whose `Message` is free text (Codex re-check 1 on PR #21).
  2. Every regular-expression check of a caller-supplied value is a `fullmatch`. `match` with a
     `$` lets a final newline through. `search` is used only by the two "must not contain" rules.
  3. API Gateway's request id is logged only if it has the one shape, the same in each handler.

The handlers are three separate Lambda packages, so the rule is one pattern written three times;
this file is what holds the copies together.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HANDLERS = {
    "status": ROOT / "src" / "status" / "app.py",
    "dispatcher": ROOT / "src" / "dispatcher" / "app.py",
    "review": ROOT / "src" / "generate" / "review_app.py",
}
REVIEW_MODULES = {
    "review_render": ROOT / "src" / "generate" / "review_render.py",
    "review_record": ROOT / "src" / "generate" / "review_record.py",
}
# The only ways a log call may speak of an error it caught: an AWS error by its code or its type,
# a refusal of our own by its fixed code.
ALLOWED_ERROR_FORMS = ("_aws_code(exc)", "type(exc).__name__", "failed.aws_code", "r.code")
# "Must not contain" rules: a search is the right method for these, and only for these.
SEARCH_ALLOWED = {"_FORBIDDEN", "_PLACEHOLDER", "_BIDI_CONTROL"}


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _log_calls(tree):
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "logger"):
            yield node


def _caught_names(tree) -> set[str]:
    return {h.name for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler) and h.name}


def offending_log_calls(source: str) -> list[str]:
    tree = ast.parse(source)
    caught = _caught_names(tree) | {"exc"}
    bad = []
    for call in _log_calls(tree):
        text = ast.unparse(call)
        rest = text
        for form in ALLOWED_ERROR_FORMS:
            rest = rest.replace(form, "None")
        names = {n.id for n in ast.walk(ast.parse(rest)) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(ast.parse(rest)) if isinstance(n, ast.Attribute)}
        if names & caught or "response" in attrs or "CancellationReasons" in rest or "Message" in rest:
            bad.append(text)
    return bad


@pytest.mark.parametrize("name", sorted(HANDLERS))
def test_no_log_call_in_a_handler_takes_an_aws_error_or_reply(name):
    source = HANDLERS[name].read_text(encoding="utf-8")
    assert len(list(_log_calls(ast.parse(source)))) >= 3          # the file's log calls were read
    assert offending_log_calls(source) == []


def test_the_log_check_can_fire_positive_control():
    faulty = '''
def f():
    try:
        g()
    except ClientError as exc:
        logger.error("x: %s", exc.response.get("Error", {}))
        logger.error("y: %s reasons=%s", code, exc.response.get("CancellationReasons"))
        logger.error(json.dumps({"event": "z", "error": str(exc)}))
        logger.error(json.dumps({"event": "ok", "aws_code": _aws_code(exc)}))
    except BotoCoreError as err:
        logger.exception(err)
'''
    assert len(offending_log_calls(faulty)) == 4


def _regex_methods(tree):
    """(method, the object it is called on) for every pattern-method call."""
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("match", "search", "fullmatch")):
            yield node.func.attr, ast.unparse(node.func.value)


@pytest.mark.parametrize("name", sorted(HANDLERS | REVIEW_MODULES))
def test_every_regex_check_of_a_caller_value_is_a_fullmatch(name):
    calls = list(_regex_methods(_tree({**HANDLERS, **REVIEW_MODULES}[name])))
    assert calls, name
    for method, target in calls:
        assert method != "match" and target != "re", (name, method, target)
        if method != "fullmatch":
            assert method == "search" and target in SEARCH_ALLOWED, (name, method, target)


def test_no_pattern_in_a_handler_relies_on_a_dollar_alone():
    """The patterns keep their text (the SPA pins the job id's); what makes them safe is the method."""
    for name, path in HANDLERS.items():
        for node in ast.walk(_tree(path)):
            if (isinstance(node, ast.Call) and ast.unparse(node.func) == "re.compile"
                    and isinstance(node.args[0], ast.Constant) and node.args[0].value.endswith("$")):
                # A `$` pattern is safe only under fullmatch, which the test above requires.
                assert re.fullmatch(node.args[0].value, "x\n") is None


def _request_id_pattern(tree) -> str:
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_REQUEST_ID" for t in node.targets)):
            return node.value.args[0].value
    raise AssertionError("_REQUEST_ID not found")


def test_the_request_id_shape_is_one_pattern_in_the_three_handlers():
    patterns = {name: _request_id_pattern(_tree(path)) for name, path in HANDLERS.items()}
    assert set(patterns.values()) == {r"[A-Za-z0-9_=-]{1,64}"}, patterns
    for name, path in HANDLERS.items():
        assert "_REQUEST_ID.fullmatch(" in path.read_text(encoding="utf-8"), name
