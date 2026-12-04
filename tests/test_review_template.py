"""infra/template.yaml — the review function, its role and its routes (W10, ADR-013).

Text-block parsing, as the other template tests (no YAML parser in the test environment).
The role tests are about what IAM allows by NAME: a dynamodb:Attributes whitelist applies
to any item in the table, so the names themselves are the control.
"""

from __future__ import annotations

import re

import pytest

import review_fixture as F
from conftest import ROOT
from test_review import call, finalise, gate, post, review_ops, through_steps, view  # noqa: F401
from test_template_trace import code_only, resources

import review_record as REC  # noqa: E402
import review_render as RR  # noqa: E402

TEMPLATE = ROOT / "infra" / "template.yaml"
ON_GEN_ROW = {"PK", "SK", "draft", "reviewed_at"}


def res() -> dict[str, str]:
    return {name: code_only(block) for name, block in resources(TEMPLATE.read_text()).items()}


def statement(block: str, sid: str) -> str:
    """One policy statement: from its Sid to the next Sid or the next policy."""
    tail = block.split(f"- Sid: {sid}\n", 1)[1]
    return re.split(r"\n\s+- Sid: |\n\s+- PolicyName: ", tail, maxsplit=1)[0]


def whitelist(stmt: str) -> list[str]:
    body = stmt.split("dynamodb:Attributes:\n", 1)[1].split("StringEqualsIfExists", 1)[0]
    return re.findall(r"^\s+- (\w+)$", body, re.M)


def actions(block: str) -> set[str]:
    return set(re.findall(r"^\s+(?:- |Action: )((?:dynamodb|kms|logs|bedrock|lambda|s3|sts|ssm|sns|"
                          r"cloudwatch|events|scheduler|iam):[A-Za-z*]+)$", block, re.M))


# --- the function ---------------------------------------------------------------------------

def test_the_review_function_is_packaged_from_the_worker_folder_with_its_own_role():
    fn = res()["ReviewFunction"]
    assert "Code: ../src/generate" in fn and "Handler: review_app.lambda_handler" in fn
    assert "Role: !GetAtt ReviewFunctionRole.Arn" in fn
    assert "Runtime: python3.13" in fn and "- arm64" in fn
    assert (ROOT / "src" / "generate" / "review_app.py").is_file()
    env = fn.split("Variables:\n", 1)[1]
    assert re.findall(r"^\s+(\w+):", env, re.M) == ["AUDIT_TABLE_NAME", "RESULTS_TABLE_NAME"]
    for word in ("BEDROCK", "TRACE", "MODEL", "WORKER"):
        assert word not in fn


def test_the_role_holds_getitem_and_updateitem_and_nothing_else_that_writes():
    role = res()["ReviewFunctionRole"]
    assert actions(role) == {"sts:AssumeRole", "dynamodb:GetItem", "dynamodb:UpdateItem", "kms:Decrypt",
                             "kms:GenerateDataKey", "kms:DescribeKey", "logs:CreateLogStream",
                             "logs:PutLogEvents"}
    for word in ("bedrock", "TraceTable", "PutItem", "DeleteItem", "BatchWriteItem", "Query", "Scan",
                 "lambda:", "s3:", "LedgerBucket", "GenerateFunction"):
        assert word not in role, word
    assert sorted(re.findall(r"Resource: (!GetAtt \w+\.Arn)", role)) == [
        "!GetAtt AuditKey.Arn", "!GetAtt AuditTable.Arn", "!GetAtt AuditTable.Arn",
        "!GetAtt ResultsTable.Arn", "!GetAtt ResultsTable.Arn"]
    assert 'kms:ViaService: !Sub "dynamodb.${AWS::Region}.amazonaws.com"' in role
    assert role.count("log-group:/aws/lambda/${AWS::StackName}-review:*") == 1


@pytest.mark.parametrize("sid", ["ReviewAuditUpdateWhitelisted", "ReviewResultsUpdateWhitelisted"])
def test_both_updateitem_grants_are_whitelisted_and_pin_return_values(sid):
    stmt = statement(res()["ReviewFunctionRole"], sid)
    assert re.findall(r"- (dynamodb:\w+)", stmt.split("Resource:", 1)[0]) == ["dynamodb:UpdateItem"]
    assert "ForAllValues:StringEquals:" in stmt
    assert re.search(r"StringEqualsIfExists:\n\s+dynamodb:ReturnValues: NONE", stmt)


def test_the_audit_whitelist_is_the_rev_attributes_plus_the_two_flip_attributes():
    names = whitelist(statement(res()["ReviewFunctionRole"], "ReviewAuditUpdateWhitelisted"))
    assert len(names) == len(set(names))
    assert set(names) == ON_GEN_ROW | set(REC.REV_ATTRIBUTES)


def test_the_results_whitelist_is_the_review_state_only_and_ttl_is_not_on_it():
    """CSO ruling 1 (4 Dec 2026). ResultsTable has no stream and no ledger: nothing would
    detect a changed ttl. Off the list, IAM stops this role extending a draft's life."""
    names = whitelist(statement(res()["ReviewFunctionRole"], "ReviewResultsUpdateWhitelisted"))
    assert sorted(names) == ["PK", "SK", "review_json", "review_rev"]
    assert "ttl" not in names
    for worker_attribute in ("summary", "gp_letter", "patient", "units_json", "templates_json",
                             "output_sha256_json", "completed_at", "pipeline_version"):
        assert worker_attribute not in names


# --- correction A: no REV# name is a GEN# or IDEM# name --------------------------------------

def gen_and_idem_names(load_dispatcher) -> set[str]:
    """Every attribute name a GEN# or IDEM# item can carry: what the dispatcher's builders
    write, plus every name on the worker's and the dispatcher's own whitelists (which
    include the names older rows used)."""
    app = load_dispatcher()
    built = set(app._pending_job_item(user_sub="u", job_id="j", now="t", input_hash="h",
                                      output_type="o", idempotency_key="k"))
    built |= set(app._idem_receipt_item(user_sub="u", idempotency_key="k", job_id="j", now="t",
                                        ttl_epoch=1, input_hash="h"))
    r = res()
    listed = set()
    for role, sid in (("GenerateFunctionRole", "StatusTransitionUpdateWhitelisted"),
                      ("GenerateFunctionRole", "LegacyDirectInvokePutWhitelisted"),
                      ("DispatcherFunctionRole", "FailedTransitionUpdateWhitelisted")):
        listed |= set(whitelist(statement(r[role], sid)))
    return built | listed


def test_on_a_gen_or_idem_item_the_role_can_touch_only_draft_and_reviewed_at(load_dispatcher):
    others = gen_and_idem_names(load_dispatcher)
    # the comparison is not empty-handed: these are the names the first draft of REV# reused
    assert {"generation_id", "schema_version", "reviewed_at", "user_sub", "status", "input_sha256",
            "output_sha256", "idempotency_key", "kind", "created_at", "ttl", "timestamp"} <= others
    names = set(whitelist(statement(res()["ReviewFunctionRole"], "ReviewAuditUpdateWhitelisted")))
    assert names & others == ON_GEN_ROW
    assert set(REC.REV_ATTRIBUTES) & others == set()
    assert all(n.startswith("rev_") for n in REC.REV_ATTRIBUTES)


def test_which_statements_in_the_whole_template_can_name_draft_or_reviewed_at():
    """Correction C, stated as a test: by IAM, the review role is not the only writer. The
    worker's legacy PutItem (until W11) lists both names, and the dispatcher's PutItem is
    not conditioned at all. The WORM ledger detects what they could do; nothing here
    prevents it."""
    r = res()
    listing = {}
    for name, block in r.items():
        if "AWS::IAM::Role" not in block:
            continue
        for sid in re.findall(r"- Sid: (\w+)", block):
            stmt = statement(block, sid)
            if "dynamodb:Attributes:" in stmt and {"draft", "reviewed_at"} & set(whitelist(stmt)):
                listing[sid] = sorted({"draft", "reviewed_at"} & set(whitelist(stmt)))
    assert listing == {"LegacyDirectInvokePutWhitelisted": ["draft", "reviewed_at"],
                       "ReviewAuditUpdateWhitelisted": ["draft", "reviewed_at"]}
    unconditioned = statement(r["DispatcherFunctionRole"], "CreateAndReplayLookup")
    assert "dynamodb:PutItem" in unconditioned and "Condition:" not in unconditioned


# --- what the code names is exactly what the role allows --------------------------------------

def names_in(op: dict) -> set[str]:
    aliases = op.get("ExpressionAttributeNames") or {}
    found = set(re.findall(r"(?:SET |, )\s*([#\w]+) =", op["UpdateExpression"]))
    cond = op.get("ConditionExpression") or ""
    found |= set(re.findall(r"attribute_(?:not_)?exists\(([#\w]+)\)", cond))
    found |= set(re.findall(r"([#\w]+) (?:=|>) :", cond))
    return {aliases.get(n, n) for n in found} | set(op["Key"])


def test_every_attribute_the_function_names_is_on_its_whitelist_and_none_is_spare(gate, fake_ddb):  # noqa: F811
    app, _ = gate()
    finalise(app, ("accept", "reject", "accept"))
    used = {F.AUDIT: set(), F.RESULTS: set()}
    for op in review_ops(fake_ddb):
        used[op["Update"]["TableName"]] |= names_in(op["Update"])
    role = res()["ReviewFunctionRole"]
    assert used[F.AUDIT] == set(whitelist(statement(role, "ReviewAuditUpdateWhitelisted")))
    assert used[F.RESULTS] == set(whitelist(statement(role, "ReviewResultsUpdateWhitelisted")))
    for op in review_ops(fake_ddb):                 # nothing asks DynamoDB to return an item
        assert "ReturnValues" not in op["Update"]
        assert "ReturnValuesOnConditionCheckFailure" not in op["Update"]


def test_on_the_gen_row_the_function_names_only_the_key_draft_and_reviewed_at(gate, fake_ddb):  # noqa: F811
    app, _ = gate()
    finalise(app)
    flips = [op["Update"] for op in review_ops(fake_ddb) if op["Update"]["Key"]["SK"]["S"].startswith("GEN#")]
    assert len(flips) == 1 and names_in(flips[0]) == ON_GEN_ROW
    assert "ExpressionAttributeNames" not in flips[0]


# --- routes -----------------------------------------------------------------------------------

def test_two_routes_one_integration_both_behind_the_jwt_authoriser():
    r = res()
    assert "IntegrationUri: !GetAtt ReviewFunction.Arn" in r["ReviewIntegration"]
    assert "PayloadFormatVersion: '2.0'" in r["ReviewIntegration"]
    for name, key in (("ReviewGetRoute", "GET /generations/{id}/review"),
                      ("ReviewPostRoute", "POST /generations/{id}/review")):
        route = r[name]
        assert f'RouteKey: "{key}"' in route
        assert "AuthorizationType: JWT" in route and "AuthorizerId: !Ref JwtAuthorizer" in route
        assert 'Target: !Sub "integrations/${ReviewIntegration}"' in route
    perm = r["ReviewInvokePermission"]
    assert "FunctionName: !Ref ReviewFunction" in perm and "Principal: apigateway.amazonaws.com" in perm
    assert perm.rstrip().endswith('${HttpApi}/*/*/generations/*/review"')


def test_both_routes_sit_under_the_path_cloudfront_already_forwards_post_on():
    web = (ROOT / "infra" / "web-template.yaml").read_text()
    behaviour = web.split("- PathPattern: /generations/*", 1)[1].split("- PathPattern:", 1)[0]
    assert "POST" in behaviour.split("AllowedMethods:", 1)[1].split("\n", 1)[0]
    r = res()
    for name in ("ReviewGetRoute", "ReviewPostRoute"):
        assert re.search(r'RouteKey: "(GET|POST) /generations/', r[name])


def test_no_other_role_gained_a_review_grant_and_the_review_role_has_no_trace_grant():
    r = res()
    for name, block in r.items():
        if name != "ReviewFunctionRole" and "AWS::IAM::Role" in block:
            for word in ("ReviewFunction", "review_json", "review_rev", "rev_"):
                assert word not in block, (name, word)
    assert "TraceTable" not in r["ReviewFunctionRole"] and "TraceTable" not in r["ReviewFunction"]
    assert set(RR.UNITS) == {"reconcile_medications", "select_safety_net", "part_a", "part_b", "part_c"}
