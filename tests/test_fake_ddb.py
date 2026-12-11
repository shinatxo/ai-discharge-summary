"""tests/conftest.py's FakeDynamoDB must refuse what DynamoDB would refuse (W10; Codex round 1
on PR #21, finding 9). CLASS: a write the real service rejects, accepted by the fake — so a test
passes on a request that could never land. Members covered here, for a transaction Update and
for a plain update_item: an unknown value placeholder; an unknown name alias; a value or a name
supplied and not used; an expression that is not SET clauses; an attribute set twice; and, for a
transaction, an unsupported condition term, an unknown Put condition, two operations on one item
and an operation kind the fake does not know. In every case NOTHING is applied."""

from __future__ import annotations

import copy

import pytest

T = "a-table"
KEY = {"PK": {"S": "USER#u"}, "SK": {"S": "GEN#j"}}
OTHER = {"PK": {"S": "USER#u"}, "SK": {"S": "REV#j"}}


def seeded(fake_ddb):
    fake_ddb.items[(T, "USER#u", "GEN#j")] = dict(KEY, status={"S": "pending"})
    return copy.deepcopy(fake_ddb.items)


def good(**over):
    op = {"TableName": T, "Key": OTHER, "UpdateExpression": "SET a = :a",
          "ExpressionAttributeValues": {":a": {"S": "1"}}, "ConditionExpression": "attribute_not_exists(PK)"}
    op.update(over)
    return op


BAD_UPDATES = {
    "unknown_value_placeholder": dict(UpdateExpression="SET a = :a, b = :missing"),
    "unknown_name_alias": dict(UpdateExpression="SET #x = :a"),
    "unused_value": dict(ExpressionAttributeValues={":a": {"S": "1"}, ":spare": {"S": "2"}}),
    "unused_name": dict(ExpressionAttributeNames={"#n": "a"}),
    "not_a_set_expression": dict(UpdateExpression="REMOVE a"),
    "set_and_remove": dict(UpdateExpression="SET a = :a REMOVE b"),
    "a_literal_not_a_placeholder": dict(UpdateExpression="SET a = 1"),
    "attribute_set_twice": dict(UpdateExpression="SET a = :a, a = :a"),
    "aliased_attribute_set_twice": dict(UpdateExpression="SET a = :a, #n = :a",
                                        ExpressionAttributeNames={"#n": "a"}),
    "empty_expression": dict(UpdateExpression=""),
}
BAD_CONDITIONS = {
    "unsupported_term": dict(ConditionExpression="attribute_exists(PK) AND size(a) > :a"),
    "comparison_other_than_equals": dict(ConditionExpression="a > :a"),
    "condition_placeholder_unknown": dict(ConditionExpression="a = :missing"),
    "condition_alias_unknown": dict(ConditionExpression="attribute_exists(#x)"),
    "an_or": dict(ConditionExpression="attribute_exists(PK) OR a = :a"),
}


@pytest.mark.parametrize("name", sorted(BAD_UPDATES) + sorted(BAD_CONDITIONS))
def test_a_transaction_with_one_invalid_update_raises_and_applies_nothing(fake_ddb, name):
    """The valid first operation must not land either: validation comes before everything."""
    before = seeded(fake_ddb)
    first = good(Key=KEY, ConditionExpression="attribute_exists(PK)")
    bad = good(**{**BAD_UPDATES, **BAD_CONDITIONS}[name])
    for ops in ([{"Update": first}, {"Update": bad}], [{"Update": bad}, {"Update": first}]):
        with pytest.raises(AssertionError, match="FakeDynamoDB"):
            fake_ddb.transact_write_items(TransactItems=ops)
        assert fake_ddb.items == before


@pytest.mark.parametrize("name", sorted(BAD_UPDATES))
def test_a_plain_update_item_with_an_invalid_assignment_raises_and_applies_nothing(fake_ddb, name):
    before = seeded(fake_ddb)
    kw = dict(TableName=T, Key=KEY, UpdateExpression="SET a = :a",
              ExpressionAttributeValues={":a": {"S": "1"}})
    kw.update(BAD_UPDATES[name])
    with pytest.raises(AssertionError, match="FakeDynamoDB"):
        fake_ddb.update_item(**kw)
    assert fake_ddb.items == before


def test_a_transaction_refuses_two_operations_on_one_item_and_unknown_shapes(fake_ddb):
    before = seeded(fake_ddb)
    put = {"TableName": T, "Item": dict(OTHER, a={"S": "1"}),
           "ConditionExpression": "attribute_not_exists(PK) AND attribute_not_exists(SK)"}
    cases = [
        [{"Update": good()}, {"Update": good()}],                                   # the same item twice
        [{"Put": put}, {"Update": good()}],                                         # ... by a Put and an Update
        [{"Update": good(Key=KEY, ConditionExpression=None)}, {"Delete": {"TableName": T, "Key": OTHER}}],
        [{"Update": good(Key=KEY, ConditionExpression=None)}, {"Put": dict(put, ConditionExpression="a = :a")}],
        [{"Update": good(Key=KEY, ConditionExpression=None), "Put": put}],          # two kinds in one entry
    ]
    for ops in cases:
        with pytest.raises(AssertionError, match="FakeDynamoDB"):
            fake_ddb.transact_write_items(TransactItems=ops)
        assert fake_ddb.items == before


def test_valid_writes_still_land_and_a_failed_condition_still_cancels_everything(fake_ddb):
    seeded(fake_ddb)
    ok = [{"Update": good()},
          {"Update": {"TableName": T, "Key": KEY, "UpdateExpression": "SET #st = :done, n = :n",
                      "ExpressionAttributeNames": {"#st": "status"},
                      "ExpressionAttributeValues": {":done": {"S": "complete"}, ":n": {"N": "1"},
                                                    ":was": {"S": "pending"}},
                      "ConditionExpression": "attribute_exists(PK) AND #st = :was"}}]
    fake_ddb.transact_write_items(TransactItems=ok)
    assert fake_ddb.items[(T, "USER#u", "REV#j")]["a"] == {"S": "1"}                # created by the upsert
    assert fake_ddb.items[(T, "USER#u", "GEN#j")]["status"] == {"S": "complete"}
    after = copy.deepcopy(fake_ddb.items)
    with pytest.raises(Exception) as cancelled:                                    # both conditions now fail
        fake_ddb.transact_write_items(TransactItems=ok)
    assert [r["Code"] for r in cancelled.value.response["CancellationReasons"]] == [
        "ConditionalCheckFailed", "ConditionalCheckFailed"]
    assert fake_ddb.items == after
    fake_ddb.update_item(TableName=T, Key=KEY, UpdateExpression="SET #st = :s",
                         ExpressionAttributeNames={"#st": "status"},
                         ExpressionAttributeValues={":s": {"S": "failed"}, ":pending": {"S": "complete"}},
                         ConditionExpression="#st = :pending")
    assert fake_ddb.items[(T, "USER#u", "GEN#j")]["status"] == {"S": "failed"}


# --- W10 follow-ups, PR A (11 Dec 2026): Codex re-check 1 on PR #21, the P3 on the plain update ---
# CLASS: a condition the real service would reject or would find false, passed by the fake. A
# plain update_item and a transaction Update validate and evaluate a condition through ONE path.

@pytest.mark.parametrize("name", sorted(BAD_CONDITIONS))
def test_a_plain_update_item_with_an_invalid_condition_raises_and_applies_nothing(fake_ddb, name):
    before = seeded(fake_ddb)
    kw = dict(TableName=T, Key=KEY, UpdateExpression="SET a = :a",
              ExpressionAttributeValues={":a": {"S": "1"}})
    kw.update(BAD_CONDITIONS[name])
    with pytest.raises(AssertionError, match="FakeDynamoDB"):
        fake_ddb.update_item(**kw)
    assert fake_ddb.items == before


CONDITIONS = {        # name -> (the condition, its names, the extra value it reads, does it hold on the seeded item)
    "exists_and_it_does": ("attribute_exists(PK)", None, None, True),
    "exists_and_it_does_not": ("attribute_exists(nope)", None, None, False),
    "not_exists_and_it_does_not": ("attribute_not_exists(nope)", None, None, True),
    "not_exists_and_it_does": ("attribute_not_exists(PK)", None, None, False),
    "equal_and_it_is": ("#st = :was", {"#st": "status"}, {":was": {"S": "pending"}}, True),
    "equal_and_it_is_not": ("#st = :was", {"#st": "status"}, {":was": {"S": "complete"}}, False),
    "equal_on_a_missing_attribute": ("nope = :was", None, {":was": {"S": "pending"}}, False),
    "equal_but_another_type": ("#st = :was", {"#st": "status"}, {":was": {"N": "1"}}, False),
    "both_hold": ("attribute_exists(PK) AND #st = :was", {"#st": "status"}, {":was": {"S": "pending"}}, True),
    "the_second_fails": ("attribute_exists(PK) AND #st = :was", {"#st": "status"}, {":was": {"S": "x"}}, False),
    "the_first_fails": ("attribute_not_exists(#st) AND attribute_exists(PK)", {"#st": "status"}, None, False),
    "no_condition": (None, None, None, True),
}


@pytest.mark.parametrize("name", sorted(CONDITIONS))
@pytest.mark.parametrize("entry", ["update_item", "transact_write_items"])
def test_a_condition_is_evaluated_the_same_way_by_both_entry_points(fake_ddb, name, entry):
    condition, names, extra, holds = CONDITIONS[name]
    before = seeded(fake_ddb)
    op = {"TableName": T, "Key": KEY, "UpdateExpression": "SET a = :a",
          "ExpressionAttributeValues": {":a": {"S": "1"}, **(extra or {})}}
    if condition is not None:
        op["ConditionExpression"] = condition
    if names:
        op["ExpressionAttributeNames"] = names
    try:
        if entry == "update_item":
            fake_ddb.update_item(**op)
        else:
            fake_ddb.transact_write_items(TransactItems=[{"Update": op}])
        failed = None
    except Exception as exc:                       # botocore's ClientError, by its code
        failed = exc.response["Error"]["Code"]
    if holds:
        assert failed is None and fake_ddb.items[(T, "USER#u", "GEN#j")]["a"] == {"S": "1"}
    else:
        assert failed == {"update_item": "ConditionalCheckFailedException",
                          "transact_write_items": "TransactionCanceledException"}[entry]
        assert fake_ddb.items == before


# --- Codex round 1 on PR #24, P3 9 (11 Dec 2026) -------------------------------------------------
# CLASS: an expression DynamoDB rejects because it names a reserved word without an alias. The
# fake knows the two this code base meets, `status` and `ttl` (in any case); the full list is a
# follow-up. A bare one is an error in a condition and in an update expression, for a plain update
# and in a transaction, and nothing is applied.

RESERVED = {
    "status_in_exists": dict(ConditionExpression="attribute_exists(status)"),
    "status_in_not_exists": dict(ConditionExpression="attribute_not_exists(status)"),
    "status_compared": dict(ConditionExpression="status = :a"),
    "status_in_capitals": dict(ConditionExpression="attribute_exists(STATUS)"),
    "ttl_in_a_condition": dict(ConditionExpression="attribute_exists(PK) AND attribute_exists(ttl)"),
    "ttl_compared": dict(ConditionExpression="ttl = :a"),
    "status_set": dict(UpdateExpression="SET status = :a"),
    "ttl_set": dict(UpdateExpression="SET a = :a, ttl = :a"),
    "ttl_set_in_capitals": dict(UpdateExpression="SET TTL = :a"),
}


@pytest.mark.parametrize("name", sorted(RESERVED))
@pytest.mark.parametrize("entry", ["update_item", "transact_write_items"])
def test_a_reserved_word_without_an_alias_is_refused_by_both_entry_points(fake_ddb, name, entry):
    before = seeded(fake_ddb)
    op = {"TableName": T, "Key": KEY, "UpdateExpression": "SET a = :a",
          "ExpressionAttributeValues": {":a": {"S": "1"}}}
    op.update(RESERVED[name])
    with pytest.raises(AssertionError, match="FakeDynamoDB: reserved word"):
        if entry == "update_item":
            fake_ddb.update_item(**op)
        else:
            fake_ddb.transact_write_items(TransactItems=[{"Update": op}])
    assert fake_ddb.items == before


@pytest.mark.parametrize("entry", ["update_item", "transact_write_items"])
def test_the_same_names_behind_an_alias_are_accepted(fake_ddb, entry):
    seeded(fake_ddb)
    op = {"TableName": T, "Key": KEY, "UpdateExpression": "SET #st = :done, #t = :n",
          "ExpressionAttributeNames": {"#st": "status", "#t": "ttl", "#was": "status"},
          "ExpressionAttributeValues": {":done": {"S": "complete"}, ":n": {"N": "1"}, ":p": {"S": "pending"}},
          "ConditionExpression": "attribute_not_exists(#t) AND #was = :p"}
    if entry == "update_item":
        fake_ddb.update_item(**op)
    else:
        fake_ddb.transact_write_items(TransactItems=[{"Update": op}])
    assert fake_ddb.items[(T, "USER#u", "GEN#j")]["status"] == {"S": "complete"}
    assert fake_ddb.items[(T, "USER#u", "GEN#j")]["ttl"] == {"N": "1"}
