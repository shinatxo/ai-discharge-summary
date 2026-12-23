"""Codex re-check 1 on PR #34, re-check 3; ruling R-A of decision 48 (19 Dec 2026). The rules as they stand since Codex
re-check 3, finding 4 (decision 61, 21 Dec 2026).

A contradiction's kind is decided ONCE, in the orchestrator, on step 2's output as it wrote it. 8a takes
that decision as the optional input key `contradiction_kinds`; without it, 8a classifies the facts it was
given, which is what the eval replay tools rely on (their records hold only step 3's output). So the rule
that keeps every release path on the one decision is: every call under src/ to code that classifies or
takes the decided map passes the map.

These tests find those calls by READING THE SOURCE, not from a list of known callers. THE DEFAULT IS TO REPORT: what
the rules cannot read is reported, not passed over.
  A. every reference under src/ to a function with a parameter named `kinds` is a call that passes `kinds` (by
     keyword or by place), and never a literal; a reference that is not a call is reported;
  B. every literal step name `assemble_clinical` or `assemble_patient`, and every reference to either function, is a
     call that runs the step with an input that carries the map (`run_step`, `_Run.step`, either handed on, or the
     function itself); or one of the orchestrator's own labels, listed and counted below, or the registry's entry;
     or it is reported;
  C. outside the module that defines it, `contradiction_kinds` is referred to in exactly one place, the orchestrator's
     call, and what is called there is assemble.py's own function: the one decision.
An input carries the map only if it does on every way through the function to that call: a dictionary is read as Python
builds it (the last key wins, a spread or a merge included), and so is everything done to it before the call (an item
set or deleted, `update`, `pop`, `clear`, `|=`). What cannot be read is not the map.

Not read, and stated: a step's name that is built or found at run time (`STEPS[name]`, the runner's own body), and
where a map given to the function from outside came from. 8a refuses a `contradiction_kinds` that is there and is not a
map (bad_input: Codex re-check 2 on PR #34, finding 5); it cannot refuse a key that is not there, because the replay
needs that.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
KEY = "contradiction_kinds"
STEPS_TAKING_THE_MAP = {"assemble_clinical", "assemble_patient"}
CLASSIFIER = "contradiction_kinds"
RUNNERS = {"step", "run_step", "step_runner"}     # `run_step` (registry), `_Run.step` and its `step_runner` (orchestrator)
ORCHESTRATOR = SRC / "generate" / "pipeline" / "orchestrate.py"
REGISTRY = SRC / "generate" / "pipeline" / "registry.py"
# 8a reads its own optional key: without it 8a classifies (the replay). The one place `kinds` may be None.
OPTIONAL_AT_8A = ("assemble", "clinical_with_spans", "inp.get(KINDS_KEY) if isinstance(inp, dict) else None")
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
# Written out in the source, a value is not the map the orchestrator decided: not even an empty dictionary.
_NOT_THE_MAP = (ast.Constant, ast.List, ast.Tuple, ast.Set, ast.JoinedStr, ast.ListComp, ast.SetComp, ast.GeneratorExp,
                ast.Dict, ast.Lambda)


def _modules() -> dict[Path, ast.Module]:
    return {p: ast.parse(p.read_text(encoding="utf-8"), filename=str(p)) for p in sorted(SRC.rglob("*.py"))}


# --- names: what a name or a dotted name in a module refers to -------------------------------------------------------

def _defined(tree: ast.Module) -> set[str]:
    """The names a module defines at its top level (what a star import brings)."""
    out = {n.name for n in tree.body if isinstance(n, (*FUNCTIONS, ast.ClassDef))}
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            out |= {t.id for t in getattr(node, "targets", [getattr(node, "target", None)]) if isinstance(t, ast.Name)}
    return out


DEFINED: dict[str, set[str]] = {}                 # by a module's own name; a package's is its folder's, with its modules
for _path, _tree in _modules().items():
    DEFINED.setdefault(_path.parent.name if _path.stem == "__init__" else _path.stem, set()).update(_defined(_tree))
    DEFINED.setdefault(_path.parent.name, set()).add(_path.stem)


class Names:
    """The imports of one module, followed: aliases, dotted imports and star imports."""

    def __init__(self, path: Path, tree: ast.Module):
        self.here = path.stem
        self.bound: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.bound[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom):
                source = node.module or ""
                for a in node.names:
                    for name in (DEFINED.get(source.split(".")[-1], ()) if a.name == "*" else (a.name,)):
                        self.bound[name if a.name == "*" else a.asname or name] = f"{source}.{name}".strip(".")
        # `go = run_step`: another name for the runner
        self.runners = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and self.last(n.value) in RUNNERS
                        for t in n.targets if isinstance(t, ast.Name)}

    def target(self, node: ast.AST) -> tuple[str | None, str] | None:
        """(module, name) for a name or a dotted name; the module is None where it cannot be told."""
        chain = []
        while isinstance(node, ast.Attribute):
            chain.insert(0, node.attr)
            node = node.value
        if isinstance(node, ast.Name):
            if node.id not in self.bound:
                return (None, chain[-1]) if chain else (self.here, node.id)
            dotted = self.bound[node.id].split(".") + chain
            if len(dotted) == 1:                                                 # the import of a module, or of who knows what
                return ("(a module)" if dotted[0] in DEFINED else None, dotted[0])
            return (dotted[-2], dotted[-1])
        return (None, chain[-1]) if chain else None

    def last(self, node: ast.AST) -> str | None:
        found = self.target(node)
        return found[1] if found else None

    def is_runner(self, node: ast.AST) -> bool:
        return self.last(node) in RUNNERS or (isinstance(node, ast.Name) and node.id in self.runners)


def _constants(trees) -> dict[tuple[str, str], str]:
    """Every module-level `NAME = "text"` under src/: a dict key written as a named constant (`KINDS_KEY: kinds`) is
    read as its text. A name given two texts is left out, so it cannot be read."""
    seen: dict[tuple[str, str], set[str]] = {}
    for path, tree in trees.items():
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        seen.setdefault((path.stem, target.id), set()).add(node.value.value)
    return {name: next(iter(texts)) for name, texts in seen.items() if len(texts) == 1}


CONSTANTS = _constants(_modules())


def _written_out(trees) -> set[tuple[str, str]]:
    """Every module-level name under src/ that is given a literal: passed as the map, it is not the map."""
    return {(path.stem, t.id) for path, tree in trees.items() for node in tree.body
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, _NOT_THE_MAP)
            for t in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(t, ast.Name)}


# --- what an input carries, on every way to a call --------------------------------------------------------------------

MAP, LITERAL, MISSING, UNREAD, UNSET = "the map", "a literal", "no key", "not read", "None"
GIVEN = "given"                       # a value that is not a literal: where it came from is not read
_READS = {"get", "items", "keys", "values", "copy"}               # methods that change nothing
_HARMLESS = {"len", "isinstance", "dict", "sorted", "list", "set", "tuple", "deepcopy", "copy", "dumps"}
NOTHING = (frozenset({UNREAD}), frozenset({GIVEN}))


def _merged(first: frozenset, then: frozenset) -> frozenset:
    """`{**first, **then}`: what `then` says of the key stands, and `first` only where `then` has no key."""
    return (then - {MISSING, UNSET}) | (first if MISSING in then else frozenset())


class Flow:
    """One function's body (or a module's), read in order: for each variable, what it could hold as an input and as a
    value of the map, and a copy of that at every call. Branches are joined, a loop is read until nothing changes, and
    a variable another piece of code could change is not read from there on."""

    def __init__(self, names: Names, body: list[ast.stmt], written_out: set, parameters: list[str] = ()):
        self.names, self.at, self.loops, self.shared, self.written_out = names, {}, [], set(), written_out
        self.block(body, {name: NOTHING for name in parameters})

    # what an expression gives
    def key(self, node: ast.AST | None) -> str | None:
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else "(not a text)"
        return CONSTANTS.get(self.names.target(node)) if isinstance(node, (ast.Name, ast.Attribute)) else None

    def value(self, node: ast.AST, env: dict) -> frozenset:
        if isinstance(node, _NOT_THE_MAP) or (isinstance(node, ast.Call) and self.names.last(node.func) == "dict" and not node.args):
            return frozenset({LITERAL})
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id][1]
        if isinstance(node, (ast.Name, ast.Attribute)) and self.names.target(node) in self.written_out:
            return frozenset({LITERAL})
        if isinstance(node, ast.IfExp):
            return self.value(node.body, env) | self.value(node.orelse, env)
        if isinstance(node, ast.BoolOp):
            return frozenset().union(*(self.value(v, env) for v in node.values))
        return self.value(node.value, env) if isinstance(node, ast.NamedExpr) else frozenset({GIVEN})

    def item(self, state: frozenset, key: ast.AST | None, value: ast.AST, env: dict) -> frozenset:
        """`state` with one key set."""
        name = self.key(key)
        if name == KEY:
            return frozenset(MAP if v == GIVEN else LITERAL for v in self.value(value, env))
        return state if name is not None else state | {UNREAD}

    def input(self, node: ast.AST | None, env: dict) -> frozenset:
        if isinstance(node, ast.Dict):
            state = frozenset({MISSING})
            for k, v in zip(node.keys, node.values, strict=True):
                state = _merged(state, self.input(v, env)) if k is None else self.item(state, k, v, env)
            return state
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return _merged(self.input(node.left, env), self.input(node.right, env))
        if isinstance(node, ast.Name):
            return (NOTHING if node.id in self.shared else env.get(node.id, NOTHING))[0]
        if isinstance(node, ast.IfExp):
            return self.input(node.body, env) | self.input(node.orelse, env)
        if isinstance(node, ast.BoolOp):
            return frozenset().union(*(self.input(v, env) for v in node.values))
        if isinstance(node, ast.NamedExpr):
            return self.input(node.value, env)
        if isinstance(node, ast.Constant) and node.value is None:
            return frozenset({UNSET})                                         # 8a refuses it: bad_input
        if isinstance(node, ast.Call) and self.names.last(node.func) in {"dict", "copy", "deepcopy"}:
            of = node.func.value if isinstance(node.func, ast.Attribute) and not node.args else None   # x.copy()
            state = self.input(node.args[0] if node.args else of, env) if node.args or of is not None else frozenset({MISSING})
            return self.keywords(state, node.keywords, env)
        return frozenset({UNREAD})

    def keywords(self, state: frozenset, keywords: list[ast.keyword], env: dict) -> frozenset:
        for k in keywords:
            state = (_merged(state, self.input(k.value, env)) if k.arg is None
                     else self.item(state, ast.Constant(k.arg), k.value, env))
        return state

    # what an expression does
    def expr(self, node: ast.AST | None, env: dict, safe: bool = False) -> None:
        """Read an expression in the order Python does. `safe`: a variable that stands here is only read."""
        if node is None or isinstance(node, ast.Constant):
            return
        if isinstance(node, ast.Name):
            if not safe and node.id in env:
                env[node.id] = (env[node.id][0] | {UNREAD}, env[node.id][1])      # someone else can change it now
        elif isinstance(node, ast.Lambda):
            self.hidden(node, env)
        elif isinstance(node, (ast.IfExp, ast.BoolOp)):
            first, *others = (node.test, node.body, node.orelse) if isinstance(node, ast.IfExp) else node.values
            self.expr(first, env, safe)
            for other in others:                                                 # may or may not be read
                branch = dict(env)
                self.expr(other, branch, safe)
                self.join(env, branch)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            self.hidden(node, env)
        elif isinstance(node, ast.NamedExpr):
            self.expr(node.value, env, safe)
            env[node.target.id] = (self.input(node.value, env), self.value(node.value, env))
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=True):
                self.expr(k, env, True)
                self.expr(v, env, k is None)
        elif isinstance(node, ast.Call):
            self.call(node, env)
        elif isinstance(node, ast.Attribute):
            self.expr(node.value, env, False)
        else:
            reading = isinstance(node, (ast.BinOp, ast.Compare, ast.UnaryOp, ast.Subscript, ast.JoinedStr, ast.FormattedValue, ast.Slice))
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.expr, ast.Slice)):
                    self.expr(child, env, reading)

    def hidden(self, node: ast.AST, env: dict) -> None:
        """Code that runs later or in its own scope (a nested function, a lambda, a comprehension): every variable it
        names may be changed by it, and a call in it is read as if nothing were known."""
        for inner in ast.walk(node):
            if isinstance(inner, ast.Name) and inner.id in env:
                env[inner.id] = NOTHING
            if isinstance(inner, ast.Call):
                self.at.setdefault(id(inner), []).append({})

    def call(self, node: ast.Call, env: dict) -> None:
        method = node.func if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) else None
        if method is None:
            self.expr(node.func, env, True)
        safe = (self.names.is_runner(node.func) or any(self.names.is_runner(a) for a in node.args)
                or self.names.last(node.func) in _HARMLESS | STEPS_TAKING_THE_MAP)
        for a in node.args:
            self.expr(a.value if isinstance(a, ast.Starred) else a, env, safe)
        for k in node.keywords:
            self.expr(k.value, env, safe or k.arg is None)
        self.at.setdefault(id(node), []).append(dict(env))
        if method is None or method.value.id not in env and method.attr not in {"update", "setdefault"}:
            return
        name = method.value.id
        state, value = env.get(name, NOTHING)
        first, second = [*node.args[:2], None, None][:2]
        if method.attr == "update":
            state = self.keywords(_merged(state, self.input(first, env)) if first is not None else state, node.keywords, env)
        elif method.attr == "setdefault":
            state = state | self.item(state, first, second or ast.Constant(None), env)
        elif method.attr == "pop":
            state = self.without(state, first)
        elif method.attr == "clear":
            state = frozenset({MISSING})
        elif method.attr not in _READS:
            state = state | {UNREAD}
        env[name] = (state, value)

    def without(self, state: frozenset, key: ast.AST | None) -> frozenset:
        name = self.key(key)
        return frozenset({MISSING}) if name == KEY else state if name is not None else state | {UNREAD}

    # statements
    @staticmethod
    def join(env: dict, other: dict | None) -> None:
        for name, (state, value) in (other or {}).items():
            mine = env.get(name, (frozenset(), frozenset()))
            env[name] = (mine[0] | state, mine[1] | value)

    def joined(self, *envs: dict | None) -> dict | None:
        alive = [e for e in envs if e is not None]
        if not alive:
            return None
        out: dict = {}
        for e in alive:
            self.join(out, e)
        return out

    def bind(self, target: ast.AST | None, env: dict, value: ast.AST | None = None) -> None:
        if isinstance(target, ast.Name):
            env[target.id] = NOTHING if value is None else (self.input(value, env), self.value(value, env))
        elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
            self.expr(target.slice, env, True)
            state, held = env.get(target.value.id, NOTHING)
            given = value if value is not None else ast.Name("(not read)")
            env[target.value.id] = (self.item(state, target.slice, given, env), held)
        elif target is not None:
            for inner in ast.walk(target):
                if isinstance(inner, ast.Name):
                    env[inner.id] = NOTHING

    def block(self, body: list[ast.stmt], env: dict | None, trail: list | None = None) -> dict | None:
        """The variables after `body`, or None where nothing goes on past it."""
        for s in body:
            if env is None:
                return None
            env = self.statement(s, env, trail)
            if trail is not None and env is not None:
                trail.append(dict(env))
        return env

    def statement(self, s: ast.stmt, env: dict, trail: list | None) -> dict | None:
        if isinstance(s, (*FUNCTIONS, ast.ClassDef)):
            self.hidden(s, env)
        elif isinstance(s, ast.If):
            self.expr(s.test, env, True)
            return self.joined(self.block(s.body, dict(env), trail), self.block(s.orelse, dict(env), trail))
        elif isinstance(s, (ast.For, ast.AsyncFor, ast.While)):
            self.expr(s.test if isinstance(s, ast.While) else s.iter, env, isinstance(s, ast.While))
            while True:
                self.loops.append([])
                turn = dict(env)
                if not isinstance(s, ast.While):
                    self.bind(s.target, turn)
                end = self.joined(env, self.block(s.body, turn, trail), *self.loops.pop())
                if isinstance(s, ast.While):
                    self.expr(s.test, end, True)
                if end == env:
                    break
                env = end
            return self.joined(env, self.block(s.orelse, dict(env), trail))
        elif isinstance(s, (ast.With, ast.AsyncWith)):
            for w in s.items:
                self.expr(w.context_expr, env)
                self.bind(w.optional_vars, env)
            return self.block(s.body, env, trail)
        elif isinstance(s, (ast.Try, ast.TryStar)):
            seen: list = [dict(env)]                                             # it can stop after any statement
            end = self.block(s.body, dict(env), seen)
            ends = [self.block(s.orelse, end, seen)]
            for h in s.handlers:
                start = self.joined(*seen)
                if h.name:
                    start[h.name] = NOTHING
                ends.append(self.block(h.body, start, seen))
            if trail is not None:
                trail.extend(seen)
            after = self.joined(*ends)
            if s.finalbody:
                self.block(s.finalbody, self.joined(*seen), trail)
                after = self.block(s.finalbody, after, trail) if after is not None else None
            return after
        elif isinstance(s, ast.Match):
            self.expr(s.subject, env)
            ends = [dict(env)]
            for case in s.cases:
                branch = dict(env)
                for inner in ast.walk(case.pattern):
                    for bound in (getattr(inner, "name", None), getattr(inner, "rest", None)):
                        if isinstance(bound, str):
                            branch[bound] = NOTHING
                self.expr(case.guard, branch, True)
                ends.append(self.block(case.body, branch, trail))
            return self.joined(*ends)
        elif isinstance(s, (ast.Assign, ast.AnnAssign)):
            self.expr(s.value, env)
            for target in s.targets if isinstance(s, ast.Assign) else [s.target] if s.value is not None else []:
                self.bind(target, env, s.value)
        elif isinstance(s, ast.AugAssign):
            self.expr(s.value, env, True)
            if isinstance(s.target, ast.Name):
                state, _ = env.get(s.target.id, NOTHING)
                merged = _merged(state, self.input(s.value, env)) if isinstance(s.op, ast.BitOr) else frozenset({UNREAD})
                env[s.target.id] = (merged, frozenset({GIVEN}))
            elif isinstance(s.target, ast.Subscript) and isinstance(s.target.value, ast.Name) and self.key(s.target.slice) in (None, KEY):
                env[s.target.value.id] = NOTHING
        elif isinstance(s, ast.Delete):
            for target in s.targets:
                if isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
                    state, value = env.get(target.value.id, NOTHING)
                    env[target.value.id] = (self.without(state, target.slice), value)
        elif isinstance(s, (ast.Global, ast.Nonlocal)):
            self.shared.update(s.names)                                          # another function may change it
        elif isinstance(s, (ast.Break, ast.Continue)):
            self.loops[-1].append(dict(env))
            return None
        else:                                     # Expr, Return, Raise, Assert, Import, Pass, ...
            for child in ast.iter_child_nodes(s):
                if isinstance(child, ast.expr):
                    self.expr(child, env)
            if isinstance(s, (ast.Return, ast.Raise)):
                return None
        return env


WRITTEN_OUT = _written_out(_modules())


class Module:
    """One module read whole: its names, and for every call what each variable could hold there."""

    def __init__(self, path: Path, tree: ast.Module):
        self.path, self.tree, self.names = path, tree, Names(path, tree)
        self.written_out = WRITTEN_OUT | _written_out({path: tree})
        self.attributes_set = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)}
        self.flows: dict[int, tuple[Flow, dict]] = {}
        self.inside: dict[int, ast.AST] = {}                                     # a node -> the function around it
        for fn in [tree, *(n for n in ast.walk(tree) if isinstance(n, FUNCTIONS))]:
            given = [a.arg for a in ast.walk(fn.args) if isinstance(a, ast.arg)] if fn is not tree else []
            flow = Flow(self.names, fn.body, self.written_out, given)
            for node, env in flow.at.items():
                self.flows[node] = (flow, flow.joined(*env))                     # an inner function is read later: it wins
            for node in ast.walk(fn):
                self.inside[id(node)] = fn

    def where(self, node: ast.AST) -> str:
        return f"{self.path.relative_to(SRC)}:{node.lineno}"

    def carries(self, call: ast.Call, given: ast.AST | None, as_value: bool = False) -> bool:
        """Is `given` the map (or an input that carries it) on every way to `call`? None is refused by 8a itself."""
        flow, env = self.flows.get(id(call), (Flow(self.names, [], self.written_out), {}))
        if given is None or env is None:
            return False
        found = flow.value(given, env) if as_value else flow.input(given, env) - {UNSET}
        return found == ({GIVEN} if as_value else {MAP})

    def references(self, wanted):
        """Every name or dotted name in the module that refers to one of `wanted` (a test of (module, name))."""
        return [n for n in ast.walk(self.tree) if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load)
                and wanted(self.names.target(n))]

    def calls(self) -> list[ast.Call]:
        return [n for n in ast.walk(self.tree) if isinstance(n, ast.Call)]


def _read(trees) -> list[Module]:
    return [Module(path, tree) for path, tree in trees.items()]


# --- rule A -----------------------------------------------------------------------------------------------------------

def _takes_the_map(trees) -> dict[tuple[str, str], int | None]:
    """(module, function) -> the place of its `kinds` parameter, or None where it is keyword-only."""
    out = {}
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, FUNCTIONS):
                positional = [a.arg for a in node.args.posonlyargs + node.args.args]
                if "kinds" in positional:
                    out[(path.stem, node.name)] = positional.index("kinds")
                elif "kinds" in [a.arg for a in node.args.kwonlyargs]:
                    out[(path.stem, node.name)] = None
    return out


TAKES = _takes_the_map(_modules())


def test_the_search_finds_the_code_that_takes_the_map():
    # Not the list the rule uses: a check that the search reads what it should. Each of these must be found.
    for expected in [("assemble", "contradictions"), ("assemble", "_build"), ("assemble", "build_clinical"),
                     ("assemble", "clinical_with_spans"), ("review_render", "render"), ("review_render", "_laid_out")]:
        assert expected in TAKES, expected


def _missing_map_args(trees) -> tuple[list[str], int]:
    """Rule A over `trees`: each reference to code that takes `kinds` that is not a call which passes it."""
    by_name = {name for _, name in TAKES}

    def wanted(target, module) -> bool:
        if target is None or target[1] not in by_name or target in TAKES:
            return target in TAKES
        # Another module's own function of that name is not it. A package that passes it on, or a thing that cannot be
        # told (`x.build_clinical`), may be, and is reported: unless this module itself sets an attribute of that name,
        # which is then its own data (review_app's `self.render`, what a render gave).
        if target[0] is None:
            return target[1] not in module.attributes_set
        return target[0] in DEFINED and target[1] not in DEFINED[target[0]] and target[0] != module.names.here
    missing, checked = [], 0
    for module in _read(trees):
        calls = {id(c.func): c for c in module.calls()}
        for node in module.references(lambda t, m=module: wanted(t, m)):
            target, call = module.names.target(node), calls.get(id(node))
            checked += 1
            if call is None or target not in TAKES:
                missing.append(f"{module.where(node)} {target[1]}, " + ("as a value" if call is None else "from where?"))
                continue
            place = TAKES[target]
            star = any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords)
            given = [k.value for k in call.keywords if k.arg == "kinds"]
            given += [call.args[place]] if place is not None and len(call.args) > place and not star else []
            optional = len(given) == 1 and (*target, ast.unparse(given[0])) == OPTIONAL_AT_8A and module.path.stem == "assemble"
            if not optional and (not given or not all(module.carries(call, g, as_value=True) for g in given)):
                missing.append(f"{module.where(node)} {target[1]}")
    return missing, checked


def test_every_call_to_code_that_takes_the_map_passes_it():
    missing, checked = _missing_map_args(_modules())
    assert checked >= 8, checked          # the calls the search reaches: a guard against a search that finds none
    assert not missing, missing


# --- rule B -----------------------------------------------------------------------------------------------------------

def _is_step_name(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value in STEPS_TAKING_THE_MAP


def _step_call(module: Module, call: ast.Call) -> tuple[ast.AST, ast.AST | None] | None:
    """For a call that runs 8a or 8b: what names the step (a literal, or the function), and the step's input."""
    if module.names.last(call.func) in STEPS_TAKING_THE_MAP:
        return call.func, call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "inp"), None)
    # The runner called, or handed on (`pool.submit(r.step, name, input)`): the name and the input follow it.
    after = (call.args if module.names.is_runner(call.func)
             else next((call.args[i + 1:] for i, a in enumerate(call.args) if module.names.is_runner(a)), None))
    if after is None or any(isinstance(a, ast.Starred) for a in call.args):
        return None
    given = {k.arg: k.value for k in call.keywords}
    name = after[0] if after else given.get("name")
    return (name, after[1] if len(after) > 1 else given.get("input", given.get("inp"))) if _is_step_name(name) else None


def _labels(module: Module, runs: dict[int, str]) -> dict[int, str]:
    """The places where a step's name is a label and runs nothing. Only these shapes, only in these two files:
      the registry's own entry     Step("assemble_clinical", ..., assemble_clinical)
      the step that failed         _Failed("assemble_clinical", ...)
      an output, taken by name     outs["assemble_clinical"], where `outs` is a dictionary this function made
      a step's future, by name     running["assemble_clinical"] = <a call rule B reads>, or the same in a dictionary
    `runs`: the calls rule B reads, and the step each runs."""
    out: dict[int, str] = {}
    for node in ast.walk(module.tree):
        if module.path == REGISTRY and isinstance(node, ast.Call) and module.names.last(node.func) == "Step" and len(node.args) == 4:
            if _is_step_name(node.args[0]) and module.names.target(node.args[3]) == ("assemble", node.args[0].value):
                out[id(node.args[0])] = out[id(node.args[3])] = "the registry's entry"
        if module.path != ORCHESTRATOR:
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "_Failed" and node.args and _is_step_name(node.args[0]):
            out[id(node.args[0])] = "the step that failed"
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=True):
                if _is_step_name(k) and runs.get(id(v)) == k.value:
                    out[id(k)] = "a step's future"
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript) and _is_step_name(node.targets[0].slice):
            if len(node.targets) == 1 and runs.get(id(node.value)) == node.targets[0].slice.value:
                out[id(node.targets[0].slice)] = "a step's future"
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and _is_step_name(node.slice)
                and isinstance(node.value, ast.Name) and _own_dictionary(module.inside[id(node)], node.value.id)):
            out[id(node.slice)] = "an output"
    return out


def _own_dictionary(fn: ast.AST, name: str) -> bool:
    """Every value `name` is given in this function is a dictionary written there."""
    given = [n.value for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.AnnAssign))
             for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name) and t.id == name]
    return bool(given) and all(isinstance(v, ast.Dict) for v in given)


def _step_findings(trees) -> tuple[list[str], int, Counter]:
    """Rule B over `trees`: what it reports, how many calls it read, and the labels it passed over."""
    out, checked, labels = [], 0, Counter()
    for module in _read(trees):
        runs, read = {}, set()
        for call in module.calls():
            found = _step_call(module, call)
            if found is None:
                continue
            named, given = found
            step = named.value if isinstance(named, ast.Constant) else module.names.last(named)
            runs[id(call)] = step
            read.add(id(named))
            checked += 1
            if not module.carries(call, given):
                out.append(f"{module.where(call)} {step} run without the map")
        label = _labels(module, runs)
        named = [n for n in ast.walk(module.tree) if _is_step_name(n)]
        for node in named + module.references(lambda t: t is not None and t[1] in STEPS_TAKING_THE_MAP):
            if id(node) in label:
                labels[(module.path.stem, label[id(node)], ast.unparse(node).strip("'"))] += 1
            elif id(node) not in read:
                out.append(f"{module.where(node)} {ast.unparse(node)}: neither a call this rule reads nor a known label")
    return out, checked, labels


def test_every_step_name_and_reference_is_a_call_that_gives_the_map_or_a_known_label():
    found, checked, labels = _step_findings(_modules())
    assert not found, found
    assert checked >= 2, checked
    # The labels, counted: a new one is looked at before it is added here.
    assert labels == {("registry", "the registry's entry", step): 2 for step in STEPS_TAKING_THE_MAP} | {
        ("orchestrate", "the step that failed", "assemble_clinical"): 2,
        ("orchestrate", "the step that failed", "assemble_patient"): 1,
        ("orchestrate", "a step's future", "assemble_clinical"): 1, ("orchestrate", "a step's future", "assemble_patient"): 1,
        ("orchestrate", "an output", "assemble_clinical"): 1, ("orchestrate", "an output", "assemble_patient"): 1}


# --- rule C -----------------------------------------------------------------------------------------------------------

def _classifier_outside(trees) -> list[tuple[str, tuple[str | None, str], bool]]:
    """Rule C over `trees`: every reference outside assemble.py to anything called `contradiction_kinds`: its file, the
    (module, name) it resolves to, and whether it is a call. One that cannot be resolved is counted, with no module."""
    outside = []
    for module in _read(trees):
        called = {id(c.func) for c in module.calls()}
        outside += [(str(module.path.relative_to(SRC)), module.names.target(n), id(n) in called)
                    for n in module.references(lambda t: t is not None and t[1] == CLASSIFIER) if module.path.stem != "assemble"]
    return outside


THE_ONE_CALL = [("generate/pipeline/orchestrate.py", ("assemble", CLASSIFIER), True)]


def test_the_classifier_is_called_once_outside_its_module_in_the_orchestrator():
    outside = _classifier_outside(_modules())
    assert outside == THE_ONE_CALL, outside
    # A module is known by its own name, so "assemble" must be one file.
    assert [p for p in _modules() if p.stem == "assemble"] == [ORCHESTRATOR.parent / "assemble.py"]


# Codex re-check 4 on PR #34, finding 4 (decision 63). CLASS: rule C read by the last part of a name, so that a call to
# another function of the same name is taken for the one decision. The rewrite of re-check 3 lost the module, which the
# rule had until then. Each case stands in the orchestrator's place, in an invented tree of that one module.
CALLS_IT = "\n\ndef decide(written, checked, flags):\n    return {}(written, checked, flags)\n"
NOT_THE_CLASSIFIER = {
    "another module exports the name": "from .invented_kinds import contradiction_kinds" + CALLS_IT.format("contradiction_kinds"),
    "another module exports it, under an alias": "from .invented_kinds import contradiction_kinds as ck" + CALLS_IT.format("ck"),
    "an attribute of another module": "from . import invented_kinds as AS" + CALLS_IT.format("AS.contradiction_kinds"),
    "a function of the orchestrator's own": ("def contradiction_kinds(written, checked, flags):\n    return {}\n"
                                             + CALLS_IT.format("contradiction_kinds")),
    "an object nobody can read": "from .assemble import KINDS_KEY" + CALLS_IT.format("(lambda x: x)(KINDS_KEY).contradiction_kinds"),
    "the classifier, and another's beside it": ("from .assemble import contradiction_kinds\nfrom .invented_kinds import contradiction_kinds as ck"
                                                + CALLS_IT.format("contradiction_kinds") + CALLS_IT.format("ck")),
    "the classifier passed on, not called": "from .assemble import contradiction_kinds\n\nDECIDE = contradiction_kinds\n",
}
THE_CLASSIFIER = {
    "by its name": "from .assemble import contradiction_kinds" + CALLS_IT.format("contradiction_kinds"),
    "under an alias": "from .assemble import contradiction_kinds as ck" + CALLS_IT.format("ck"),
    "through its module": "from . import assemble as AS" + CALLS_IT.format("AS.contradiction_kinds"),
}


@pytest.mark.parametrize("name", sorted(NOT_THE_CLASSIFIER))
def test_a_call_that_is_not_the_classifiers_is_not_taken_for_it(name):
    outside = _classifier_outside({ORCHESTRATOR: ast.parse(NOT_THE_CLASSIFIER[name])})
    assert outside and outside != THE_ONE_CALL, outside


@pytest.mark.parametrize("name", sorted(THE_CLASSIFIER))
def test_partner_the_classifier_is_known_however_it_is_imported(name):
    assert _classifier_outside({ORCHESTRATOR: ast.parse(THE_CLASSIFIER[name])}) == THE_ONE_CALL


# --- Codex re-check 2 on PR #34, finding 5 (decision 52; the plan approved in decision 58) ---------------------------
# CLASS: a path to 8a or 8b, or a value of the map, that the pin test does not read, so that its omission passes it.
# Each escape Codex found, and the rest of the class, planted in an invented module: the rules must report each one.

def findings(trees) -> list[str]:
    """Everything the rules report over `trees`."""
    return _missing_map_args(trees)[0] + _step_findings(trees)[0]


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
    "kinds an empty dict()": "from .assemble import build_clinical\n\ndef f(x):\n    return build_clinical(x, dict())\n",
    "kinds a module's own None": "from .assemble import build_clinical\n\nNO_KINDS = None\n\ndef f(x):\n    return build_clinical(x, NO_KINDS)\n",
    "a function that takes kinds, on a thing nobody can tell": "def f(x, facts):\n    return x.build_clinical(facts)\n",
    "a variable another function changes": (RUN + "    inp = {'contradiction_kinds': kinds}\n    def g():\n        nonlocal inp\n        inp = {}\n"
                                           "    g()\n" + CALL),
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
