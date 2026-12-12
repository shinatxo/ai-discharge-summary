"""The SPA's clinician-facing messages against the server's own code (W10 PR 2; ADR-013).

`ui-spa/src/review/messages.json` is ONE file: the SPA imports it and this test reads it.
So a code, a block, a reason, a warning kind, a mark, a check or a limit the server can
produce cannot be without a sentence, and a sentence cannot quote a limit the server does
not apply.

The codes are read from where they are RAISED (CSO ruling c1, 5 Dec 2026), not from a
docstring: the AST of review_app.py and review_render.py is walked for every literal code
in Refuse(...), ReviewError(...) and every error body. Messages are keyed on HTTP status
and code (ruling a4): a ReviewError that reaches the caller from the loader is a 409 and
means the generation cannot be reviewed; the same code from a decision is a 422.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

import review_fixture as F  # noqa: F401  (puts src/generate on the path)

import review_render as RR  # noqa: E402
from pipeline import assemble as AS  # noqa: E402
from pipeline import meaning as MN  # noqa: E402
from pipeline import reconcile as RC  # noqa: E402
from pipeline import render as RN  # noqa: E402
from pipeline import safety_net as SN  # noqa: E402
from pipeline.compose import A_HEADINGS, B_HEADINGS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MESSAGES = ROOT / "ui-spa" / "src" / "review" / "messages.json"
FIXTURES = ROOT / "ui-spa" / "src" / "test" / "fixtures" / "review-views.json"
REVIEW_APP = ROOT / "src" / "generate" / "review_app.py"
REVIEW_RENDER = ROOT / "src" / "generate" / "review_render.py"
DISPATCHER = ROOT / "src" / "dispatcher" / "app.py"
STATUS = ROOT / "src" / "status" / "app.py"
ASSEMBLE = ROOT / "src" / "generate" / "pipeline" / "assemble.py"

CLOSED = "These drafts cannot be reviewed or released. Start a new generation, or write the documents by hand."


@pytest.fixture(scope="module")
def messages() -> dict:
    return json.loads(MESSAGES.read_text(encoding="utf-8"))


# --- reading the codes from the code ------------------------------------------------------------

def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _name(func) -> str:
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _const(node, kind):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, kind) else None


def refuse_calls(tree) -> tuple[set[tuple[int, str]], list[str]]:
    """Every Refuse(status, code): the literal pairs, and the source of each call that is
    NOT two literals (those are the sites that pass a ReviewError's code through)."""
    pairs, dynamic = set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) == "Refuse":
            status, code = _const(node.args[0], int), _const(node.args[1], str)
            if status is not None and code is not None:
                pairs.add((status, code))
            else:
                dynamic.append(ast.unparse(node))
    return pairs, dynamic


def review_error_codes(tree) -> set[str]:
    codes = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) == "ReviewError":
            code = _const(node.args[0], str)
            assert code is not None, f"a ReviewError without a literal code: {ast.unparse(node)}"
            codes.add(code)
    return codes


def error_bodies(tree, http_names=("_http", "_http_response")) -> tuple[set[tuple[int, str]], set[str]]:
    """Every dict literal with an "error" key. Returns (the pairs whose status is a literal
    in the enclosing response call, every code)."""
    pairs, codes = set(), set()
    in_call = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _name(node.func) in http_names and len(node.args) == 2:
            status = _const(node.args[0], int)
            for sub in ast.walk(node.args[1]):
                if isinstance(sub, ast.Dict):
                    in_call[id(sub)] = status
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for k, v in zip(node.keys, node.values):
            if _const(k, str) == "error":
                code = _const(v, str)
                if code is None:
                    # The one body built from a variable: the handler sending a Refuse's own code.
                    assert ast.unparse(v) == "r.code", f"an error body without a literal code: {ast.unparse(node)}"
                    continue
                codes.add(code)
                if in_call.get(id(node)) is not None:
                    pairs.add((in_call[id(node)], code))
    return pairs, codes


def tuple_constant(tree, name: str) -> tuple[str, ...]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise AssertionError(f"{name} not found")


def expected_review_pairs() -> set[tuple[int, str]]:
    app = _tree(REVIEW_APP)
    literal, dynamic = refuse_calls(app)
    unprocessable = set(tuple_constant(app, "UNPROCESSABLE"))
    render_codes = review_error_codes(_tree(REVIEW_RENDER)) | review_error_codes(app)
    body_pairs, body_codes = error_bodies(app)
    pairs = set(literal) | body_pairs
    # A ReviewError's code reaches the caller through the two dynamic sites: from the
    # loader as 409 (any code), from a decision as 422 if UNPROCESSABLE, else 409.
    pairs |= {(409, c) for c in render_codes}
    pairs |= {(422, c) for c in render_codes & unprocessable}
    assert unprocessable <= render_codes
    # Every code in a body is in a pair (not_found's body is used by the 404 path).
    assert body_codes <= {c for _s, c in pairs}
    return pairs


def by_status_pairs(section: dict) -> set[tuple[int, str]]:
    return {(int(status), code) for status, codes in section["by_status"].items() for code in codes}


# --- the refusal codes (ruling c1, a4) ----------------------------------------------------------

def test_the_only_refuse_calls_without_two_literals_are_the_two_that_pass_a_review_error_through():
    _literal, dynamic = refuse_calls(_tree(REVIEW_APP))
    assert sorted(dynamic) == sorted([
        "Refuse(409, exc.code)",
        "Refuse(422 if exc.code in UNPROCESSABLE else 409, exc.code, exc.detail)",
    ]), "a new dynamic Refuse site: teach expected_review_pairs() which statuses it can send"


def test_every_status_and_code_the_review_api_can_return_has_a_message_and_none_is_spare(messages):
    expected = expected_review_pairs()
    assert len(expected) > 35
    assert by_status_pairs(messages["review"]) == expected


def test_every_review_message_has_text_and_a_known_after(messages):
    composed = {("409", "status_contradicts_entries"), ("422", "edit_invalid"), ("422", "required_block_missing")}
    for status, codes in messages["review"]["by_status"].items():
        for code, entry in codes.items():
            assert entry["after"] in ("closed", "refresh", "stay"), (status, code)
            assert bool(entry["text"]) != ((status, code) in composed), (status, code)
    assert messages["review"]["fallback"]["text"] and messages["review"]["fallback"]["after"] == "refresh"
    # A decision whose answer was lost has three sentences, by what the refreshed view shows.
    # A decision whose answer was lost, and one the server failed, each have two sentences:
    # the view shows it recorded, or it cannot be told. There is no "not recorded": a read can
    # be answered before the write it follows has committed (Codex re-check 1, findings 3, 4).
    # Codex re-check 2 (ruling 2, 6 Dec 2026): the "recorded" sentence of each pair is withdrawn.
    # A view cannot show which request wrote what it holds, so nothing claims it.
    for group in ("lost", "failed"):
        assert set(messages["review"][group]) == {"unknown"}
        assert all(messages["review"][group].values())
    assert "was not recorded" not in MESSAGES.read_text(encoding="utf-8")
    assert "was recorded" not in MESSAGES.read_text(encoding="utf-8")


def test_a_409_with_a_decision_code_is_the_cannot_be_reviewed_message_never_the_edit_message(messages):
    """Ruling a4: the loader returns ReviewError codes as 409 on GET and POST alike."""
    unprocessable = tuple_constant(_tree(REVIEW_APP), "UNPROCESSABLE")
    at_409, at_422 = messages["review"]["by_status"]["409"], messages["review"]["by_status"]["422"]
    for code in unprocessable + ("rerender_mismatch", "not_reviewable"):
        assert at_409[code] == {"text": CLOSED, "after": "closed"}, code
    for code in unprocessable:
        assert at_422[code]["after"] == "stay" and at_422[code]["text"] != CLOSED, code


def test_both_reasons_of_a_contradicting_status_have_a_message(messages):
    assert set(messages["review"]["reasons"]) == {RR.REASON_ACTIVE, RR.REASON_EMPTY}
    assert all(messages["review"]["reasons"].values())


def test_every_required_block_has_a_name_in_each_document_that_can_require_it_and_a_way_through(messages):
    names, ways = messages["blocks"]["names"], messages["blocks"]["ways"]
    assert set(names) == set(RR.BLOCK_NAMES) == set(ways)
    assert all(ways.values())
    # Which document can require which block: review_render.render's `expected`, and the
    # "Held back" pointer in A and B.
    can_require = {
        RR.BLOCK_IDENTIFIERS: {"part_a"}, RR.BLOCK_LANGUAGE: {"part_a"}, RR.BLOCK_RE: {"part_b"},
        RR.BLOCK_SIGN_OFF: {"part_b"}, RR.BLOCK_TRANSLATION: {"part_c"}, RR.BLOCK_PINNED: {"part_c"},
        RR.BLOCK_CONFLICTS: {"part_a", "part_b"}, RR.BLOCK_RESUS: {"part_a", "part_b"},
        RR.BLOCK_HELD: {"part_a", "part_b"}, RR.BLOCK_MEDS: set(RR.DOCS), RR.BLOCK_SAFETY_NET: set(RR.DOCS),
    }
    assert {b: set(d) for b, d in names.items()} == can_require
    for per_doc in names.values():
        for entry in per_doc.values():
            assert entry["find"] and "{found}" in entry["name"]


def test_each_block_label_is_what_the_fixture_document_that_requires_it_prints(messages):
    """T11: a display label cannot drift from the document. Every required block of every
    document in every fixture view is found by its label, at the start of a line."""
    views = json.loads(FIXTURES.read_text(encoding="utf-8"))["views"]
    seen = set()
    for name, view in views.items():
        for doc in RR.DOCS:
            lines = view["units"][doc]["text"].split("\n")
            for block in view["units"][doc]["required_blocks"]:
                finds = messages["blocks"]["names"][block][doc]["find"]
                assert any(line.startswith(f) for line in lines for f in finds), (name, doc, block)
                seen.add((doc, block))
    every = {(doc, block) for block, docs in messages["blocks"]["names"].items() for doc in docs}
    assert seen == every, f"no fixture document requires: {sorted(every - seen)}"


# --- the warning kinds (ruling a3, c1) ----------------------------------------------------------

def warn_kinds_in_code() -> set[str]:
    kinds = set()
    for node in ast.walk(_tree(ASSEMBLE)):
        if isinstance(node, ast.Call) and _name(node.func) == "_warn":
            kind = node.args[2]
            if _const(kind, str) is not None:
                kinds.add(kind.value)
            else:
                # The only non-literal kind is a lookup in MN.CHECK_OF: every value of it.
                assert ast.unparse(kind).startswith("MN.CHECK_OF["), ast.unparse(kind)
                kinds |= set(MN.CHECK_OF.values())
    return kinds


def test_every_warning_kind_the_code_can_emit_has_a_sentence_and_none_is_spare(messages):
    kinds = warn_kinds_in_code()
    assert kinds == set(AS.WARNING_KINDS) and len(kinds) == 8
    assert set(messages["warnings"]["kinds"]) == kinds
    assert all(messages["warnings"]["kinds"].values())


def test_the_warning_headings_are_the_labels_the_documents_print(messages):
    heads = messages["warnings"]["headings"]
    assert heads["ab"] == {h: AS.label(h) for h in dict.fromkeys(A_HEADINGS + B_HEADINGS)}
    assert heads["c"] == {key: list(dict.fromkeys(RN.HEADINGS[a][key] for a in RN.AUDIENCES))
                          for key in RN.ORDER}


# --- the medicines editor's words ---------------------------------------------------------------

def test_marks_failsafe_reasons_checks_statuses_and_tags_are_the_servers_sets(messages):
    med = messages["medicines"]
    assert set(med["marks"]) == {RR.MARK_CONFLICT, RR.MARK_INFERRED, RR.MARK_UNVERIFIED}
    assert set(med["failsafe"]) == set(RC.FAILSAFE_REASONS)
    assert set(med["checks"]) == set(RC.CHECKS)
    assert set(med["status"]) == set(AS.MED_STATUSES)
    assert {t: w.upper() for t, w in med["tags"].items()} == AS.TAG_WORD     # the documents' own words
    assert set(med["fields"]) == set(RR.VALUE_FIELDS) - {"tag"} == set(messages["rules"]["text_fields"])
    assert set(med["cite_roles"]) == {"dh", "discharge"}
    for group in ("marks", "failsafe", "checks", "status", "tags", "fields"):
        assert all(med[group].values()), group


def test_part_c_is_blocked_under_exactly_the_statuses_whose_medicines_box_is_a_note_to_the_clinician(messages):
    blocked = set()
    for status in AS.MED_STATUSES:
        recon = F.reconciliation(status)
        # One clean entry under "listed" (a marked entry prints its own bracketed note); no
        # entry under the other three, which is the only list they can stand over.
        recon["reconciliation"] = recon["reconciliation"][:1] if status == "listed" else []
        if "[" in RN.medicines_box(recon):
            blocked.add(status)
    assert blocked == set(messages["rules"]["part_c_blocked_statuses"]) and len(blocked) == 2


# --- what the SPA must know to read a view (Codex round 1, findings 1, 5 and 9) -------------------

def test_the_values_the_spa_treats_as_known_are_the_servers_sets(messages, load_dispatcher, load_review):
    """The SPA does not read a view that holds an unknown recorded action, clinician state,
    tag, status, block name or citation role, and does not show a line id or use a job id that
    is not well formed. Each of those sets and patterns is the server's own."""
    import review_record as REC
    rules = messages["rules"]
    assert tuple(rules["recorded_actions"]) == REC.ACTIONS
    assert tuple(rules["clinician_states"]) == RR.CLINICIAN_STATES
    assert rules["line_id_pattern"] == RC._LINE_ID.pattern
    review = load_review()
    assert rules["job_id_pattern"] == review._ULID_RE.pattern
    dispatcher = load_dispatcher()
    for _ in range(50):                      # what the dispatcher makes is what the SPA accepts
        assert re.fullmatch(rules["job_id_pattern"], dispatcher._ulid())


def test_the_view_has_the_fields_the_spa_requires_of_it():
    """validate.ts refuses a view without these. They are read from a real view (the fixtures
    are built from the review function), so a renamed field fails here, not in a browser."""
    views = json.loads(FIXTURES.read_text(encoding="utf-8"))["views"]
    for name, view in views.items():
        assert {"job_id", "review_rev", "finalised", "documents_open", "expires_at", "units", "warnings"} <= set(view)
        for doc in RR.DOCS:
            unit = view["units"][doc]
            assert {"sha256", "state", "text", "final_text", "can_release", "required_blocks"} <= set(unit), (name, doc)
        assert set(view["units"]["part_a"]["blocks"]) == set(RR.STEP_UNITS)
        assert isinstance(view["units"]["part_c"]["banner"], str)
        meds = view["units"][RR.UNIT_5A]
        for entry in meds["entries"]:
            assert {"entry_id", "tag", "marks", "clinician", "cites", "failsafe_reasons", "checks"} <= set(entry)
            assert all(set(c) == {"role", "lines", "quote"} for c in entry["cites"])
        assert {"advice_text", "pinned_line", "edited"} <= set(view["units"][RR.UNIT_5B])
        assert type(view["units"][RR.UNIT_5B]["edited"]) is bool
        assert all(set(w) == {"part", "heading", "kind", "sentence"} for w in view["warnings"])


# --- the two step blocks (Codex re-check 2, finding 1) -------------------------------------------
#
# validate.ts reads a view only if each of PART A's two ranges holds the block review_render
# renders for that unit, as far as the view itself can show it. The three server strings it
# uses, and each fact it relies on, are held to review_render here.

def step_blocks_hold(rules: dict, part_a: str, blocks: dict, advice: dict) -> bool:
    """The rule of ui-spa/src/review/validate.ts (stepBlocksHold), written again."""
    lines = part_a.split("\n")
    meds = lines[blocks[RR.UNIT_5A]["start_line"]:blocks[RR.UNIT_5A]["end_line"]]
    block = lines[blocks[RR.UNIT_5B]["start_line"]:blocks[RR.UNIT_5B]["end_line"]]
    heads = rules["step_block_headings"]
    if meds[0] != heads[RR.UNIT_5A] or len(meds) < 2 or block[0] != heads[RR.UNIT_5B]:
        return False
    pinned, tail = advice["pinned_line"], ["", rules["pinned_label_line"], advice["pinned_line"]]
    if advice["edited"]:
        text = advice["advice_text"]
        return block[1:] == ([pinned] if text == "" else text.split("\n") + tail)
    return block[1:] == [pinned] or (len(block) >= 5 and block[-3:] == tail)


def test_the_strings_the_spa_checks_the_step_blocks_with_are_the_servers(messages):
    rules = messages["rules"]
    assert rules["step_block_headings"] == {RR.UNIT_5A: AS.label("medications"), RR.UNIT_5B: AS.label("safety_net")}
    assert rules["pinned_label_line"] == SN.AB_PINNED_LABEL
    # ... and review_render builds each block with that heading as its first line.
    source = REVIEW_RENDER.read_text(encoding="utf-8")
    assert 'meds_block = [AS.label("medications")] + ' in source
    assert 'advice_lines = [AS.label("safety_net")] + sn["part_ab"].split("\\n")' in source
    assert '"blocks": {UNIT_5A: _step_block(required["part_a"], BLOCK_MEDS, meds_block),' in source
    assert 'UNIT_5B: _step_block(required["part_a"], BLOCK_SAFETY_NET, advice_lines)}}' in source


@pytest.mark.parametrize("documented", [True, False])
@pytest.mark.parametrize("edit", [None, "", "Rest at home.", "Rest.\n\nDrink fluids.\nCall the ward if worse.",
                                  SN.AB_PINNED_LABEL, SN.ADULT_LINE + "\nRest.", "- Amoxicillin 500mg TDS — NEW"])
def test_on_every_route_review_render_builds_the_step_blocks_the_spa_expects(messages, documented, edit):
    """The four routes: the draft's own advice (documented, or none: the fallback), and
    advice the clinician edited (to some text, or to nothing). On each, 5a's range starts
    at its heading and holds more; 5b's is the heading and then exactly `part_ab`; and
    `part_ab` is what the SPA expects from the three fields the view gives it. Edited advice
    may hold the label line, the pinned line or a line of the medicines box as its own."""
    outcome, _notes, _trace = F.released(advice=documented)
    stored = outcome.stored
    inputs, step7 = RR.inputs_from(stored["units"], stored["templates"], stored["generated_on"])
    draft = inputs["safety_net"]
    sn = RR.safety_net_for_render(draft, edit)
    out = RR.render(dict(inputs, safety_net=sn), step7)
    lines, at = out["part_a"].split("\n"), out["blocks"][RR.UNIT_5B]
    assert lines[at["start_line"]:at["end_line"]] == [AS.label("safety_net")] + sn["part_ab"].split("\n")
    advice = {"edited": edit is not None, "pinned_line": sn["pinned_line"],
              "advice_text": edit if edit is not None else RR.generated_advice(draft)}
    assert (advice["advice_text"] == "") is (not documented) or edit is not None
    assert step_blocks_hold(messages["rules"], out["part_a"], out["blocks"], advice)
    # The control: the same view with its two ranges swapped does not hold.
    swapped = {RR.UNIT_5A: out["blocks"][RR.UNIT_5B], RR.UNIT_5B: out["blocks"][RR.UNIT_5A]}
    assert not step_blocks_hold(messages["rules"], out["part_a"], swapped, advice)


@pytest.mark.parametrize("edit", ["SAFETY NET:", "Rest.\nSAFETY NET:\nDrink.", "MEDICATIONS:", "Rest.\nFOLLOW UP:\nCall."])
def test_advice_that_holds_a_heading_line_is_never_rendered_so_no_view_holds_it(edit):
    """Edited advice with a line that reads as one of PART A's headings is refused by the
    render (the notes-anchored gate could not read the advice field). So the SPA's check
    never meets a second heading line inside 5b's block that the server put there."""
    outcome, _notes, _trace = F.released(advice=True)
    stored = outcome.stored
    inputs, step7 = RR.inputs_from(stored["units"], stored["templates"], stored["generated_on"])
    with pytest.raises(RR.ReviewError) as refused:
        RR.render(dict(inputs, safety_net=RR.safety_net_for_render(inputs["safety_net"], edit)), step7)
    assert refused.value.code == "advice_not_readable"


def test_every_fixture_views_step_blocks_are_as_the_spa_expects(messages):
    views = json.loads(FIXTURES.read_text(encoding="utf-8"))["views"]
    routes = set()
    for name, view in views.items():
        advice = view["units"][RR.UNIT_5B]
        routes.add((advice["edited"], advice["advice_text"] == ""))
        assert step_blocks_hold(messages["rules"], view["units"]["part_a"]["text"],
                                view["units"]["part_a"]["blocks"], advice), name
    assert {(True, False), (False, False), (False, True)} <= routes


# --- the limits the messages quote (W13) ---------------------------------------------------------

def test_the_limits_in_the_messages_are_the_servers_constants(messages):
    limits = messages["limits"]
    assert limits["field_chars"] == RR.MAX_FIELD_CHARS
    assert limits["advice_chars"] == RR.MAX_ADVICE_CHARS
    assert limits["document_chars"] == RR.MAX_DOCUMENT_CHARS


def test_the_character_rules_in_the_messages_are_the_servers_patterns(messages):
    rules = messages["rules"]
    printable = [chr(c) for c in range(32, 127)]
    assert "".join(c for c in printable if RR._FORBIDDEN.search(c)) == rules["forbidden_in_fields_and_advice"]
    assert RR._PLACEHOLDER.search(rules["forbidden_in_documents"])
    assert not RR._PLACEHOLDER.search("{ } [ ]")


@pytest.mark.parametrize("length,refused", [(RR.MAX_FIELD_CHARS, False), (RR.MAX_FIELD_CHARS + 1, True)])
def test_the_field_limit_is_where_the_server_refuses(length, refused):
    generated = RR.generated_5a(F.reconciliation())
    row = dict({f: generated["entries"][0][f] for f in RR.VALUE_FIELDS}, entry_id="reconciliation.0",
               dose="x" * length)
    rows = [row] + [dict({f: e[f] for f in RR.VALUE_FIELDS}, entry_id=e["entry_id"], confirmed=True)
                    for e in generated["entries"][1:]]
    payload = {"discharge_status": "listed", "entries": rows}
    if refused:
        with pytest.raises(RR.ReviewError) as exc:
            RR.apply_5a_edit(generated, payload)
        assert (exc.value.code, exc.value.detail) == ("edit_invalid", {"entry": 0, "field": "dose"})
    else:
        RR.apply_5a_edit(generated, payload)


@pytest.mark.parametrize("length,refused", [(RR.MAX_ADVICE_CHARS, False), (RR.MAX_ADVICE_CHARS + 1, True)])
def test_the_advice_limit_is_where_the_server_refuses(length, refused):
    if refused:
        with pytest.raises(RR.ReviewError):
            RR.clean_advice("x" * length)
    else:
        RR.clean_advice("x" * length)


@pytest.mark.parametrize("length,status", [(50_000, 202), (50_001, 413)])
def test_the_notes_limit_in_the_message_is_where_the_dispatcher_refuses(messages, load_dispatcher, length, status):
    from conftest import http_api_event
    assert messages["limits"]["notes_chars"] == 50_000
    app = load_dispatcher()
    resp = app.lambda_handler(http_api_event(F.USER, body={"notes": "x" * length}), None)
    assert resp["statusCode"] == status
    if status == 413:
        assert json.loads(resp["body"])["error"] == "payload_too_large"


# --- the dispatcher and the status endpoint ------------------------------------------------------

def test_every_refusal_the_dispatcher_can_send_has_a_message(messages):
    tree = _tree(DISPATCHER)
    pairs, codes = error_bodies(tree)
    # _bad_request(...) builds its body away from the response call: it is always a 400.
    pairs |= {(400, "bad_request")}
    assert codes == {c for _s, c in pairs}
    assert by_status_pairs(messages["dispatch"]) == pairs
    assert messages["dispatch"]["fallback"]
    # A 5xx with none of these codes says only what is known: the generation may have started.
    assert "may have started" in messages["dispatch"]["uncertain"]
    assert {c for s, c in pairs if s >= 500} == {"dispatch_failed", "worker_invoke_failed"}
    # Each of the two comes with ONE status. At any other status the code is an answer the SPA
    # cannot read, and gets the uncertain sentence (Codex re-check 2, finding 9: the reading).
    assert {(s, c) for s, c in pairs if s >= 500} == {(500, "dispatch_failed"), (503, "worker_invoke_failed")}


def test_every_refusal_the_status_endpoint_can_send_has_a_message(messages):
    pairs, codes = error_bodies(_tree(STATUS))
    pairs |= {(404, "not_found")}             # NOT_FOUND_BODY, sent by _not_found_response
    assert codes == {c for _s, c in pairs}
    assert by_status_pairs(messages["status"]) == pairs


# --- the wording that was ruled word for word -----------------------------------------------------

def test_no_message_is_empty_or_carries_an_unknown_placeholder(messages):
    known = {"label", "time", "state", "age", "documents", "id", "n", "error_code", "names", "field",
             "block", "found", "role", "lines", "quote", "heading", "text", "line",
             "field_chars", "advice_chars", "document_chars", "notes_chars"}
    composed = 0

    def walk(node, path):
        nonlocal composed
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, path + [k])
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, path + [str(i)])
        elif isinstance(node, str):
            if not node:
                composed += 1
            if path[0] == "rules":
                return
            assert set(re.findall(r"\{(\w*)\}", node)) <= known, path
    walk(messages, [])
    assert composed == 3        # the three messages built from parts (see the test above)
