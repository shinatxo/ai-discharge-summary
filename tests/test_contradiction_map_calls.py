"""Codex re-check 1 on PR #34, re-check 3; ruling R-A of decision 48 (19 Dec 2026).

A contradiction's kind is decided ONCE, in the orchestrator, on step 2's output as it wrote it. 8a takes
that decision as the optional input key `contradiction_kinds`; without it, 8a classifies the facts it was
given, which is what the eval replay tools rely on (their records hold only step 3's output). So the rule
that keeps every release path on the one decision is: every call under src/ to code that classifies or
takes the decided map passes the map.

These tests find those calls by READING THE SOURCE, not from a list of known callers:
  A. every function defined under src/ with a parameter named `kinds` takes the map; every call to it under
     src/ passes `kinds` (by keyword or by place), and never the constant None;
  B. every call under src/ that runs 8a or 8b by name ("assemble_clinical", "assemble_patient") gives it an
     input that carries the `contradiction_kinds` key;
  C. outside the module that defines it, the classifier `contradiction_kinds` is called in exactly one place,
     the orchestrator: the one decision.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
KEY = "contradiction_kinds"
STEPS_TAKING_THE_MAP = {"assemble_clinical", "assemble_patient"}
CLASSIFIER = "contradiction_kinds"


def _modules() -> dict[Path, ast.Module]:
    return {p: ast.parse(p.read_text(encoding="utf-8"), filename=str(p)) for p in sorted(SRC.rglob("*.py"))}


def _module_name(path: Path) -> str:
    return path.stem


def _aliases(tree: ast.Module) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """In one module: alias -> module name (last component), and imported function name -> (module, name)."""
    modules: dict[str, str] = {}
    names: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                modules[a.asname or a.name] = a.name.split(".")[-1]
        elif isinstance(node, ast.ImportFrom):
            source = (node.module or "").split(".")[-1]
            for a in node.names:
                if node.module is None or source in ("pipeline", "generate", ""):
                    modules[a.asname or a.name] = a.name          # "from . import assemble as AS"
                else:
                    names[a.asname or a.name] = (source, a.name)  # "from .assemble import contradictions"
                    modules.setdefault(a.asname or a.name, a.name)
    return modules, names


def _takes_the_map(trees) -> dict[tuple[str, str], int | None]:
    """(module, function) -> the place of its `kinds` parameter, or None where it is keyword-only."""
    out = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                positional = [a.arg for a in node.args.posonlyargs + node.args.args]
                if "kinds" in positional:
                    out[(_module_name(path), node.name)] = positional.index("kinds")
                elif "kinds" in [a.arg for a in node.args.kwonlyargs]:
                    out[(_module_name(path), node.name)] = None
    return out


def _callee(call: ast.Call, here: str, modules, names) -> tuple[str, str] | None:
    f = call.func
    if isinstance(f, ast.Name):
        return names.get(f.id, (here, f.id))
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in modules:
        return (modules[f.value.id], f.attr)
    return None


def _calls(trees):
    for path, tree in trees.items():
        modules, names = _aliases(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                yield path, node, _callee(node, _module_name(path), modules, names)


def _is_none(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def test_the_search_finds_the_code_that_takes_the_map():
    found = _takes_the_map(_modules())
    # Not the list the rule uses: a check that the search reads what it should. Each of these must be found.
    for expected in [("assemble", "contradictions"), ("assemble", "_build"), ("assemble", "build_clinical"),
                     ("assemble", "clinical_with_spans"), ("review_render", "render"), ("review_render", "_laid_out")]:
        assert expected in found, expected


def _missing_map_args(trees, takes=None) -> tuple[list[str], int]:
    """Rule A over `trees`: each call to a function that takes `kinds` and does not pass it."""
    takes = _takes_the_map(_modules()) if takes is None else takes
    missing, checked = [], 0
    for path, call, callee in _calls(trees):
        if callee not in takes:
            continue
        checked += 1
        place = takes[callee]
        by_keyword = [k.value for k in call.keywords if k.arg == "kinds"]
        star = any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords)
        by_place = [call.args[place]] if place is not None and len(call.args) > place and not star else []
        given = by_keyword + by_place
        if not given or any(_is_none(g) for g in given):
            missing.append(f"{path.relative_to(SRC)}:{call.lineno} {callee[1]}")
    return missing, checked


def test_every_call_to_code_that_takes_the_map_passes_it():
    trees = _modules()
    missing, checked = _missing_map_args(trees, _takes_the_map(trees))
    assert checked >= 8, checked          # the calls the search reaches: a guard against a search that finds none
    assert not missing, missing


RUNNERS = {"step", "run_step"}         # the step runner: `run_step` (registry) and `_Run.step` (orchestrator)


def _name_of(node: ast.AST) -> str | None:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def _constants(trees) -> dict[str, str]:
    """Every module-level `NAME = "text"` under src/, by name: a dict key written as a named constant
    (`KINDS_KEY: kinds`) is read as its text. A name given two texts is left out, so it cannot be read."""
    seen: dict[str, set[str]] = {}
    for tree in trees.values():
        for node in tree.body:
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        seen.setdefault(target.id, set()).add(node.value.value)
    return {name: next(iter(texts)) for name, texts in seen.items() if len(texts) == 1}


CONSTANTS = _constants(_modules())


def _key(k: ast.AST | None) -> str | None:
    if isinstance(k, ast.Constant) and isinstance(k.value, str):
        return k.value
    name = _name_of(k) if k is not None else None
    return CONSTANTS.get(name) if name else None


def _dict_keys(node: ast.AST, fn: ast.AST | None) -> set[str] | None:
    """The constant keys of the dict `node` builds, following a name to its assignment in the same function
    and through `a | b`. None if it cannot be read."""
    if isinstance(node, ast.Dict):
        return {key for key in map(_key, node.keys) if key is not None}
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _dict_keys(node.left, fn), _dict_keys(node.right, fn)
        return None if left is None and right is None else (left or set()) | (right or set())
    if isinstance(node, ast.Name) and fn is not None:
        values = [a.value for a in ast.walk(fn) if isinstance(a, ast.Assign) and not _is_none(a.value)  # a sentinel
                  and any(isinstance(t, ast.Name) and t.id == node.id for t in a.targets)]
        keys = [_dict_keys(v, None) for v in values]
        if keys and all(k is not None for k in keys):
            return set.intersection(*keys)
    return None


def _runs_a_step(call: ast.Call) -> bool:
    """A call of the step runner, or one that hands it on (`pool.submit(r.step, name, input)`)."""
    return _name_of(call.func) in RUNNERS or any(_name_of(a) in RUNNERS for a in call.args)


def _missing_step_inputs(trees) -> tuple[list[str], int]:
    """Rule B over `trees`: each call that runs 8a or 8b by name and does not give it the map."""
    missing, checked = [], 0
    for path, tree in trees.items():
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for call in ast.walk(fn):
                if not isinstance(call, ast.Call) or not _runs_a_step(call):
                    continue
                for i, a in enumerate(call.args):
                    if isinstance(a, ast.Constant) and a.value in STEPS_TAKING_THE_MAP:
                        checked += 1
                        given = call.args[i + 1] if len(call.args) > i + 1 else None
                        keys = _dict_keys(given, fn) if given is not None else None
                        if keys is None or KEY not in keys:
                            missing.append(f"{path.relative_to(SRC)}:{call.lineno} {a.value}")
    return missing, checked


def test_every_call_that_runs_8a_or_8b_by_name_gives_it_the_map():
    missing, checked = _missing_step_inputs(_modules())
    assert checked >= 2, checked
    assert not missing, missing


def test_the_classifier_is_called_once_outside_its_module_in_the_orchestrator():
    trees = _modules()
    outside = [(path.relative_to(SRC), call.lineno) for path, call, callee in _calls(trees)
               if callee == ("assemble", CLASSIFIER) and _module_name(path) != "assemble"]
    assert [str(p) for p, _ in outside] == ["generate/pipeline/orchestrate.py"], outside


# --- Codex re-check 2 on PR #34, finding 5 (decision 52; the plan approved in decision 58) ---------------------------
# CLASS: a path to 8a or 8b, or a value of the map, that the pin test does not read, so that its omission passes it.
# Each escape Codex found, and the rest of the class, planted in an invented module: the rules must report each one.

def findings(trees) -> list[str]:
    """Everything the rules report over `trees`."""
    return _missing_map_args(trees)[0] + _missing_step_inputs(trees)[0]


def _planted(source: str) -> dict:
    return {SRC / "generate" / "pipeline" / "planted_case.py": ast.parse(source)}


ESCAPES = {
    "a direct call through the module": "from . import assemble as AS\n\ndef f(inputs):\n    return AS.assemble_clinical(inputs)\n",
    "a direct call through an alias": "from .assemble import assemble_patient as ap\n\ndef f(inputs):\n    return ap(inputs)\n",
    "keyword dispatch": "from .registry import run_step\n\ndef f(inputs):\n    return run_step(name='assemble_clinical', input=inputs)\n",
    "the key with None": ("from .assemble import KINDS_KEY\nfrom .registry import run_step\n\ndef f(inputs):\n"
                          "    return run_step('assemble_clinical', inputs | {KINDS_KEY: None})\n"),
    "the key with a value that is not a map": ("from .registry import run_step\n\ndef f(x):\n"
                                               "    return run_step('assemble_patient', {'contradiction_kinds': [], 'facts': x})\n"),
    "keyword dispatch with None": ("def f(r, x):\n"
                                   "    return r.step(name='assemble_patient', input={'contradiction_kinds': None, 'facts': x})\n"),
    "the step function passed on as a value": "from . import assemble as AS\n\nSTEP = AS.assemble_clinical\n",
    "a registry lookup": "from .registry import STEPS\n\ndef f(x):\n    return STEPS['assemble_clinical'].fn(x)\n",
    "getattr": "from . import assemble as AS\n\ndef f(x):\n    return getattr(AS, 'assemble_clinical')(x)\n",
    "a function that takes kinds, given a list": "from .assemble import build_clinical\n\ndef f(x):\n    return build_clinical(x, [])\n",
}


@pytest.mark.parametrize("name", sorted(ESCAPES))
def test_each_escape_is_reported(name):
    assert findings(_planted(ESCAPES[name])), name


def test_partner_the_map_passed_is_not_reported():
    source = ("from .assemble import KINDS_KEY\nfrom .registry import run_step\n\ndef f(x, kinds):\n"
              "    inp = {'facts': x, KINDS_KEY: kinds}\n    return run_step('assemble_clinical', inp)\n")
    assert findings(_planted(source)) == []
