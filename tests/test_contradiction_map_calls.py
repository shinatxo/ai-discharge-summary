"""Codex re-check 1 on PR #34, re-check 3; ruling R-A of decision 48 (19 Dec 2026).

A contradiction's kind is decided ONCE, in the orchestrator, on step 2's output as it wrote it. 8a takes
that decision as the optional input key `contradiction_kinds`; without it, 8a classifies the facts it was
given, which is what the eval replay tools rely on (their records hold only step 3's output). So the rule
that keeps every release path on the one decision is: every call under src/ to code that classifies or
takes the decided map passes the map.

These tests find those calls by READING THE SOURCE, not from a list of known callers:
  A. every function defined under src/ with a parameter named `kinds` takes the map; every call to it under
     src/ passes `kinds` (by keyword or by place), and never a literal (None, or anything else that is not a map);
  B. every call under src/ that runs 8a or 8b gives it an input that carries the `contradiction_kinds` key with a
     value that is not a literal: a direct call of `assemble_clinical` or `assemble_patient` (by name, by an alias
     or through the module), and every call of the step runner that names one of them, by place or by keyword
     (`name=`, `input=`), or hands the runner on (`pool.submit(r.step, ...)`);
  C. outside the module that defines it, the classifier `contradiction_kinds` is called in exactly one place,
     the orchestrator: the one decision;
  D. nothing else refers to the two steps where it could run them unread: neither function as a value (the
     registry's own entry excepted), nor a registry lookup or a getattr by either name.
A step named by a value computed at run time is not read (the runner's own body is one); 8a's input check is what
fails closed there: a key that is there and is not a map is bad_input (Codex re-check 2 on PR #34, finding 5).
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


_LITERALS = (ast.Constant, ast.List, ast.Tuple, ast.Set, ast.JoinedStr, ast.ListComp, ast.SetComp, ast.GeneratorExp)


def _not_a_map(node: ast.AST) -> bool:
    """A literal that cannot be the decided map: None, a string, a number, a list... (re-check 2, finding 5)."""
    return isinstance(node, _LITERALS)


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
        if not given or any(_not_a_map(g) for g in given):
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


def _kinds_value(node: ast.AST, fn: ast.AST | None) -> str | None:
    """What the input `node` builds gives `contradiction_kinds`: "map" (a value that is not a literal), "literal",
    "missing", or None if it cannot be read. Follows a name to its assignments in the same function (all of them
    must give a map), `a | b` (the right side first, as Python merges) and `{**a, ...}`."""
    if isinstance(node, ast.Dict):
        spread = []
        for k, v in zip(node.keys, node.values):
            if k is None:
                spread.append(v)
            elif _key(k) == KEY:
                return "literal" if _not_a_map(v) else "map"
        found = [_kinds_value(v, fn) for v in spread]
        return next((f for f in found if f in ("map", "literal")), None if None in found else "missing")
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        right = _kinds_value(node.right, fn)
        if right in ("map", "literal"):
            return right
        left = _kinds_value(node.left, fn)
        return left if left in ("map", "literal") or right is not None else None
    if isinstance(node, ast.Name) and fn is not None:
        values = [a.value for a in ast.walk(fn) if isinstance(a, ast.Assign) and not _is_none(a.value)  # a sentinel
                  and any(isinstance(t, ast.Name) and t.id == node.id for t in a.targets)]
        found = [_kinds_value(v, None) for v in values]
        if found and None not in found:
            return "literal" if "literal" in found else "missing" if "missing" in found else "map"
    return None


def _runs_a_step(call: ast.Call) -> bool:
    """A call of the step runner, or one that hands it on (`pool.submit(r.step, name, input)`)."""
    return _name_of(call.func) in RUNNERS or any(_name_of(a) in RUNNERS for a in call.args)


def _scoped_calls(trees):
    """Every call under `trees`, with its module's aliases and the innermost function around it (None at module
    level): each call once."""
    for path, tree in trees.items():
        modules, names = _aliases(tree)
        scope: dict[int, ast.AST | None] = {}

        def visit(node, fn):
            for child in ast.iter_child_nodes(node):
                inner = child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else fn
                if isinstance(child, ast.Call):
                    scope[id(child)] = fn
                visit(child, inner)
        visit(tree, None)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                yield path, node, scope.get(id(node)), modules, names


def _step_input(call: ast.Call) -> tuple[str | None, ast.AST | None]:
    """For a step-runner call: the step's name, if it is one of the two by place or by `name=`, and its input."""
    for i, a in enumerate(call.args):
        if isinstance(a, ast.Constant) and a.value in STEPS_TAKING_THE_MAP:
            after = call.args[i + 1] if len(call.args) > i + 1 else None
            return a.value, after if after is not None else next((k.value for k in call.keywords if k.arg == "input"), None)
    named = next((k.value for k in call.keywords if k.arg == "name"), None)
    if isinstance(named, ast.Constant) and named.value in STEPS_TAKING_THE_MAP:
        return named.value, next((k.value for k in call.keywords if k.arg == "input"), None)
    return None, None


def _missing_step_inputs(trees) -> tuple[list[str], int]:
    """Rule B over `trees`: each call that runs 8a or 8b without giving it the map."""
    missing, checked = [], 0
    for path, call, fn, modules, names in _scoped_calls(trees):
        callee = _callee(call, _module_name(path), modules, names)
        if callee in {("assemble", step) for step in STEPS_TAKING_THE_MAP}:
            step = callee[1]
            given = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "inp"), None)
        elif _runs_a_step(call):
            step, given = _step_input(call)
            if step is None:
                continue
        else:
            continue
        checked += 1
        if given is None or _kinds_value(given, fn) != "map":
            missing.append(f"{path.relative_to(SRC)}:{call.lineno} {step}")
    return missing, checked


def _unread_references(trees) -> list[str]:
    """Rule D over `trees`: a reference to 8a or 8b that rule B cannot read. Either function as a value (outside a
    direct call, which B reads, and the registry's own entry); a registry lookup or a getattr by either name."""
    out = []
    for path, tree in trees.items():
        modules, names = _aliases(tree)
        here = _module_name(path)
        allowed: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                allowed.add(id(node.func))                                   # a direct call: rule B reads it
                if here == "registry" and _name_of(node.func) == "Step":    # the registry's own entry
                    allowed.update(id(a) for a in node.args)

        def is_step(node) -> bool:
            if isinstance(node, ast.Name):
                return names.get(node.id, (here, node.id)) in {("assemble", s) for s in STEPS_TAKING_THE_MAP}
            return (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and modules.get(node.value.id) == "assemble" and node.attr in STEPS_TAKING_THE_MAP)

        for node in ast.walk(tree):
            if is_step(node) and id(node) not in allowed and here != "assemble":
                out.append(f"{path.relative_to(SRC)}:{node.lineno} the step as a value")
            if (isinstance(node, ast.Subscript) and _name_of(node.value) == "STEPS"
                    and isinstance(node.slice, ast.Constant) and node.slice.value in STEPS_TAKING_THE_MAP):
                out.append(f"{path.relative_to(SRC)}:{node.lineno} a registry lookup")
            if (isinstance(node, ast.Call) and _name_of(node.func) == "getattr"
                    and any(isinstance(a, ast.Constant) and a.value in STEPS_TAKING_THE_MAP for a in node.args)):
                out.append(f"{path.relative_to(SRC)}:{node.lineno} getattr")
    return out


def test_every_call_that_runs_8a_or_8b_by_name_gives_it_the_map():
    missing, checked = _missing_step_inputs(_modules())
    assert checked >= 2, checked
    assert not missing, missing


def test_nothing_else_refers_to_8a_or_8b_where_it_could_run_them_unread():
    assert _unread_references(_modules()) == []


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
    return _missing_map_args(trees)[0] + _missing_step_inputs(trees)[0] + _unread_references(trees)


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


# --- Codex re-check 3 on PR #34, finding 4 (decision 60; the plan approved in decision 61) ---------------------------
# CLASS: a step's name, a reference to 8a or 8b or to code that takes the map, or a value of the map, that the rules
# neither read nor report. The rules of re-check 2 listed the shapes they knew, so any other shape passed.

RUN = "from .registry import run_step\n\ndef f(x, kinds):\n"
CALL = "    return run_step('assemble_clinical', inp)\n"
ESCAPES_3 = {
    # Codex's four named cases
    "the runner imported under another name": "from .registry import run_step as go\n\ndef f(x):\n    return go('assemble_clinical', x)\n",
    "STEPS.get": "from .registry import STEPS\n\ndef f(x):\n    return STEPS.get('assemble_clinical').fn(x)\n",
    "a fully qualified call": "import generate.pipeline.assemble\n\ndef f(x):\n    return generate.pipeline.assemble.assemble_clinical(x)\n",
    "a later spread gives None": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds, **{'contradiction_kinds': None}})\n",
    # a step, its name or the runner, reached another way
    "the registry under another name": "from .registry import STEPS as S\n\ndef f(x):\n    return S['assemble_patient'].fn(x)\n",
    "a search of the registry's tuple": ("from .registry import _ALL_STEPS\n\ndef f(x):\n"
                                         "    return next(s for s in _ALL_STEPS if s.name == 'assemble_clinical').fn(x)\n"),
    "the runner in a variable": "from .registry import run_step\n\ndef f(x):\n    go = run_step\n    return go('assemble_clinical', x)\n",
    "the name in a variable": "from .registry import run_step\n\ndef f(x):\n    name = 'assemble_clinical'\n    return run_step(name, x)\n",
    "the name in a constant": "from .registry import run_step\n\nNAME = 'assemble_patient'\n\ndef f(x):\n    return run_step(NAME, x)\n",
    "a star import": "from .assemble import *\n\ndef f(x):\n    return assemble_clinical(x)\n",
    "the module's own dictionary": "from . import assemble as AS\n\ndef f(x):\n    return vars(AS)['assemble_clinical'](x)\n",
    "a name after a starred argument": "from .registry import run_step\n\ndef f(a, x):\n    return run_step(*a, 'assemble_clinical', x)\n",
    "a label of the orchestrator's, in another module": "def f(outs):\n    return outs['assemble_clinical']\n",
    # the map, taken away or replaced after it was given
    "a later key gives None": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds, 'contradiction_kinds': None})\n",
    "a later spread nobody can read": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds, **x})\n",
    "a later key nobody can read": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds, x: None})\n",
    "a merge nobody can read": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds} | x)\n",
    "None on one side of a condition": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds if x else None})\n",
    "an empty map written out": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': {}, 'facts': x})\n",
    "the map or an empty one": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds or {}})\n",
    "a variable that may be None": RUN + "    m = None\n    if x:\n        m = kinds\n    return run_step('assemble_clinical', {'contradiction_kinds': m})\n",
    "an item set to None": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp['contradiction_kinds'] = None\n" + CALL,
    "an item set by a key nobody can read": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp[x] = None\n" + CALL,
    "pop": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp.pop('contradiction_kinds')\n" + CALL,
    "del": RUN + "    inp = {'contradiction_kinds': kinds}\n    del inp['contradiction_kinds']\n" + CALL,
    "clear": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp.clear()\n" + CALL,
    "update": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp.update(contradiction_kinds=None)\n" + CALL,
    "an update nobody can read": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp.update(x)\n" + CALL,
    "|=": RUN + "    inp = {'contradiction_kinds': kinds}\n    inp |= {'contradiction_kinds': None}\n" + CALL,
    "taken away in one branch": RUN + "    inp = {'contradiction_kinds': kinds}\n    if x:\n        inp = {'facts': x}\n" + CALL,
    "taken away later in a loop": (RUN + "    inp = {'contradiction_kinds': kinds}\n    for _ in x:\n        run_step('assemble_clinical', inp)\n"
                                   "        inp.pop('contradiction_kinds')\n"),
    "taken away through another name": RUN + "    inp = {'contradiction_kinds': kinds}\n    other = inp\n    other.pop('contradiction_kinds')\n" + CALL,
    "handed to code that may change it": RUN + "    inp = {'contradiction_kinds': kinds}\n    x(inp)\n" + CALL,
    "taken away in a nested function": (RUN + "    inp = {'contradiction_kinds': kinds}\n    def g():\n        inp.clear()\n    g()\n" + CALL),
    # rule A: code that takes `kinds`
    "a fully qualified call, kinds not passed": ("import generate.pipeline.assemble\n\ndef f(x):\n"
                                                 "    return generate.pipeline.assemble.build_clinical(x)\n"),
    "a star import, kinds not passed": "from .assemble import *\n\ndef f(x):\n    return build_clinical(x)\n",
    "through the package, kinds not passed": "import pipeline\n\ndef f(x):\n    return pipeline.build_clinical(x)\n",
    "a function that takes kinds, as a value": "from . import assemble as AS\n\ndef f(x):\n    build = AS.build_clinical\n    return build(x)\n",
    "kinds None on one side of a condition": "from .assemble import build_clinical\n\ndef f(x, kinds):\n    return build_clinical(x, kinds if x else None)\n",
    "kinds a variable that is None": "from .assemble import build_clinical\n\ndef f(x):\n    kinds = None\n    return build_clinical(x, kinds)\n",
}

NOT_REPORTED = {
    "the map passed": ("from .assemble import KINDS_KEY\n" + RUN + "    inp = {'facts': x, KINDS_KEY: kinds}\n" + CALL),
    "the runner under another name": "from .registry import run_step as go\n\ndef f(kinds):\n    return go('assemble_clinical', {'contradiction_kinds': kinds})\n",
    "the runner in a variable": ("from .registry import run_step\n\ndef f(kinds):\n    go = run_step\n"
                                 "    return go('assemble_clinical', {'contradiction_kinds': kinds})\n"),
    "a fully qualified call": ("import generate.pipeline.assemble\n\ndef f(kinds):\n"
                               "    return generate.pipeline.assemble.assemble_clinical({'contradiction_kinds': kinds})\n"),
    "the map after a spread nobody can read": RUN + "    return run_step('assemble_clinical', {**x, 'contradiction_kinds': kinds})\n",
    "a later key that is another key": RUN + "    return run_step('assemble_clinical', {'contradiction_kinds': kinds} | {'facts': None})\n",
    "an item set to the map": RUN + "    inp = {'facts': x}\n    inp['contradiction_kinds'] = kinds\n" + CALL,
    "an update that gives the map": RUN + "    inp = {'facts': x}\n    inp.update({'contradiction_kinds': kinds})\n" + CALL,
    "dict() that gives the map": RUN + "    return run_step('assemble_clinical', dict({'facts': x}, contradiction_kinds=kinds))\n",
    "the map in both branches": (RUN + "    if x:\n        inp = {'contradiction_kinds': kinds}\n    else:\n"
                                 "        inp = {'facts': x, 'contradiction_kinds': kinds}\n" + CALL),
    "None until the map is given": RUN + "    inp = None\n    while inp is None:\n        inp = {'contradiction_kinds': kinds}\n" + CALL,
    "handed on to a pool": RUN + "    return x.submit(run_step, 'assemble_clinical', {'contradiction_kinds': kinds})\n",
    "a function that takes kinds, given them": "from .assemble import build_clinical\n\ndef f(x, kinds):\n    return build_clinical(x, kinds)\n",
    "another step": "from .registry import STEPS, run_step\n\ndef f(x):\n    return run_step('compose_clinical', x), STEPS['guard_input']\n",
}


@pytest.mark.parametrize("name", sorted(ESCAPES_3))
def test_each_escape_of_re_check_3_is_reported(name):
    assert findings(_planted(ESCAPES_3[name])), name


@pytest.mark.parametrize("name", sorted(NOT_REPORTED))
def test_partner_the_map_given_is_not_reported(name):
    assert findings(_planted(NOT_REPORTED[name])) == [], name
