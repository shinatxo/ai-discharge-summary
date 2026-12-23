# ADR-015 — Recovering failed audit ledger writes

## Status

Proposed on 15 December 2026. Implemented on the v2 branch for review. Deployment
and an end-to-end alert and recovery exercise remain outstanding.

Renumbered from ADR-014 on 18 December 2026 (CSO decision 35): PR #31 had already
published ADR-014 for protected facts.

## Context

The audit table stores generation metadata, idempotency receipts and review
decisions. Its stream supplies the independent Object Lock ledger. A permanent
write failure could exhaust five retries without leaving a copy to recover.
DynamoDB [retains stream records for up to 24 hours](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/Streams.html).
The latest table item alone cannot establish the old image of every change.

The review gate adds one `REV#` item per decision. Replaying a clinical decision
would create a new event and could change the review. Recovery must preserve the
original stream event and leave the application tables alone.

## Decision

```text
Audit table → DynamoDB Streams → Lambda mapping → ledger writer → S3 Object Lock
                                     │
                              retry or age limit
                                     ↓
                           S3 recovery bucket

Mapping and function metrics → CloudWatch alarms → encrypted SNS → confirmed recipient
```

Keep five retries, batch bisection and partial failure reporting. Set the record
age limit to 12 hours to allow an earlier recovery attempt during prolonged
invocation failures. A [partial failure can retry later successes](https://docs.aws.amazon.com/lambda/latest/dg/services-ddb-batchfailurereporting.html).
Use the stream ARN and event ID together to identify a change. Multiple object
versions can describe the same change.

Configure a separate [S3 failure destination](https://docs.aws.amazon.com/lambda/latest/dg/services-dynamodb-errors.html).
S3 retains the original batch in the invocation record. A queue or topic would
leave only metadata for these stream failures. The private versioned bucket
uses the audit KMS key and survives stack deletion. The writer can append under
`ledger/` in the locked bucket, write under `aws/lambda/` and list only the recovery
bucket. Both S3 grants require the stack account. There is no object read,
delete or retention bypass grant. The S3 key grant is restricted to the two
[Bucket Key encryption contexts](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucket-key.html).
The writer explicitly requests the [upload checksum for Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutObject.html).
[Lifecycle rules](https://docs.aws.amazon.com/AmazonS3/latest/userguide/lifecycle-expire-general-considerations.html)
expire current recovery objects after 30 days and noncurrent versions after one
day. Start recovery when alerted. This temporary copy has no Object Lock.

Enable the mapping's `EventCount` metrics. Follow
[Lambda's event delivery semantics](https://docs.aws.amazon.com/lambda/latest/dg/monitoring-metrics-types.html)
and [CloudWatch dimensions](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/SupportedMetricsForResourceTagsForTelemetry.html).
One failed event can trigger an alarm even when the function returned normally.

| Alarm suffix | Signal in a minute | First action |
| --- | --- | --- |
| `ledger-retry` | `FailedInvokeEventCount` ≥ 1 | Check failed sequences, throttling, IAM and S3/KMS errors. |
| `ledger-stream-behind` | Maximum `IteratorAge` ≥ 300,000 ms | Check mapping state and progress immediately. |
| `ledger-recovery-required` | `OnFailureDestinationDeliveredEventCount` ≥ 1 | Reconcile every affected recovery object. |
| `ledger-recovery-delivery-failed` | `DestinationDeliveryFailures` ≥ 1 | Rescue stream events before they expire. |

Give CloudWatch access to the SNS topic and a separate rotating customer-managed
key. Limit both policies to alarms in this stack, account and region under the
[SNS key policy guidance](https://docs.aws.amazon.com/sns/latest/dg/sns-key-management.html).
The alert path remains independent of the audit key. Configure `AlertEmail` or
another monitored subscription, confirm it and verify receipt of a test alarm
before relying on this path. An empty parameter creates no email subscription.

### Recovery runbook

1. Record the affected time range, stack, `LedgerStreamMappingId`,
   `AuditTableStreamArn` and `LedgerFunctionArn`. Check the mapping is enabled,
   the latest processing result, retries and dropped events. Restore the failed
   dependency. An alarm returning to OK does not establish that a gap closed.
2. If destination delivery failed, immediately use an authorised in-account
   stream reader to preserve affected shard records while they remain available.
   Check the whole affected time window, including adjacent shards around a split.
   Polling failures or a disabled mapping can leave no recovery object. If a
   sequence can no longer be recovered, record the gap and escalate to the
   service owner. Never invent an event from a current table snapshot.
3. For captured failures, use a separate authorised recovery session in the
   account. Match the object version in `LedgerFailureBucketName` under
   `aws/lambda/<mapping UUID>/<shard>/` to the function ARN, stream ARN and
   sequence range in its metadata. Decode the escaped `payload` in memory.
   Keep raw objects, records and images out of operator terminals, tickets and
   logs. Stop on an unexpected source, missing checkpoint, unknown schema,
   conflicting copy or suspected clinical text.
4. Reconcile every record against **all relevant versions** in `LedgerBucketName`.
   Partition dates are capture dates, so include later retries and previous
   recoveries. Verify each object's SHA-256 against `ledger-body-sha256`.
   Compare source ARN, event ID, sequence, operation, keys and both typed images.
   Check the audit writer's schema for each image, including the review
   record's `check_clean` rules. Record matching duplicates once.
5. Only after checking the gap, have the authorised recovery process invoke
   the ledger writer synchronously with a `Records` list containing **only the
   verified missing events**, in shard order. Preserve original IDs, numbers and
   images. Never send the raw S3 wrapper, replay a whole mixed batch, resubmit
   a review or change an audit row. Direct invocations have no mapping retries.
   Check function errors and `batchItemFailures`, then re-read ledger versions
   and verify each expected event before another attempt.
6. Close the incident only after reconciling the full window, checking new
   changes reach the ledger and confirming the alert route. Retain event IDs,
   sequence ranges, counts, object versions and verification results in the
   restricted incident record. Review the mapping and reconcile fresh audit
   changes routinely even when the stream is quiet. Missing metrics alone
   cannot distinguish an idle table from a stopped reader.

## Consequences

The recovery bucket, alert key, mapping metrics and alarms add cost if deployed.
The recovery and ledger buckets share the audit key, so a key failure can affect
both. The separate alert key and early intervention matter in that case.

The stream includes only the audit table. The recovery service preserves whatever
its writers stored. Hash checks establish consistency with the saved bytes.
They cannot establish that an unexpected writer excluded clinical text.
`tests/test_ledger_recovery.py` exercises invented generation, receipt and review
images, both failure classes, selective recovery and the template bindings.
Before release, use an approved isolated synthetic exercise to verify actual
Lambda destination writes, CloudWatch dimensions, SNS delivery, duplicate
handling and read-back from the locked ledger. No live exercise is implied by
the local tests.
