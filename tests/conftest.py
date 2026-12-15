"""Shared fixtures + minimal in-memory mocks for the Lambda unit tests.

Why hand-rolled mocks rather than `moto`: the Lambdas use `boto3.client('dynamodb')`
*and* one uses `boto3.client('lambda')`; for the small surface we exercise (PutItem,
GetItem, UpdateItem, TransactWriteItems, lambda.invoke) a tiny stub is simpler and
keeps the test suite hermetic / fast / no extra dependency. The mocks live in
this conftest so all test modules share them via fixtures.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

# Make every src/* package importable as a top-level module (so tests can do
# `import app` for whichever Lambda is under test, by manipulating sys.path).
ROOT = Path(__file__).resolve().parent.parent
SRC_DIRS = {
    "dispatcher": ROOT / "src" / "dispatcher",
    "status":     ROOT / "src" / "status",
    "generate":   ROOT / "src" / "generate",
}


# ---------------------------------------------------------------------------
# Tiny in-memory DynamoDB stub - just enough for our tests
# ---------------------------------------------------------------------------
class FakeDynamoDB:
    """In-memory DynamoDB stub. Items keyed by (TableName, PK, SK)."""

    def __init__(self):
        self.items: dict[tuple[str, str, str], dict] = {}
        # Spy hooks - test asserts inspect these
        self.put_calls: list[dict] = []
        self.get_calls: list[dict] = []
        self.update_calls: list[dict] = []
        self.transact_calls: list[list] = []
        self.query_calls: list[dict] = []
        self.page_size: int | None = None        # force pagination in query tests

    @staticmethod
    def _key_of(item_or_key):
        pk = item_or_key["PK"]["S"]
        sk = item_or_key["SK"]["S"]
        return pk, sk

    # --- public surface mirroring boto3 client methods ----------------------
    def put_item(self, *, TableName, Item, ConditionExpression=None,
                  ExpressionAttributeValues=None, ExpressionAttributeNames=None):
        self.put_calls.append({"TableName": TableName, "Item": Item,
                                "ConditionExpression": ConditionExpression})
        pk, sk = self._key_of(Item)
        key = (TableName, pk, sk)
        # Strict (piece 6, 6 Nov 2026): a condition the fake does not implement is an error,
        # never ignored - an ignored condition would let a never-overwrite test pass while
        # the item was silently replaced.
        if ConditionExpression not in self.PUT_CONDITIONS:
            raise AssertionError(f"FakeDynamoDB: unsupported ConditionExpression {ConditionExpression!r}")
        if ConditionExpression is not None and key in self.items:
            self._raise("ConditionalCheckFailedException", "exists")
        self.items[key] = dict(Item)
        return {}

    # Every supported put condition fails when an item with the same (PK, SK) exists.
    PUT_CONDITIONS = (None, "attribute_not_exists(PK) AND attribute_not_exists(SK)",
                      "attribute_not_exists(SK)")

    def query(self, *, TableName, KeyConditionExpression, ExpressionAttributeValues,
              ScanIndexForward=True, ExclusiveStartKey=None, Limit=None, ConsistentRead=False):
        """Query on the partition key only ("PK = :pk"), sorted by SK in UTF-8 byte order
        (DynamoDB's order for string sort keys). `page_size` (attribute) or Limit splits
        the result into pages with LastEvaluatedKey, as DynamoDB does past 1 MB."""
        if KeyConditionExpression != "PK = :pk":
            raise AssertionError(f"FakeDynamoDB: unsupported KeyConditionExpression {KeyConditionExpression!r}")
        pk = ExpressionAttributeValues[":pk"]["S"]
        self.query_calls.append({"TableName": TableName, "pk": pk, "start": ExclusiveStartKey})
        rows = sorted(((k[2], v) for k, v in self.items.items() if k[0] == TableName and k[1] == pk),
                      key=lambda kv: kv[0].encode("utf-8"), reverse=not ScanIndexForward)
        if ExclusiveStartKey is not None:
            start = ExclusiveStartKey["SK"]["S"]
            idx = next(i for i, (sk, _) in enumerate(rows) if sk == start)
            rows = rows[idx + 1:]
        n = min(x for x in (Limit, self.page_size, len(rows)) if x is not None)
        page, rest = rows[:n], rows[n:]
        out = {"Items": [dict(v) for _, v in page], "Count": len(page)}
        if rest:
            out["LastEvaluatedKey"] = {"PK": {"S": pk}, "SK": {"S": page[-1][0]}}
        return out

    def get_item(self, *, TableName, Key, ConsistentRead=False,
                 ProjectionExpression=None, ExpressionAttributeNames=None):
        call = {"TableName": TableName, "Key": Key, "ConsistentRead": ConsistentRead}
        self.get_calls.append(call)
        pk, sk = self._key_of(Key)
        item = self.items.get((TableName, pk, sk))
        if ProjectionExpression is not None:
            names = ExpressionAttributeNames or {}
            fields = [names[alias.strip()] for alias in ProjectionExpression.split(",")]
            assert set(names.values()) == set(fields)
            call["fields"] = fields
            if item:
                item = {field: item[field] for field in fields if field in item}
        return {"Item": dict(item)} if item else {}

    def update_item(self, *, TableName, Key, UpdateExpression,
                     ExpressionAttributeValues=None,
                     ExpressionAttributeNames=None,
                     ConditionExpression=None):
        self.update_calls.append({
            "TableName": TableName, "Key": Key,
            "UpdateExpression": UpdateExpression,
            "ExpressionAttributeValues": ExpressionAttributeValues,
            "ConditionExpression": ConditionExpression,
        })
        pk, sk = self._key_of(Key)
        key = (TableName, pk, sk)
        # Strict (W10, Codex round 1 finding 9): every assignment and every placeholder is
        # checked before anything is applied. DynamoDB rejects these requests; so does this.
        # ONE path with a transaction Update (W10 follow-ups, PR A; Codex re-check 1 on PR #21):
        # the condition is validated by the same strict check and evaluated by the same
        # evaluator. A term the fake does not know is an error here too, never ignored.
        assignments = self._assignments(UpdateExpression, ExpressionAttributeValues or {},
                                        ExpressionAttributeNames or {}, ConditionExpression,
                                        strict_condition=True)
        if key not in self.items:
            self._raise("ResourceNotFoundException", "no item")
        if not self._condition_holds({"TableName": TableName, "Key": Key,
                                      "ConditionExpression": ConditionExpression,
                                      "ExpressionAttributeNames": ExpressionAttributeNames,
                                      "ExpressionAttributeValues": ExpressionAttributeValues}):
            self._raise("ConditionalCheckFailedException", "the condition did not hold")
        self.items[key].update(assignments)
        return {"Attributes": dict(self.items[key])}

    def transact_write_items(self, *, TransactItems):
        # Simulate atomicity: validate each ConditionExpression on a snapshot
        # before applying any item. Put and Update operations (W10: the review
        # function writes with Update only); one cancellation reason per operation,
        # in order, as DynamoDB returns them.
        self.transact_calls.append(TransactItems)
        # 1. Validate EVERY operation before any condition is read or any item is touched:
        #    an operation DynamoDB would reject fails the test, it is never half-applied.
        planned, targets = [], set()
        for op in TransactItems:
            if set(op) == {"Put"}:
                put = op["Put"]
                if put.get("ConditionExpression") not in self.PUT_CONDITIONS:
                    raise AssertionError(
                        f"FakeDynamoDB: unsupported ConditionExpression {put.get('ConditionExpression')!r}")
                target = (put["TableName"], *self._key_of(put["Item"]))
                planned.append(None)
            elif set(op) == {"Update"}:
                upd = op["Update"]
                target = (upd["TableName"], *self._key_of(upd["Key"]))
                planned.append(self._assignments(
                    upd["UpdateExpression"], upd.get("ExpressionAttributeValues") or {},
                    upd.get("ExpressionAttributeNames") or {}, upd.get("ConditionExpression"),
                    strict_condition=True))
            else:
                raise AssertionError(f"FakeDynamoDB: unsupported transaction operation {sorted(op)!r}")
            if target in targets:
                raise AssertionError(f"FakeDynamoDB: two operations on one item {target!r}")
            targets.add(target)
        # 2. Conditions, on a snapshot.
        cancellation = []
        for op in TransactItems:
            if "Put" in op:
                put = op["Put"]
                pk, sk = self._key_of(put["Item"])
                key = (put["TableName"], pk, sk)
                if put.get("ConditionExpression") is not None and key in self.items:
                    cancellation.append("ConditionalCheckFailed")
                else:
                    cancellation.append("None")
            else:
                cancellation.append("None" if self._condition_holds(op["Update"]) else "ConditionalCheckFailed")
        if any(reason == "ConditionalCheckFailed" for reason in cancellation):
            err = ClientError(
                error_response={
                    "Error": {"Code": "TransactionCanceledException",
                              "Message": "ConditionalCheckFailed"},
                    "CancellationReasons": [{"Code": r} for r in cancellation],
                },
                operation_name="TransactWriteItems",
            )
            raise err
        # 3. Apply, all or nothing.
        for op, assignments in zip(TransactItems, planned):
            if "Put" in op:
                put = op["Put"]
                pk, sk = self._key_of(put["Item"])
                self.items[(put["TableName"], pk, sk)] = dict(put["Item"])
            else:
                upd = op["Update"]
                pk, sk = self._key_of(upd["Key"])
                # UpdateItem is an upsert: with no condition to stop it, it CREATES the item.
                self.items.setdefault((upd["TableName"], pk, sk), dict(upd["Key"])).update(assignments)
        return {}

    def _condition_holds(self, upd) -> bool:
        """A strict evaluator for an Update's ConditionExpression, in a transaction or as a
        plain update_item: terms joined by AND, each one attribute_exists(x),
        attribute_not_exists(x) or `x = :v`. Anything else is an error, never ignored."""
        expr = upd.get("ConditionExpression")
        if expr is None:
            return True
        names = upd.get("ExpressionAttributeNames") or {}
        values = upd.get("ExpressionAttributeValues") or {}
        pk, sk = self._key_of(upd["Key"])
        item = self.items.get((upd["TableName"], pk, sk))
        for term in (t.strip() for t in expr.split(" AND ")):
            m = re.fullmatch(r"attribute_(not_)?exists\(([#\w]+)\)", term)
            if m:
                name = names.get(m.group(2), m.group(2))
                present = item is not None and name in item
                if present == bool(m.group(1)):
                    return False
                continue
            m = re.fullmatch(r"([#\w]+) = (:\w+)", term)
            if not m:
                raise AssertionError(f"FakeDynamoDB: unsupported condition term {term!r}")
            have = (item or {}).get(names.get(m.group(1), m.group(1)))
            if have is None or have != values[m.group(2)]:
                return False
        return True

    # --- helpers ------------------------------------------------------------
    # DynamoDB's reserved words that this code base's items use as attribute names. NOT the
    # full list (a follow-up): these two are the ones a test here could name bare by mistake.
    RESERVED_WORDS = frozenset({"status", "ttl"})
    _CONDITION_TERMS = (r"attribute_(?:not_)?exists\(([#\w]+)\)", r"([#\w]+) = (:\w+)")

    def _assignments(self, expr, values, names, condition=None, *, strict_condition=False) -> dict:
        """`SET a = :x, #b = :y` -> {attribute: value}, or an AssertionError. Checked before
        anything is applied: the expression is SET clauses only; every value placeholder
        and every name alias it uses is supplied; every placeholder and alias supplied is
        used, here or in the condition; no attribute is set twice. (DynamoDB rejects each
        of these with a ValidationException.) With strict_condition, every condition term
        must be one this fake evaluates, with its placeholder and alias supplied."""
        body = (expr or "").strip()
        if not body.startswith("SET "):
            raise AssertionError(f"FakeDynamoDB: unsupported UpdateExpression {expr!r}")
        out, used_values, used_names = {}, set(), set()

        def resolve(name):
            if name.startswith("#"):
                if name not in names:
                    raise AssertionError(f"FakeDynamoDB: unknown name alias {name!r}")
                used_names.add(name)
                return names[name]
            # A reserved word needs an alias (#st): DynamoDB rejects it bare, in an update
            # expression and in a condition (Codex round 1 on PR #24, P3 9).
            if name.lower() in self.RESERVED_WORDS:
                raise AssertionError(f"FakeDynamoDB: reserved word {name!r} needs an alias")
            return name

        for clause in body[4:].split(","):
            m = re.fullmatch(r"([#\w]+) = (:\w+)", clause.strip())
            if not m:
                raise AssertionError(f"FakeDynamoDB: unsupported SET clause {clause.strip()!r}")
            attr, placeholder = resolve(m.group(1)), m.group(2)
            if placeholder not in values:
                raise AssertionError(f"FakeDynamoDB: unknown value placeholder {placeholder!r}")
            if attr in out:
                raise AssertionError(f"FakeDynamoDB: attribute {attr!r} is set twice")
            used_values.add(placeholder)
            out[attr] = values[placeholder]
        cond = condition or ""
        # A condition's names go through resolve() too, so a bare reserved word is refused
        # there as well: both entry points validate with strict_condition=True.
        if strict_condition and cond:
            for term in (t.strip() for t in cond.split(" AND ")):
                m = next((x for x in (re.fullmatch(p, term) for p in self._CONDITION_TERMS) if x), None)
                if not m:
                    raise AssertionError(f"FakeDynamoDB: unsupported condition term {term!r}")
                resolve(m.group(1))
                if m.lastindex == 2 and m.group(2) not in values:
                    raise AssertionError(f"FakeDynamoDB: unknown value placeholder {m.group(2)!r}")
        used_values |= set(re.findall(r":\w+", cond))
        used_names |= {n for n in re.findall(r"#\w+", cond)}
        for n in used_names:
            if n not in names:
                raise AssertionError(f"FakeDynamoDB: unknown name alias {n!r}")
        spare = (set(values) - used_values) | (set(names) - used_names)
        if spare:
            raise AssertionError(f"FakeDynamoDB: supplied but unused {sorted(spare)!r}")
        return out

    @staticmethod
    def _raise(code: str, msg: str):
        raise ClientError(
            error_response={"Error": {"Code": code, "Message": msg}},
            operation_name="DynamoDB",
        )


# ---------------------------------------------------------------------------
# Fake Lambda client - records invocations
# ---------------------------------------------------------------------------
class FakeLambda:
    def __init__(self):
        self.invocations: list[dict] = []
        # If set, invoke() will raise this ClientError. Test sets it for the
        # invoke-failure path.
        self.next_error: ClientError | None = None

    def invoke(self, *, FunctionName, InvocationType, Payload):
        if self.next_error is not None:
            err, self.next_error = self.next_error, None
            raise err
        self.invocations.append({
            "FunctionName": FunctionName,
            "InvocationType": InvocationType,
            "Payload": json.loads(Payload.decode("utf-8") if isinstance(Payload, bytes) else Payload),
        })
        return {"StatusCode": 202}


# ---------------------------------------------------------------------------
# Module loading helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def fake_ddb():
    return FakeDynamoDB()


@pytest.fixture
def fake_lambda():
    return FakeLambda()


def _load_lambda_module(src_dir: Path, env: dict, monkeypatch,
                         fake_ddb: FakeDynamoDB | None = None,
                         fake_lambda: FakeLambda | None = None,
                         fake_bedrock: Any | None = None,
                         module_name: str = "app", dynamodb_only: bool = False):
    """Import (or reload) a Lambda's app.py with the given env + boto3 stubs.

    Each test gets a FRESH module to avoid cross-test state on the boto3
    clients (which the Lambdas create at import time)."""
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    # Patch boto3 BEFORE importing the module - the module creates its clients
    # at import time, so the patch must be in place by then.
    import boto3

    def fake_client(name, region_name=None, **kwargs):
        if name == "dynamodb":
            return fake_ddb
        if dynamodb_only:      # the review function: any other client is a test failure
            raise AssertionError(f"unexpected boto3.client({name!r}) in test")
        if name == "lambda":
            return fake_lambda
        if name == "bedrock-runtime":
            return fake_bedrock or MagicMock()
        raise AssertionError(f"unexpected boto3.client({name!r}) in test")

    def fake_resource(name, region_name=None, **kwargs):
        # The generate Lambda uses a resource for the audit table (legacy path).
        # Return a thin shim that delegates put_item to the fake client.
        if name == "dynamodb":
            class FakeResource:
                def Table(self, table_name):
                    class TableShim:
                        def put_item(self, *, Item, ConditionExpression=None):
                            # Convert plain-Python item -> typed DDB item.
                            typed = {}
                            for k, v in Item.items():
                                if isinstance(v, bool):
                                    typed[k] = {"BOOL": v}
                                elif v is None:
                                    typed[k] = {"NULL": True}
                                elif isinstance(v, (int,)):
                                    typed[k] = {"N": str(v)}
                                elif isinstance(v, str):
                                    typed[k] = {"S": v}
                                elif isinstance(v, dict):
                                    # Treat as map of strings
                                    typed[k] = {"M": {kk: {"S": str(vv)} for kk, vv in v.items()}}
                                else:
                                    typed[k] = {"S": str(v)}
                            return fake_ddb.put_item(
                                TableName=table_name, Item=typed,
                                ConditionExpression=ConditionExpression,
                            )
                    return TableShim()
            return FakeResource()
        raise AssertionError(f"unexpected boto3.resource({name!r}) in test")

    monkeypatch.setattr(boto3, "client", fake_client)
    monkeypatch.setattr(boto3, "resource", fake_resource)

    # Fresh import every time
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    if module_name in sys.modules:
        del sys.modules[module_name]
    module = importlib.import_module(module_name)
    return module


@pytest.fixture
def load_dispatcher(monkeypatch, fake_ddb, fake_lambda):
    """Returns a callable that imports dispatcher/app.py with env + stubs."""
    def _load(extra_env=None):
        env = {
            "AUDIT_TABLE_NAME":    "discharge-audit-audit",
            "WORKER_FUNCTION_NAME": "discharge-audit-generate",
            "IDEM_TTL_HOURS":      "24",
        }
        if extra_env:
            env.update(extra_env)
        sys.path = [p for p in sys.path if not p.endswith("dispatcher")
                                       and not p.endswith("status")
                                       and not p.endswith("generate")]
        return _load_lambda_module(SRC_DIRS["dispatcher"], env, monkeypatch,
                                    fake_ddb=fake_ddb, fake_lambda=fake_lambda)
    return _load


@pytest.fixture
def load_status(monkeypatch, fake_ddb):
    def _load(extra_env=None):
        env = {
            "AUDIT_TABLE_NAME":   "discharge-audit-audit",
            "RESULTS_TABLE_NAME": "discharge-audit-results",
        }
        if extra_env:
            env.update(extra_env)
        sys.path = [p for p in sys.path if not p.endswith("dispatcher")
                                       and not p.endswith("status")
                                       and not p.endswith("generate")]
        return _load_lambda_module(SRC_DIRS["status"], env, monkeypatch,
                                    fake_ddb=fake_ddb)
    return _load


@pytest.fixture
def load_worker(monkeypatch, fake_ddb):
    """Loads generate/app.py with a fake Bedrock that returns a canned PART A/B/C."""
    def _load(extra_env=None, bedrock_text=None, bedrock_error=None):
        env = {
            "AUDIT_TABLE_NAME":   "discharge-audit-audit",
            "RESULTS_TABLE_NAME": "discharge-audit-results",
            "BEDROCK_MODEL_ID":   "anthropic.claude-sonnet-4-6",
        }
        if extra_env:
            env.update(extra_env)
        sys.path = [p for p in sys.path if not p.endswith("dispatcher")
                                       and not p.endswith("status")
                                       and not p.endswith("generate")]
        fake_bedrock = MagicMock()
        if bedrock_error:
            fake_bedrock.converse.side_effect = bedrock_error
        else:
            fake_bedrock.converse.return_value = {
                "output": {"message": {"content": [
                    {"text": bedrock_text or _DEFAULT_BEDROCK_TEXT}
                ]}},
                "usage": {"inputTokens": 123, "outputTokens": 456},
            }
        return _load_lambda_module(SRC_DIRS["generate"], env, monkeypatch,
                                    fake_ddb=fake_ddb, fake_bedrock=fake_bedrock)
    return _load


@pytest.fixture
def load_review(monkeypatch, fake_ddb):
    """Loads generate/review_app.py (W10). The only AWS client it may create is DynamoDB."""
    def _load(extra_env=None):
        env = {
            "AUDIT_TABLE_NAME":   "discharge-audit-audit",
            "RESULTS_TABLE_NAME": "discharge-audit-results",
        }
        if extra_env:
            env.update(extra_env)
        sys.path = [p for p in sys.path if not p.endswith("dispatcher")
                                       and not p.endswith("status")
                                       and not p.endswith("generate")]
        return _load_lambda_module(SRC_DIRS["generate"], env, monkeypatch, fake_ddb=fake_ddb,
                                    module_name="review_app", dynamodb_only=True)
    return _load


_DEFAULT_BEDROCK_TEXT = """PART A - DISCHARGE SUMMARY

Patient: synthetic
Diagnosis: NSTEMI

PART B - GP LETTER

Dear GP,
NSTEMI inpatient stay; medication reconciled.

PART C - PATIENT VERSION

You came in with a heart attack. Take your tablets as written.
"""


# ---------------------------------------------------------------------------
# Convenience event builders
# ---------------------------------------------------------------------------
def http_api_event(user_sub: str, body: dict | str | None = None,
                    headers: dict | None = None,
                    path_params: dict | None = None,
                    method: str = "POST", path: str = "/generate") -> dict:
    return {
        "version": "2.0",
        "routeKey": f"{method} {path}",
        "requestContext": {
            "http": {"method": method, "path": path, "sourceIp": "127.0.0.1"},
            "authorizer": {"jwt": {"claims": {"sub": user_sub, "token_use": "id"}}},
        },
        "headers": headers or {},
        "pathParameters": path_params,
        "body": json.dumps(body) if isinstance(body, dict) else body,
    }
