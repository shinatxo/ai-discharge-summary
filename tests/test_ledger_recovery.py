"""Synthetic stream and template checks. No deployed resources or network."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import re
from unittest.mock import Mock

import boto3
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

import review_fixture as F
from conftest import ROOT
from test_review import _full_flow_with_edits, _texts, gate  # noqa: F401
from test_template_trace import code_only, resources


STREAM = "arn:aws:dynamodb:eu-west-2:111122223333:table/synthetic-audit/stream/2026-01-01T00:00:00.000"


@pytest.fixture
def ledger(monkeypatch):
    s3 = Mock()
    monkeypatch.setenv("LEDGER_BUCKET_NAME", "synthetic-ledger")
    monkeypatch.setenv("AUDIT_STREAM_ARN", STREAM)
    monkeypatch.setattr(boto3, "client", lambda name, **kw: {"s3": s3}[name])
    spec = importlib.util.spec_from_file_location("ledger", ROOT / "src" / "ledger" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, s3


def _record(n, image, old=None):
    data = {"SequenceNumber": str(n), "Keys": {k: image[k] for k in ("PK", "SK")}, "NewImage": image}
    if old:
        data["OldImage"] = old
    return {"eventID": f"event-{n}", "eventName": "MODIFY" if old else "INSERT",
            "awsRegion": "eu-west-2", "eventSourceARN": STREAM, "dynamodb": data}


def test_synthetic_failed_batch_and_recovery_carry_audit_images_but_no_draft_text(
        gate, fake_ddb, load_dispatcher, ledger, caplog):
    app, _ = gate()
    before = copy.deepcopy(F.gen_row(fake_ddb))
    view = _full_flow_with_edits(app)
    receipt = load_dispatcher()._idem_receipt_item(
        user_sub=F.USER, job_id=F.JOB, idempotency_key=before["idempotency_key"]["S"],
        input_hash=before["input_sha256"]["S"], now=before["started_at"]["S"], ttl_epoch=1800000000)
    records = [_record(1, receipt), _record(2, F.gen_row(fake_ddb), before)]
    records.extend(_record(n, row) for n, row in enumerate(F.rev_rows(fake_ddb).values(), 3))
    assert len(records) == 7
    consumer, s3 = ledger
    failure = ClientError({"Error": {"Code": "AccessDenied", "Message": "SYNTHETIC-ERROR-TEXT"}}, "PutObject")
    connection = EndpointConnectionError(endpoint_url="https://invalid.example/SYNTHETIC-ERROR-TEXT")
    s3.put_object.side_effect = [None, failure, None, connection, None, None, None]
    with caplog.at_level("INFO"):
        reply = consumer.lambda_handler({"Records": records}, None)
    assert reply == {"batchItemFailures": [{"itemIdentifier": "2"}, {"itemIdentifier": "4"}]}
    assert "SYNTHETIC-ERROR-TEXT" not in caplog.text

    # Lambda can include later successes after the first failed sequence.
    # Model the escaped S3 payload, then recover only the missing event IDs.
    captured = {"DDBStreamBatchInfo": {"streamArn": STREAM}, "payload": json.dumps({"Records": records[1:]})}
    pending = json.loads(captured["payload"])["Records"]
    written = [c.kwargs for c in s3.put_object.call_args_list]
    present = {w["Metadata"]["event-id"] for i, w in enumerate(written, 1) if i not in (2, 4)}
    missing = [r for r in pending if r["eventID"] not in present]
    assert [r["eventID"] for r in missing] == ["event-2", "event-4"]
    s3.reset_mock(side_effect=True)
    assert consumer.lambda_handler({"Records": missing}, None) == {"batchItemFailures": []}
    assert s3.put_object.call_count == 2
    for record, call in zip(missing, s3.put_object.call_args_list, strict=True):
        obj = call.kwargs
        assert obj["Bucket"] == "synthetic-ledger" and obj["Key"].startswith("ledger/")
        assert obj["ChecksumAlgorithm"] == "SHA256"
        assert hashlib.sha256(obj["Body"]).hexdigest() == obj["Metadata"]["ledger-body-sha256"]
        stored = json.loads(obj["Body"])
        assert stored["event_id"] == record["eventID"] and stored["source_arn"] == STREAM
        assert stored["new_image"] == record["dynamodb"]["NewImage"]
        assert stored["old_image"] == record["dynamodb"].get("OldImage")

    needles = _texts(app, view) | {F.SENTINEL_DRUG, F.SENTINEL_EDIT, F.SENTINEL_LABEL}
    assert len(needles) > 40
    observed = json.dumps(captured) + caplog.text + "".join(w["Body"].decode() for w in written)
    assert not any(value.lower() in observed.lower() for value in needles)
    assert all(key not in observed for key in ("review_json", "templates_json", "units_json"))


def test_an_unusable_checkpoint_wrong_stream_or_raw_s3_wrapper_never_acknowledges_a_batch(ledger):
    consumer, s3 = ledger
    record = _record(1, {"PK": {"S": "USER#synthetic"}, "SK": {"S": f"GEN#{F.JOB}"}})
    for bad in ({"eventSourceARN": STREAM + "-other"}, {"dynamodb": {}}, {"eventID": ""}):
        with pytest.raises(ValueError, match="ledger_invalid_stream_record"):
            consumer.lambda_handler({"Records": [record, {**record, **bad}]}, None)
    with pytest.raises(ValueError, match="ledger_expected_stream_records"):
        consumer.lambda_handler({"payload": json.dumps({"Records": [record]})}, None)
    s3.put_object.assert_not_called()


def _resources(template="template.yaml"):
    return {name: code_only(block) for name, block in resources((ROOT / "infra" / template).read_text()).items()}


def test_exhaustion_preserves_the_full_batch_in_a_private_encrypted_recovery_bucket():
    r = _resources()
    mapping = r["LedgerStreamMapping"]
    for setting in ("EventSourceArn: !GetAtt AuditTable.StreamArn", "FunctionName: !Ref LedgerFunction",
                    "MaximumRetryAttempts: 5", "MaximumRecordAgeInSeconds: 43200", "ReportBatchItemFailures",
                    "BisectBatchOnFunctionError: true", "Metrics: [EventCount]"):
        assert setting in mapping
    assert re.search(r"DestinationConfig:\n\s+OnFailure:\n\s+Destination: !GetAtt LedgerFailureBucket.Arn", mapping)
    assert "AUDIT_STREAM_ARN: !GetAtt AuditTable.StreamArn" in r["LedgerFunction"]
    assert "StreamViewType: NEW_AND_OLD_IMAGES" in r["AuditTable"]
    assert "StreamSpecification" not in r["ResultsTable"] + r["TraceTable"]
    bucket = r["LedgerFailureBucket"]
    for setting in ("DeletionPolicy: Retain", "UpdateReplacePolicy: Retain", "ObjectOwnership: BucketOwnerEnforced",
                    "SSEAlgorithm: aws:kms", "KMSMasterKeyID: !GetAtt AuditKey.Arn", "BlockPublicAcls: true",
                    "BlockPublicPolicy: true", "IgnorePublicAcls: true", "RestrictPublicBuckets: true",
                    "ExpirationInDays: 30", "NoncurrentVersionExpiration:", "NoncurrentDays: 1"):
        assert setting in bucket
    assert "ObjectLockEnabled: true" in r["LedgerBucket"]


def test_consumer_can_list_only_the_failure_bucket_and_cannot_read_or_delete_objects():
    r = _resources()
    role = r["LedgerFunctionRole"]
    assert sorted(re.findall(r"Action: (s3:\w+)", role)) == ["s3:ListBucket", "s3:PutObject", "s3:PutObject"]
    assert 'Resource: !Sub "${LedgerBucket.Arn}/ledger/*"' in role
    assert 'Resource: !Sub "${LedgerFailureBucket.Arn}/aws/lambda/*"' in role
    assert re.search(r"Action: s3:ListBucket\s+Resource: !GetAtt LedgerFailureBucket.Arn", role)
    assert role.count("s3:ResourceAccount: !Ref AWS::AccountId") == 3
    assert 'kms:ViaService: !Sub "s3.${AWS::Region}.amazonaws.com"' in role
    assert "'kms:EncryptionContext:aws:s3:arn':" in role
    for bucket in ("LedgerBucket", "LedgerFailureBucket"):
        assert f"- !GetAtt {bucket}.Arn" in role and "BucketKeyEnabled: true" in r[bucket]
    assert "kms:GenerateDataKey" in role and "Resource: !GetAtt AuditKey.Arn" in role
    assert not any("LedgerFailureBucket" in block for name, block in r.items()
                   if "Type: AWS::IAM::Role" in block and name != "LedgerFunctionRole")


def test_alarm_topic_and_its_own_rotating_key_allow_only_stack_alarms_from_cloudwatch():
    r = _resources()
    assert "KmsMasterKeyId: !GetAtt AlertsKey.Arn" in r["AlertsTopic"]
    assert "EnableKeyRotation: true" in r["AlertsKey"]
    assert "Action: ['kms:Decrypt', 'kms:GenerateDataKey*']" in r["AlertsKey"]
    assert "cloudwatch.amazonaws.com" not in r["AuditKey"]
    assert "Action: 'sns:Publish'" in r["AlertsTopicPolicy"] and "Resource: !Ref AlertsTopic" in r["AlertsTopicPolicy"]
    for block in (r["AlertsKey"], r["AlertsTopicPolicy"]):
        assert "Service: cloudwatch.amazonaws.com" in block
        assert "'aws:SourceAccount': !Ref AWS::AccountId" in block
        assert "'aws:SourceArn': !Sub 'arn:${AWS::Partition}:cloudwatch:${AWS::Region}:${AWS::AccountId}:alarm:${AWS::StackName}-*'" in block


@pytest.mark.parametrize("name, metric", [
    ("LedgerRetryAlarm", "FailedInvokeEventCount"),
    ("LedgerRecoveryAlarm", "OnFailureDestinationDeliveredEventCount"),
    ("LedgerDestinationFailureAlarm", "DestinationDeliveryFailures"),
    ("LedgerBacklogAlarm", "IteratorAge"),
])
def test_ledger_alarms_are_connected_to_the_correct_metric_and_topic(name, metric):
    alarm = _resources()[name]
    assert "Namespace: AWS/Lambda" in alarm and f"MetricName: {metric}" in alarm
    assert "AlarmActions: [!Ref AlertsTopic]" in alarm and "DependsOn: AlertsTopicPolicy" in alarm
    assert "Period: 60" in alarm and "EvaluationPeriods: 1" in alarm
    assert "ComparisonOperator: GreaterThanOrEqualToThreshold" in alarm
    if metric == "DestinationDeliveryFailures":
        assert re.search(r"Name: FunctionName\s+Value: !Ref LedgerFunction", alarm)
    else:
        assert re.search(r"Name: EventSourceMappingUUID\s+Value: !Ref LedgerStreamMapping", alarm)
    assert ("Threshold: 300000" if metric == "IteratorAge" else "Threshold: 1") in alarm


def test_html_and_both_api_behaviours_apply_the_security_policy():
    r = _resources("web-template.yaml")
    distribution = r["Distribution"]
    default, routes = distribution.split("DefaultCacheBehavior:", 1)[1].split("CacheBehaviors:", 1)
    policy = "ResponseHeadersPolicyId: !Ref ResponseHeadersPolicy"
    assert "TargetOriginId: spa-s3-origin" in default and policy in default
    assert routes.count(policy) == 2 and "DefaultRootObject: index.html" in distribution
    for setting in ("FrameOption: DENY", "frame-ancestors 'none'", "script-src 'self'", "StrictTransportSecurity:"):
        assert setting in r["ResponseHeadersPolicy"]
