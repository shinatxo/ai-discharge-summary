"""
AI Discharge Summary Assistant - ledger consumer Lambda (Phase 2, slice 3).

This is the tamper-evidence half of ADR-002. The audit table (slice 1) is
hash-only and write-once, and its execution role (slice 2) has no DeleteItem -
but those are controls a sufficiently privileged principal could still work
around (disable PITR, rewrite an item via a wider policy, etc.). This function
provides a separate copy against which an audit change can be checked:

  DynamoDB Stream (every change event)  ->  THIS Lambda  ->  S3 Object Lock (WORM)

Every INSERT / MODIFY / REMOVE on the audit table emits a stream record. We copy
each record verbatim into an S3 bucket that has Object Lock enabled, so each
written object is immutable for its retention period - it cannot be overwritten
or deleted, not even by an admin (Compliance mode) or by normal principals
(Governance mode). A gap still requires reconciliation (ADR-014).

The writers enforce the hash-only audit contract (ADR-002). Ledger and recovery
copies preserve the original stream images. A hash checks integrity and cannot
establish whether an unexpected writer put sensitive text into a record.

The execution role (see infra/template.yaml) can do exactly:
  - read THIS table's stream            (GetRecords/GetShardIterator/DescribeStream)
  - s3:PutObject to the ledger bucket   (no Get, no Delete, no retention-bypass)
  - list the recovery bucket and write Lambda's failed-batch prefix (ADR-014)
  - use the audit key via DynamoDB for the stream, via S3 for encrypted writes
  - write to this function's own log group.
Note the deliberate absence of s3:DeleteObject, s3:PutObjectRetention and
s3:BypassGovernanceRetention: the writer itself cannot shorten or remove a lock.
"""

import hashlib
import json
import logging
import os
from datetime import datetime, timezone

import boto3
from botocore.exceptions import BotoCoreError, ClientError

REGION = os.environ.get("AWS_REGION", "eu-west-2")
LEDGER_BUCKET = os.environ["LEDGER_BUCKET_NAME"]
AUDIT_STREAM_ARN = os.environ["AUDIT_STREAM_ARN"]
LEDGER_SCHEMA_VERSION = int(os.environ.get("LEDGER_SCHEMA_VERSION", "1"))

logger = logging.getLogger()
logger.setLevel(logging.INFO)

# Reuse the client across warm invocations (created at import time).
_s3 = boto3.client("s3", region_name=REGION)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _object_key(record: dict, captured_at: datetime) -> str:
    """Build a unique, browsable S3 key for one stream record.

    The DynamoDB stream eventID is globally unique per change event, so it
    guarantees we never collide two different events onto one key. We also
    Hive-partition by date (year=/month=/day=) so the ledger is cheap to scan
    by period later (and friendly to Athena/S3 Select if we ever query it).
    """
    event_id = record["eventID"]
    return (
        "ledger/"
        f"year={captured_at:%Y}/month={captured_at:%m}/day={captured_at:%d}/"
        f"{captured_at:%Y%m%dT%H%M%S}Z_{event_id}.json"
    )


def _envelope(record: dict, captured_at: datetime) -> dict:
    """Wrap the raw stream record in a small, self-describing envelope.

    We keep the DynamoDB-typed images (Keys/NewImage/OldImage) VERBATIM rather
    than deserialising them - the faithful, byte-for-byte record is what makes
    the ledger evidentially useful.
    """
    ddb = record.get("dynamodb", {})
    return {
        "ledger_schema_version": LEDGER_SCHEMA_VERSION,
        "captured_at": captured_at.isoformat(),
        "event_id": record.get("eventID"),
        "event_name": record.get("eventName"),          # INSERT | MODIFY | REMOVE
        "aws_region": record.get("awsRegion"),
        "source_arn": record.get("eventSourceARN"),
        "sequence_number": ddb.get("SequenceNumber"),
        "approximate_creation_time": ddb.get("ApproximateCreationDateTime"),
        "size_bytes": ddb.get("SizeBytes"),
        "keys": ddb.get("Keys"),
        "new_image": ddb.get("NewImage"),
        "old_image": ddb.get("OldImage"),
    }


def lambda_handler(event, context):
    """Consume a batch of DynamoDB stream records and append each to the WORM
    ledger. Lambda retries from the earliest failed sequence, so a later
    success can appear more than once. Reconcile by source ARN and event ID.
    After exhaustion Lambda saves the original payload for recovery (ADR-014).
    """
    records = event.get("Records")
    # A manual replay must supply the decoded payload from this audit stream.
    # Reject a wrapper or a missing checkpoint instead of reporting success.
    if not isinstance(records, list) or not records:
        raise ValueError("ledger_expected_stream_records")
    for record in records:
        sequence = (record.get("dynamodb") or {}).get("SequenceNumber")
        if (record.get("eventSourceARN") != AUDIT_STREAM_ARN or not record.get("eventID")
                or not isinstance(sequence, str) or not sequence.isascii() or not sequence.isdecimal()):
            raise ValueError("ledger_invalid_stream_record")
    failures = []
    written = 0

    for record in records:
        seq = record["dynamodb"]["SequenceNumber"]
        try:
            captured_at = datetime.now(timezone.utc)
            envelope = _envelope(record, captured_at)
            body = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")

            # A self-check hash of exactly what we stored, surfaced as object
            # metadata - a cheap integrity anchor for later verification.
            body_hash = _sha256_bytes(body)

            _s3.put_object(
                Bucket=LEDGER_BUCKET,
                Key=_object_key(record, captured_at),
                Body=body,
                ContentType="application/json",
                # Object Lock requires an upload checksum. Request it explicitly
                # independently of the metadata digest used for reconciliation.
                ChecksumAlgorithm="SHA256",
                # Bucket default encryption (SSE-KMS via the CMK) and the bucket's
                # default Object Lock retention apply automatically - we do not
                # set retention per-object, so the writer can't choose a weaker
                # lock than the bucket policy mandates.
                Metadata={
                    "ledger-body-sha256": body_hash,
                    "event-id": str(record.get("eventID", "")),
                    "event-name": str(record.get("eventName", "")),
                },
            )
            written += 1
        except (ClientError, BotoCoreError) as exc:
            # Log the error class only (no record content), and mark THIS record
            # for retry. DynamoDB stream batches are ordered per shard, so we
            # report the failure and let Lambda redrive from this point.
            logger.error("ledger_put_failed: %s seq=%s", type(exc).__name__, seq)
            failures.append({"itemIdentifier": seq})

    logger.info(json.dumps({
        "event": "ledger_batch_complete",
        "records_in": len(records),
        "written": written,
        "failed": len(failures),
        "bucket": LEDGER_BUCKET,
    }))

    # The contract Lambda expects when ReportBatchItemFailures is enabled.
    return {"batchItemFailures": failures}
