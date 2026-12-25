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
    # A name is one template, filled with the opening words of the block's own first line (W10 PR B2, ruling
    # 1 of 14 Dec 2026). There is nothing to search the document for, and so no list of labels to find.
    for per_doc in names.values():
        for template in per_doc.values():
            assert isinstance(template, str) and template.count("{found}") == 1


def test_each_blocks_name_is_what_its_own_first_line_in_the_fixture_document_opens_with(messages):
    """T11, since W10 PR B2: a name cannot drift from the document. For every required block of every
    document in every fixture view, the line its range starts on is that block's first line, and the name
    quotes its opening words. (The names to the letter, and the rule that cuts a line, are in
    tests/test_review_blocks.py and blocks.test.tsx.)"""
    from test_review_blocks import opening
    views = json.loads(FIXTURES.read_text(encoding="utf-8"))["views"]
    first = {}
    for n in json.loads(FIXTURES.read_text(encoding="utf-8"))["block_names"]:
        first.setdefault((n["doc"], n["block"]), {})[n["first_line"]] = n["name"]
    seen = set()
    for name, view in views.items():
        for doc in RR.DOCS:
            lines = view["units"][doc]["text"].split("\n")
            for r in view["units"][doc]["required_blocks"]:
                line = lines[r["start_line"]]
                assert line in first[(doc, r["block"])], (name, doc, r)
                named = messages["blocks"]["names"][r["block"]][doc].replace("{found}", opening(line))
                assert named == first[(doc, r["block"])][line] and line.startswith(opening(line)), (name, doc, r)
                seen.add((doc, r["block"]))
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
    # PART B opens in free text. 8a never prints an OPENING: heading.
    expected = {h: AS.label(h) for h in dict.fromkeys(A_HEADINGS + B_HEADINGS)}
    expected["opening"] = "Opening paragraph of the GP letter"
    assert heads["ab"] == expected
    assert heads["c"] == {key: list(dict.fromkeys(RN.HEADINGS[a][key] for a in RN.AUDIENCES))
                          for key in RN.ORDER}


# --- the medicines editor's words ---------------------------------------------------------------

def test_marks_failsafe_reasons_checks_statuses_and_tags_are_the_servers_sets(messages):
    med = messages["medicines"]
    # W10 PR B (R2): the review's own mark, for an entry that could not have been typed.
    assert set(med["marks"]) == {RR.MARK_CONFLICT, RR.MARK_INFERRED, RR.MARK_UNVERIFIED, RR.MARK_NOT_TYPABLE}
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


def test_the_version_number_is_the_same_in_its_two_homes(messages, load_review):
    """One whole number for everything the two sides agree on: what the view, a request and a refusal hold and mean
    (TI-W10-69, decision 68). The function's home is CONTRACT, the screen's is `rules.contract`."""
    screens, functions = messages["rules"]["contract"], load_review().CONTRACT
    assert type(screens) is int and type(functions) is int
    assert screens == functions >= 1


VIEW_VERSION = ("These drafts cannot be shown, because this screen and the server are at different versions. Reload the "
                "page and start a new generation, or write the documents by hand.")


def test_the_two_refusals_of_a_version_are_the_one_sentence_the_screen_had(messages):
    """The function refuses a request, or the screen a view it has read: one sentence, word for word, and no "Try again"
    (`closed`). It is the sentence the screen had for a view it cannot use; none was written for this."""
    assert messages["screen"]["view_version"] == VIEW_VERSION
    assert messages["review"]["by_status"]["400"]["contract_mismatch"] == {"text": VIEW_VERSION, "after": "closed"}


def test_the_view_has_the_fields_the_spa_requires_of_it():
    """validate.ts refuses a view without these. They are read from a real view (the fixtures
    are built from the review function), so a renamed field fails here, not in a browser."""
    views = json.loads(FIXTURES.read_text(encoding="utf-8"))["views"]
    for name, view in views.items():
        assert {"contract", "job_id", "review_rev", "finalised", "documents_open", "expires_at", "units", "warnings"} <= set(view)
        for doc in RR.DOCS:
            unit = view["units"][doc]
            assert {"sha256", "state", "text", "final_text", "can_release", "required_blocks"} <= set(unit), (name, doc)
            # W10 PR B2: each block with its line range in `text`.
            assert unit["required_blocks"] and all(set(b) == {"block", "start_line", "end_line"} for b in unit["required_blocks"])
        assert set(view["units"]["part_a"]["blocks"]) == set(RR.STEP_UNITS)
        assert isinstance(view["units"]["part_c"]["banner"], str)
        meds = view["units"][RR.UNIT_5A]
        for entry in meds["entries"]:
            assert {"entry_id", "tag", "marks", "clinician", "cites", "cites_omitted", "failsafe_reasons", "checks",
                    "not_typable_fields", "draft_drug"} <= set(entry)
            # Codex re-check 4 on PR #34: the draft's own name, there exactly for an entry the draft wrote.
            assert isinstance(entry["draft_drug"], str) is (entry["entry_id"] is not None) is (entry["draft_drug"] is not None)
            assert all(set(c) == {"role", "lines", "quote", "quote_state"} for c in entry["cites"])
            assert all(c["quote_state"] in ("shown", "did_not_match", "not_kept") for c in entry["cites"])
            assert all((c["quote_state"] == "shown") is isinstance(c["quote"], str) for c in entry["cites"])
            assert type(entry["cites_omitted"]) is int and entry["cites_omitted"] >= 0
            # W10 PR B: field names only, the server's own; and there exactly with the mark.
            assert set(entry["not_typable_fields"]) <= set(RR.TEXT_FIELDS)
            assert bool(entry["not_typable_fields"]) is (RR.MARK_NOT_TYPABLE in entry["marks"])
        assert {"advice_text", "pinned_line", "edited", "can_confirm"} <= set(view["units"][RR.UNIT_5B])
        assert type(view["units"][RR.UNIT_5B]["edited"]) is bool and type(view["units"][RR.UNIT_5B]["can_confirm"]) is bool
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
    assert limits["medicine_entries"] == RR.MAX_ENTRIES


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
             "field_chars", "advice_chars", "document_chars", "notes_chars", "medicine_entries",
             "fields", "held", "them",          # W10 PR B: S1's {fields}; S3 (c)'s {held} and {them}
             "name",                            # Codex round 1 on PR #25: "{name} (entry {n})"
             "before", "after",                 # W10 PR B2: S9's two neighbours
             "units",                           # decision 45 (PR #34): H5's units to decide again
             "drug"}                            # decision 63 (PR #34): H7's medicine, as the draft named it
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


# --- W10 PR B: the sentences ruled on 13 Dec 2026, word for word ------------------------------------
# Shina (author/CSO) ruled each of these before any code. S1 and S6 are the widened texts of the
# rulings on the plan (stop items 1, 2 and 7: "another hidden character").

S1 = ("This entry cannot be confirmed as written. Something in it could not have been typed here: square brackets, "
      "braces, a tab, a line break or another hidden character, more than {field_chars} characters in one box, or "
      "wording this system adds to flag something for you (such as \"source not verified — check the notes\"). "
      "Found in: {fields}.")
S2 = "This entry is marked. Check it against the notes, then change it or remove it."
S3A = "1 entry is still marked: {names}. It cannot be confirmed as written: change or remove it."
S3B = "{n} entries are still marked: {names}. They cannot be confirmed as written: change or remove each one."
S3C = ("{n} entries are still marked: {names}. Confirm, change or remove each one. {held} cannot be confirmed as "
       "written: change or remove {them}.")
S4 = ("{field} in entry {n} cannot be saved. It must be {field_chars} characters or fewer, on one line, with no tabs, "
      "square brackets or braces, none of the wording this system adds to flag something for you, and no character "
      "that cannot be sent (usually from copying and pasting). The drug name cannot be empty.")
S4_HINT = ("Up to {field_chars} characters in each box. No tabs, square brackets or braces, and none of the wording "
           "this system adds to flag something for you.")
S5 = ("The advice cannot be saved. It must be {advice_chars} characters or fewer, with no tabs, square brackets or "
      "braces, none of the wording this system adds to flag something for you, and no character that cannot be sent "
      "(usually from copying and pasting).")
S5_HINT = ("Up to {advice_chars} characters. No tabs, square brackets or braces, and none of the wording this system "
           "adds to flag something for you. No line may look like a heading: words in capitals followed by a colon or "
           "standing alone on a line, or a line that starts \"Safety net\" or \"Patient advice\".")
S6 = ("This advice cannot be confirmed as written. Something in it could not have been typed here: square brackets, "
      "braces, a tab or another hidden character, more than {advice_chars} characters, or wording this system adds "
      "to flag something for you. Change it with Edit advice, or reject it.")
S7 = ("The patient version still has a note meant for you: square brackets, or wording this system adds to flag "
      "something for you. The patient version cannot contain either. Remove each one from the text. If one is in "
      "the medicines or the advice, change the medicines list or the safety-net advice instead.")
S8 = ("The document cannot be saved. Enter 1 to {document_chars} characters. Remove double braces and hidden "
      "direction marks, including any from the draft. Retype any text that cannot be sent.")


def test_the_sentences_ruled_on_13_dec_2026_are_in_the_file_word_for_word(messages):
    med, review, advice = messages["medicines"], messages["review"], messages["advice"]
    assert med["marks"][RR.MARK_NOT_TYPABLE] == S1
    assert med["marked_entry_not_typable"] == S2
    assert review["marks_unresolved_not_typable"] == {"one": S3A, "all": S3B, "some": S3C,
                                                      "them": {"one": "it", "many": "them"}}
    assert review["edit_invalid"]["entry_field"] == S4 and med["hint_fields"] == S4_HINT
    assert review["edit_invalid"]["advice"] == S5 and advice["hint"] == S5_HINT
    assert advice["cannot_confirm"] == S6
    assert review["by_status"]["409"]["advice_not_typable"] == {"text": S6, "after": "stay"}
    assert review["by_status"]["422"]["clinician_note_in_part_c"] == {"text": S7, "after": "stay"}
    assert review["edit_invalid"]["text"] == S8
    assert "13 Dec" in messages["_about"]


def test_h7_is_in_the_file_word_for_word(messages):
    """Ruled on 22 Dec 2026 (decision 63, after Codex re-check 4 on PR #34)."""
    assert messages["medicines"]["drafted_as"] == (
        "The draft wrote this entry for {drug}. Any warning or citation from the draft below is about {drug}.")


def test_the_sentences_that_were_not_ruled_again_are_as_they_were(messages):
    """S2 replaces `marked_entry` only on an entry with the new mark, and S3 is unchanged when no
    named entry has it: the earlier sentences stay in the file, to the letter."""
    assert messages["medicines"]["marked_entry"] == (
        "This entry is marked. Check it against the notes, then confirm, change or remove it.")
    assert messages["review"]["marks_unresolved_one"] == "1 entry is still marked: {names}. Confirm, change or remove it."
    assert messages["review"]["by_status"]["409"]["marks_unresolved"] == {
        "text": "{n} entries are still marked: {names}. Confirm, change or remove each one.", "after": "stay"}


def test_what_s1_s4_s5_s6_and_s8_say_cannot_be_typed_is_what_the_server_refuses():
    """Each sentence lists reasons. Every reason it lists is one the one function gives, and every
    fault the function can give is covered by a reason in each sentence that answers it."""
    assert RR.FAULTS == ("not_text", "too_long", "tab", "line_break", "other_control", "bracket_or_brace",
                         "flag_wording", "not_encodable")
    said_by = {      # the fault -> the words of the sentence that cover it
        "too_long": ("more than {field_chars} characters", "more than {advice_chars} characters"),
        "tab": ("a tab", "a tab"),
        "line_break": ("a line break", None),                     # the advice may hold line breaks
        "other_control": ("another hidden character", "another hidden character"),
        "bracket_or_brace": ("square brackets, braces", "square brackets, braces"),
        "flag_wording": ("wording this system adds to flag something for you",) * 2,
    }
    for fault, (in_s1, in_s6) in said_by.items():
        assert in_s1 in S1, fault
        assert in_s6 is None or in_s6 in S6, fault
    # A value that is not text, or that UTF-8 cannot encode, never reaches S1 or S6: the stored unit
    # that holds one closes the review (not_reviewable; tests/test_review_values.py).
    assert set(RR.FAULTS) - set(said_by) == {"not_text", "not_encodable"}
    for words in ("characters or fewer", "on one line", "no tabs", "square brackets or braces",
                  "none of the wording this system adds to flag something for you", "no character that cannot be sent"):
        assert words in S4, words
    for words in ("characters or fewer", "no tabs", "square brackets or braces",
                  "none of the wording this system adds to flag something for you", "no character that cannot be sent"):
        assert words in S5, words


def test_a_refusal_that_lists_entries_names_each_one_with_its_number(messages):
    """Codex round 1 on PR #25, P1 3; wording ruled by Shina (author/CSO), 13 Dec 2026, about 17:30.
    Two entries can read the same in a sentence; the number is the one in the entry's heading.
    Every sentence that lists entries takes its names through {names} or {held}, and the server
    gives them as indices only (review_render: "Indices only")."""
    assert messages["medicines"]["entry_named"] == "{name} (entry {n})"
    assert messages["medicines"]["entry"] == "Entry {n}"                     # where the name is empty
    listing = [messages["review"]["marks_unresolved_one"], messages["review"]["by_status"]["409"]["marks_unresolved"]["text"],
               messages["review"]["reasons"][RR.REASON_ACTIVE]]
    listing += [messages["review"]["marks_unresolved_not_typable"][k] for k in ("one", "all", "some")]
    assert all("{names}" in text for text in listing)
    assert "{held}" in messages["review"]["marks_unresolved_not_typable"]["some"]
    assert "{names}" not in messages["review"]["reasons"][RR.REASON_EMPTY]

    def holding(node):
        if isinstance(node, dict):
            return [t for v in node.values() for t in holding(v)]
        return [node] if isinstance(node, str) and ("{names}" in node or "{held}" in node) else []
    assert sorted(holding(messages)) == sorted(listing)                     # and no other sentence lists entries


# --- W10 PR B2: S9 and S10, ruled on 13 Dec 2026, word for word -----------------------------------------

S9 = {
    "between": ("The {block} is not where it was in the draft, between the {before} and the {after}. Put it back there, "
                "or press \"Start this edit again\"."),
    "first": "The {block} is not where it was in the draft, before the {after}. Put it back there, or press \"Start this edit again\".",
    "last": "The {block} is not where it was in the draft, after the {before}. Put it back there, or press \"Start this edit again\".",
}
S10 = "The {block} must be followed by a blank line. Leave one straight after it, before any other text."


def test_s9_and_s10_are_in_the_file_word_for_word_under_the_reasons_the_server_gives(messages):
    blocks = messages["blocks"]
    assert blocks["out_of_order"] == S9 and blocks["no_blank_line_after"] == S10
    assert (RR.REASON_OUT_OF_ORDER, RR.REASON_NO_BLANK_LINE) == ("out_of_order", "no_blank_line_after")
    # every other refusal of a block keeps the sentence it had, with its way through
    assert blocks["frame"] == "The {block} is missing or changed. Put it back exactly as it was, or press \"Start this edit again\"."
    assert set(blocks) == {"frame", "out_of_order", "no_blank_line_after", "list_item", "names", "ways"}
    about = messages["_about"]
    assert "S9 and S10" in about and "13 Dec" in about and "14 Dec" in about


def test_no_clinician_facing_text_of_the_blocks_changed_but_the_held_back_pointers_name(messages):
    """Ruling 1 of 14 Dec 2026. The names' templates, the list item and every way through, against the table
    and the file of 8730776; the two "Held back" templates are the one change."""
    import build_review_views as V
    changed = {}
    for block, docs in V.NAMES_AT_8730776.items():
        for doc, (_find, name) in docs.items():
            if messages["blocks"]["names"][block][doc] != name:
                changed[(block, doc)] = messages["blocks"]["names"][block][doc]
    held = "\"{found}\" heading with the \"Held back\" line under it"
    assert changed == {("held_back", "part_a"): held, ("held_back", "part_b"): held}
    assert messages["blocks"]["list_item"] == "the {block}"
    from_notes = "It comes from the notes and cannot be changed here. If it is wrong, reject this document and write it by hand."
    in_record = "It is completed in the patient record, not here."
    assert messages["blocks"]["ways"] == {
        "medications": "To change a medicine, use the medicines list.", "safety_net": "To change the advice, use the safety-net advice.",
        "pinned_line": "This line is fixed. It cannot be changed or removed.",
        "contradictions": "The notes still disagree, so the block stays. Write your conclusion in the text.",
        "resuscitation_status": from_notes, "held_back": from_notes, "language_line": from_notes, "translation_header": from_notes,
        "identifiers_line": in_record, "re_line": in_record, "sign_off": in_record}
