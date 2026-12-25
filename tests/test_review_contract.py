"""The version check, the review function's half (TI-W10-69, decision 68; ADR-013, "The version check").

The review function and the review screen agree on one whole number for everything between them: what the view, a
request and a refusal hold and mean. The function puts it in every view. It refuses a request that does not carry
exactly it, before it reads the id, a table or the body, and records nothing. The screen's half is
ui-spa/src/review/contract.test.tsx, and tests/test_review_view_fixtures.py holds the number to what it stands for.

Every row that says "nothing was read or recorded" is asked of every kind of call the fake table has.
"""

from __future__ import annotations

import json

import pytest

import review_fixture as F
from conftest import http_api_event
from test_review import (  # noqa: F401  (gate is a fixture)
    GONE, U5A, U5B, confirm_all, finalise, gate, snapshot, through_steps)

REFUSED = {"ok": False, "error": "contract_mismatch"}
LISTS = ("full", "empty")
METHODS = ("GET", "POST")


def seeded(gate, medicines):  # noqa: F811
    """A generation whose medicines list has four entries, or none (the list a newer screen could not tell from
    its own before the first medicine was saved)."""
    if medicines == "full":
        return gate()[0]
    recon = F.reconciliation("none_required")
    recon["reconciliation"] = []
    return gate(recon=recon)[0]


def query(raw, params) -> dict:
    """The two forms API Gateway gives a query in (payload 2.0). With no query the raw string is empty and there
    is no other form."""
    return {"rawQueryString": raw} if params is None else {"rawQueryString": raw, "queryStringParameters": params}


def same(app) -> dict:
    """What the screen of this function's own version sends."""
    return query(f"contract={app.CONTRACT}", {"contract": str(app.CONTRACT)})


def others(n: int) -> dict[str, dict]:
    """Every other form, for the number `n`: another number, more than one, another spelling of the same one, more
    than the number, and the two forms at odds."""
    return {
        "no_number": query("", None),                                       # every screen before the number
        "no_query_fields_at_all": {},
        "lower": query(f"contract={n - 1}", {"contract": str(n - 1)}),
        "higher": query(f"contract={n + 1}", {"contract": str(n + 1)}),
        "longer": query(f"contract={n}0", {"contract": f"{n}0"}),
        "twice_the_same": query(f"contract={n}&contract={n}", {"contract": f"{n},{n}"}),
        "twice_and_different": query(f"contract={n}&contract={n + 1}", {"contract": f"{n},{n + 1}"}),
        "leading_zero": query(f"contract=0{n}", {"contract": f"0{n}"}),
        "decimal": query(f"contract={n}.0", {"contract": f"{n}.0"}),
        "plus_sign": query(f"contract=%2B{n}", {"contract": f"+{n}"}),
        "minus_sign": query(f"contract=-{n}", {"contract": f"-{n}"}),
        "space": query(f"contract={n}%20", {"contract": f"{n} "}),
        "percent_escaped": query("contract=" + "".join(f"%{ord(c):02X}" for c in str(n)), {"contract": str(n)}),
        "another_script": query("contract=%EF%BC%91", {"contract": "\uff11"}),        # a full-width 1: int() reads it
        "empty": query("contract=", {"contract": ""}),
        "name_alone": query("contract", {"contract": ""}),
        "word": query("contract=latest", {"contract": "latest"}),
        "other_case": query(f"Contract={n}", {"Contract": str(n)}),
        "parameter_after": query(f"contract={n}&x=1", {"contract": str(n), "x": "1"}),
        "parameter_before": query(f"x=1&contract={n}", {"x": "1", "contract": str(n)}),
        "trailing_ampersand": query(f"contract={n}&", {"contract": str(n)}),
        "raw_and_parsed_differ": query(f"contract={n}", {"contract": str(n + 1)}),
        "parsed_and_raw_differ": query(f"contract={n + 1}", {"contract": str(n)}),
        "raw_alone": query(f"contract={n}", None),
        "parsed_alone": query("", {"contract": str(n)}),
        "a_number_not_text": query(f"contract={n}", {"contract": n}),
        "a_list": query(f"contract={n}", {"contract": [str(n)]}),
        "null": query(f"contract={n}", {"contract": None}),
        "no_parsed_form": {"rawQueryString": f"contract={n}", "queryStringParameters": None},
    }


OTHERS = sorted(others(1))


def ask(app, method, body=None, *, sent, user=F.USER, job=F.JOB):
    """One request with exactly the query fields `sent`."""
    evt = http_api_event(user, body=body, method=method, path="/generations/{id}/review", path_params={"id": job})
    evt["requestContext"]["requestId"] = "req-contract-01"
    evt.update(sent)
    resp = app.lambda_handler(evt, None)
    return resp["statusCode"], json.loads(resp["body"]), resp


def a_decision(app) -> dict:
    """A decision the function would record: the advice accepted, on the view as it is."""
    status, v, _ = ask(app, "GET", sent=same(app))
    assert status == 200, v
    return {"unit": U5B, "action": "accept", "review_rev": v["review_rev"], "base_sha256": v["units"][U5B]["sha256"]}


def table_calls(fake_ddb) -> dict[str, int]:
    return {name: len(getattr(fake_ddb, name)) for name in
            ("get_calls", "put_calls", "update_calls", "transact_calls", "query_calls")}


@pytest.fixture
def untouched(fake_ddb):
    """A check that, from `start()` on, no table was asked anything and nothing stored has changed."""
    class Untouched:
        def start(self):
            self.items, self.calls = snapshot(fake_ddb), table_calls(fake_ddb)

        def holds(self):
            assert table_calls(fake_ddb) == self.calls and fake_ddb.items == self.items
    return Untouched()


# --- the number in the view -----------------------------------------------------------------------

@pytest.mark.parametrize("medicines", LISTS)
def test_every_view_carries_the_number_on_get_and_on_post(gate, medicines):  # noqa: F811
    app = seeded(gate, medicines)
    assert type(app.CONTRACT) is int and app.CONTRACT >= 1
    status, v, _ = ask(app, "GET", sent=same(app))
    assert status == 200 and v["contract"] == app.CONTRACT and type(v["contract"]) is int
    assert (len(v["units"][U5A]["entries"]) == 0) is (medicines == "empty")
    status, after, _ = ask(app, "POST", a_decision(app), sent=same(app))
    assert status == 201 and after["contract"] == app.CONTRACT and type(after["contract"]) is int
    # and it is no other number of the view: the revision moves, this does not
    assert after["review_rev"] == v["review_rev"] + 1


def test_a_finished_review_carries_it_and_a_refusal_does_not(gate):  # noqa: F811
    """The number is in a view and in nothing else: a refusal says its code, never the function's number."""
    app, _ = gate()
    v = finalise(app)
    assert v["finalised"] is True and v["contract"] == app.CONTRACT
    status, refused, _ = ask(app, "POST", {"unit": "part_a", "action": "reject", "review_rev": v["review_rev"],
                                           "base_sha256": v["units"]["part_a"]["sha256"]}, sent=same(app))
    assert (status, refused) == (409, {"ok": False, "error": "finalised"})


# --- the number in the request ----------------------------------------------------------------------

@pytest.mark.parametrize("medicines", LISTS)
@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("name", OTHERS)
def test_any_other_query_is_refused_before_a_table_is_read(gate, untouched, caplog, name, method, medicines):  # noqa: F811
    app = seeded(gate, medicines)
    body = a_decision(app) if method == "POST" else None
    sent = others(app.CONTRACT)[name]
    untouched.start()
    with caplog.at_level("DEBUG"):
        caplog.clear()
        status, out, resp = ask(app, method, body, sent=sent)
    assert (status, out) == (400, REFUSED)
    assert resp["headers"]["cache-control"] == "no-store"
    untouched.holds()
    # One line, by its fixed code; nothing of what was sent, and no generation is named.
    lines = [json.loads(r.getMessage()) for r in caplog.records]
    assert [(line["event"], line["method"], line["code"]) for line in lines] == [("review_refused", method, "contract_mismatch")]
    assert set(lines[0]) == {"event", "request_id", "method", "code", "latency_ms"}


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("value", [F.SENTINEL_LABEL, "Zyxa%20Quvalim%2001-02-1950", "7770001111"])
def test_what_was_sent_as_the_number_is_never_repeated_in_the_answer_or_the_log(
        gate, untouched, caplog, method, value):  # noqa: F811
    app, _ = gate()
    typed = value.replace("%20", " ")
    forms = [query(f"contract={value}", {"contract": typed}), query(f"{value}=1", {typed: "1"}),
             query(f"contract={app.CONTRACT}&name={value}", {"contract": str(app.CONTRACT), "name": typed})]
    body = a_decision(app) if method == "POST" else None
    untouched.start()
    with caplog.at_level("DEBUG"):
        caplog.clear()
        responses = [ask(app, method, body, sent=sent)[2] for sent in forms]
    assert [r["statusCode"] for r in responses] == [400] * 3
    for text in [r["body"] for r in responses] + [json.dumps(r["headers"]) for r in responses] + [caplog.text]:
        assert value not in text and typed not in text
    assert caplog.text.count("contract_mismatch") == 3                          # the refusals' own lines were read
    untouched.holds()


def test_the_echo_check_above_can_fire_positive_control(gate, caplog, monkeypatch):  # noqa: F811
    """The same request to a function that logs the query and puts it in the refusal: the check must see both."""
    app, _ = gate()
    real = app.Refuse.__init__

    def leaky(self, status, code, detail=None):
        app.logger.info(json.dumps({"event": "query", "sent": F.SENTINEL_LABEL}))
        real(self, status, code, {"sent": F.SENTINEL_LABEL})
    monkeypatch.setattr(app.Refuse, "__init__", leaky)
    with caplog.at_level("DEBUG"):
        resp = ask(app, "GET", sent=query(f"contract={F.SENTINEL_LABEL}", {"contract": F.SENTINEL_LABEL}))[2]
    assert F.SENTINEL_LABEL in resp["body"] and F.SENTINEL_LABEL in caplog.text


# --- the number in the body of a decision (Codex round 1, finding 1; decision 77) ------------------------

NOT_TAKEN = {"ok": False, "error": "bad_request"}
MISSING = object()


def other_numbers(n: int) -> dict:
    """What a body can hold where the whole number `n` should be. To Python `True` and `1.0` equal 1, so the rows
    "true" and "decimal" are what a comparison alone would let in."""
    return {
        "missing": MISSING, "null": None, "true": True, "false": False, "decimal": float(n), "half_more": n + 0.5,
        "text": str(n), "empty_text": "", "word": "latest", "lower": n - 1, "higher": n + 1, "longer": int(f"{n}0"),
        "minus": -n, "enormous": 10 ** 40, "not_a_number": float("nan"), "a_list": [n], "an_object": {"contract": n},
    }


def accepted(app, v, unit, **over) -> dict:
    """The body that accepts `unit` on the view `v`, as this version's screen sends it."""
    return {"unit": unit, "action": "accept", "review_rev": v["review_rev"],
            "base_sha256": v["units"][unit]["sha256"], "contract": app.CONTRACT, **over}


def without(body: dict) -> dict:
    return {k: x for k, x in body.items() if k != "contract"}


@pytest.mark.parametrize("unit", [U5B, "part_a"], ids=["a_step", "a_document"])
@pytest.mark.parametrize("name", sorted(other_numbers(1)))
def test_a_decision_whose_body_does_not_hold_the_number_is_refused(gate, untouched, caplog, name, unit):  # noqa: F811
    """400 `bad_request`, as for any body the function does not take: nothing read, nothing recorded, and one log line
    by its code. The partner, last: the same decision with the number is recorded."""
    app, _ = gate()
    v = through_steps(app)
    right, value = accepted(app, v, unit), other_numbers(app.CONTRACT)[name]
    wrong = without(right) if value is MISSING else dict(right, contract=value)
    untouched.start()
    with caplog.at_level("DEBUG"):
        caplog.clear()
        status, out, resp = ask(app, "POST", wrong, sent=same(app))
    assert (status, out) == (400, NOT_TAKEN)
    assert resp["headers"]["cache-control"] == "no-store"
    untouched.holds()
    lines = [json.loads(r.getMessage()) for r in caplog.records]
    assert [(line["event"], line["method"], line["code"]) for line in lines] == [("review_refused", "POST", "bad_request")]
    assert set(lines[0]) == {"event", "request_id", "method", "code", "latency_ms"}
    status, after, _ = ask(app, "POST", right, sent=same(app))
    assert (status, after.get("review_rev")) == (201, v["review_rev"] + 1)


@pytest.mark.parametrize("value", [F.SENTINEL_LABEL, "Zyxa Quvalim 01-02-1950", 7770001111, [F.SENTINEL_LABEL],
                                   {F.SENTINEL_LABEL: 1}], ids=["a_label", "a_name", "digits", "a_list", "a_key"])
def test_what_a_body_holds_as_its_number_is_never_repeated_in_the_answer_or_the_log(gate, caplog, value):  # noqa: F811
    """(That such a check can fire is the positive control above.)"""
    app, _ = gate()
    body = accepted(app, through_steps(app), "part_a", contract=value)
    typed = next(iter(value)) if isinstance(value, (list, dict)) else str(value)
    with caplog.at_level("DEBUG"):
        caplog.clear()
        status, out, resp = ask(app, "POST", body, sent=same(app))
    assert (status, out) == (400, NOT_TAKEN) and caplog.text.count("bad_request") == 1
    assert typed in json.dumps(body)
    assert typed not in resp["body"] + json.dumps(resp["headers"]) + caplog.text


@pytest.mark.parametrize("name", OTHERS)
def test_the_query_is_asked_before_the_number_in_the_body(gate, untouched, name):  # noqa: F811
    """So a screen at another number is still told that the versions differ, whatever its body holds."""
    app, _ = gate()
    right = accepted(app, through_steps(app), "part_a")
    sent = others(app.CONTRACT)[name]
    untouched.start()
    for value in (app.CONTRACT, app.CONTRACT + 1, app.CONTRACT - 1, True, None):
        assert ask(app, "POST", dict(right, contract=value), sent=sent)[:2] == (400, REFUSED)
    assert ask(app, "POST", without(right), sent=sent)[:2] == (400, REFUSED)
    untouched.holds()


# THE RULE OF EVERY FUNCTION FROM BEFORE THE CHECK, written out: what a decision's body could hold. Such a function
# looks at no query, so this rule alone decides whether it records what this version's screen sends.
HELD_BEFORE = {"unit", "action", "review_rev", "base_sha256", "edit"}


def taken_before(body: dict) -> bool:
    return set(body) <= HELD_BEFORE


ACTIONS = ("accept", "edit", "reject")
KINDS = [(unit, action) for unit in (U5A, U5B, "part_a", "part_b", "part_c") for action in ACTIONS]


def of_kind(app, v, unit, action) -> dict:
    """A decision of that kind on the view `v`, whose two steps are decided, as this version's screen sends it."""
    body = dict(accepted(app, v, unit), action=action)
    if action == "edit":
        body["edit"] = (confirm_all(v) if unit == U5A else {"advice": "Rest at home."} if unit == U5B
                        else {"text": v["units"][unit]["text"] + "\nRest at home.\n"})
    return body


@pytest.mark.parametrize("unit, action", KINDS)
def test_a_function_from_before_the_check_takes_no_decision_that_this_one_records(gate, fake_ddb, unit, action):  # noqa: F811
    app, _ = gate()
    assert set(KINDS) == {(u, a) for u in app.RR.UNITS for a in app.ACTIONS_IN}          # each unit, each action
    v = through_steps(app)
    body, recorded = of_kind(app, v, unit, action), len(F.rev_rows(fake_ddb))
    status, after, _ = ask(app, "POST", body, sent=same(app))
    assert (status, after.get("review_rev")) == (201, v["review_rev"] + 1)
    assert len(F.rev_rows(fake_ddb)) == recorded + 1
    assert not taken_before(body)
    assert taken_before(without(body))          # the partner: the number is what it refuses, and nothing else


@pytest.mark.parametrize("last", ACTIONS)
def test_nor_the_last_decision_of_a_review(gate, last):  # noqa: F811
    """The decision that would let the documents be copied, downloaded and printed."""
    app, _ = gate()
    v = through_steps(app)
    for doc in ("part_a", "part_b"):
        status, v, _ = ask(app, "POST", of_kind(app, v, doc, "accept"), sent=same(app))
        assert status == 201, v
    body = of_kind(app, v, "part_c", last)
    assert v["finalised"] is False and not taken_before(body) and taken_before(without(body))
    status, v, _ = ask(app, "POST", body, sent=same(app))
    assert status == 201 and v["finalised"] is True


# --- where the check stands (the function's own PRECEDENCE) --------------------------------------------

def test_the_sign_in_is_asked_first(gate, untouched):  # noqa: F811
    app, _ = gate()
    untouched.start()
    for method in METHODS:
        for sent in (others(app.CONTRACT)["no_number"], others(app.CONTRACT)["higher"], same(app)):
            assert ask(app, method, sent=sent, user="")[:2] == (401, {"ok": False, "error": "unauthenticated"})
    untouched.holds()


IDS = {"own": F.JOB, "unknown": "01HZZZBBBBBBBBBBBBBBBBBBBB", "malformed": "not-a-ulid", "empty": "",
       "path_tricks": "../../" + F.SENTINEL_LABEL, "final_newline": F.JOB + "\n", "not_text": 7, "none": None}


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("name", ["no_number", "lower", "higher"])
def test_the_number_is_asked_before_the_id_so_the_answer_says_nothing_about_any_generation(
        gate, untouched, caplog, name, method):  # noqa: F811
    """A malformed id, an unknown one, another user's and the caller's own: the same bytes."""
    app, _ = gate()
    body = a_decision(app) if method == "POST" else None
    sent = others(app.CONTRACT)[name]
    untouched.start()
    with caplog.at_level("DEBUG"):
        caplog.clear()
        answers = [ask(app, method, body, sent=sent, job=job)[2] for job in IDS.values()]
        answers.append(ask(app, method, body, sent=sent, user=F.OTHER_USER)[2])
        no_id = http_api_event(F.USER, body=body, method=method, path="/generations/{id}/review", path_params=None)
        answers.append(app.lambda_handler(dict(no_id, **sent), None))
    assert all(a == answers[0] for a in answers) and json.loads(answers[0]["body"]) == REFUSED
    assert answers[0]["statusCode"] == 400
    assert F.JOB not in caplog.text and F.SENTINEL_LABEL not in caplog.text
    untouched.holds()


@pytest.mark.parametrize("method", METHODS)
def test_with_the_right_number_an_id_gets_the_answer_it_had(gate, method):  # noqa: F811
    app, _ = gate()
    body = a_decision(app) if method == "POST" else None
    for name, job in IDS.items():
        status, out, _ = ask(app, method, body, sent=same(app), job=job)
        if name == "own":
            assert status == (201 if method == "POST" else 200)
        else:
            assert (name, status, out) == (name, 404, GONE)
    assert ask(app, method, body, sent=same(app), user=F.OTHER_USER)[:2] == (404, GONE)


def test_the_number_is_asked_before_the_method_and_before_the_body(gate, untouched):  # noqa: F811
    app, _ = gate()
    wrong, right = others(app.CONTRACT)["higher"], same(app)
    bodies = {"not_json": "{not json", "not_an_object": "[1, 2]", "empty": "", "a_field_missing": '{"unit": "part_a"}',
              "an_extra_key": '{"attested": true}', "the_number_alone": '{"contract": 1}', "cannot_be_encoded": "\ud800",
              "too_large": '{"unit":"' + "x" * 200_001 + '"}'}
    untouched.start()
    for method in ("PUT", "DELETE", F.SENTINEL_LABEL):
        assert ask(app, method, sent=wrong)[:2] == (400, REFUSED)
        assert ask(app, method, sent=right)[:2] == (405, {"ok": False, "error": "method_not_allowed"})
    for name, body in bodies.items():
        assert (name, *ask(app, "POST", body, sent=wrong)[:2]) == (name, 400, REFUSED)
        with_the_number = (413, "payload_too_large") if name == "too_large" else (400, "bad_request")
        status, out, _ = ask(app, "POST", body, sent=right)
        assert (name, status, out["error"]) == (name, *with_the_number)
    untouched.holds()


@pytest.mark.parametrize("method", METHODS)
def test_the_number_is_asked_before_the_generation_is_read_whatever_state_it_is_in(
        gate, fake_ddb, untouched, method):  # noqa: F811
    """A finished review, and one whose documents have expired: the wrong number gets this refusal, the right one
    the answer each had."""
    app, _ = gate()
    v = finalise(app)
    body = ({"unit": "part_a", "action": "reject", "review_rev": v["review_rev"],
             "base_sha256": v["units"]["part_a"]["sha256"]} if method == "POST" else None)
    for expired in (False, True):
        if expired:
            F.res_row(fake_ddb)["ttl"] = {"N": "1"}
        untouched.start()
        assert ask(app, method, body, sent=others(app.CONTRACT)["lower"])[:2] == (400, REFUSED)
        untouched.holds()
        status, out, _ = ask(app, method, body, sent=same(app))
        assert status == (410 if expired else 409 if method == "POST" else 200)
        assert out.get("error") == ("outputs_unavailable" if expired else "finalised" if method == "POST" else None)


# --- mixed versions: the number changes between the GET and the POST -------------------------------------

@pytest.mark.parametrize("medicines", LISTS)
@pytest.mark.parametrize("deployed", [+1, -1])
def test_a_number_that_changes_between_the_get_and_the_post_records_nothing(
        gate, fake_ddb, monkeypatch, medicines, deployed):  # noqa: F811
    """A review is open, and the function is deployed at a newer number, or back at an older one."""
    app = seeded(gate, medicines)
    screen = same(app)
    status, v, _ = ask(app, "GET", sent=screen)
    assert status == 200 and v["review_rev"] == 0
    edit = confirm_all(v)
    decisions = [
        {"unit": U5A, "action": "edit", "edit": edit}, {"unit": U5A, "action": "reject"},
        {"unit": U5B, "action": "accept"}, {"unit": U5B, "action": "edit", "edit": {"advice": "Rest at home."}},
        {"unit": "part_a", "action": "accept"}, {"unit": "part_c", "action": "reject"}]
    before, calls = snapshot(fake_ddb), table_calls(fake_ddb)
    monkeypatch.setattr(app, "CONTRACT", app.CONTRACT + deployed)
    for d in decisions:
        body = dict(d, review_rev=v["review_rev"], base_sha256=v["units"][d["unit"]]["sha256"])
        assert ask(app, "POST", body, sent=screen)[:2] == (400, REFUSED), d
    assert ask(app, "GET", sent=screen)[:2] == (400, REFUSED)                     # "Try again" finds nothing either
    assert fake_ddb.items == before and table_calls(fake_ddb) == calls and F.rev_rows(fake_ddb) == {}
    # The screen of the deployed function opens the same review, at the revision it was left at.
    status, reopened, _ = ask(app, "GET", sent=same(app))
    assert status == 200 and (reopened["review_rev"], reopened["contract"]) == (0, app.CONTRACT)
    assert dict(reopened, contract=None) == dict(v, contract=None)


@pytest.mark.parametrize("deployed", [+1, -1])
def test_what_was_recorded_before_the_number_changed_is_kept(gate, fake_ddb, monkeypatch, deployed):  # noqa: F811
    app, _ = gate()
    screen = same(app)
    v = through_steps(app)
    recorded = snapshot(fake_ddb)
    assert v["review_rev"] == 2 and len(F.rev_rows(fake_ddb)) == 2
    monkeypatch.setattr(app, "CONTRACT", app.CONTRACT + deployed)
    body = {"unit": "part_a", "action": "accept", "review_rev": 2, "base_sha256": v["units"]["part_a"]["sha256"]}
    assert ask(app, "POST", body, sent=screen)[:2] == (400, REFUSED)
    assert fake_ddb.items == recorded
    status, reopened, _ = ask(app, "GET", sent=same(app))
    assert status == 200 and dict(reopened, contract=None) == dict(v, contract=None)
    status, after, _ = ask(app, "POST", body, sent=same(app))
    assert status == 201 and after["review_rev"] == 3


# --- the refusal itself never changes ---------------------------------------------------------------------

def test_the_refusal_is_the_same_whatever_the_number(gate, monkeypatch):  # noqa: F811
    """A screen of ANY version must recognise it, so it is the one thing between the two sides that no number may
    change: the status, the code, and no other key (ADR-013, "The version check"). Raising the number is never a
    reason to edit this test."""
    app, _ = gate()
    for n in (app.CONTRACT, 2, 7, 10, 120):
        monkeypatch.setattr(app, "CONTRACT", n)
        for name, sent in others(n).items():
            status, body, resp = ask(app, "GET", sent=sent)
            assert (n, name, status, resp["body"]) == (n, name, 400, '{"ok": false, "error": "contract_mismatch"}')
        assert ask(app, "GET", sent=same(app))[0] == 200, n


def test_the_number_reads_as_no_other_number_of_the_review(gate, fake_ddb):  # noqa: F811
    """It is not the review's revision, the stored state's version or the audit record's schema version: none of
    those rows holds it, and the view gives it a name of its own."""
    app, _ = gate()
    v = through_steps(app)
    stored = json.loads(F.res_row(fake_ddb)["review_json"]["S"])
    assert "contract" not in stored and "contract" not in F.res_row(fake_ddb) and "contract" not in F.gen_row(fake_ddb)
    assert all("contract" not in row and "rev_contract" not in row for row in F.rev_rows(fake_ddb).values())
    assert [k for k in v if "contract" in k or "version" in k] == ["contract"]
