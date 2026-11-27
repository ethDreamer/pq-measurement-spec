# PQ measurement ingestion guide

Target contract: `pq.measurement/0.1-draft3`.

This guide is for the collector/router and Xatu implementation. The [client contract](README.md), [schema](schema.json), and [examples](examples.json) define the canonical records. No receiver address or deployed ingestion support is assumed here.

## 1. Collection setup

All clients use:

```text
--pq-measurement-otlp-endpoint <URL>
```

This enables only PQ measurement events. The common transport is OTLP/gRPC LogsService. `http://` means plaintext and `https://` means TLS; the endpoint includes a host and port. Clients may send to a local OpenTelemetry Collector that forwards to the central service. Ordinary logs and traces are independent and are not required.

The deployment needs to supply the receiver address, TLS/authentication configuration, and any batch/message-size limits. Please publish those settings with the rollout instructions. Receiving this stream must not require enabling general tracing. Neither exporter nor collector failure may block validator duties.

## 2. Reconstruct the canonical event

| Canonical JSON field | OTLP source |
| --- | --- |
| `event_name` | LogRecord EventName, with `pq.event_name` log attribute as the compatibility fallback. If both are present, they must agree. |
| `timestamp_unix_ns` | LogRecord Timestamp, converted to an exact decimal string. |
| `node_id` | Resource attribute `pq.node_id`. |
| `process_id` | Resource attribute `pq.process_id`. |
| `schema_version` | Log attribute `pq.schema_version`. |
| `event_seq` | Log attribute `pq.event_seq`, integer. |
| `context_id` | Log attribute `pq.context_id`. |
| `mode` | Log attribute `pq.mode`. |
| `data` | LogRecord Body, a structured map with nested maps and arrays. |

ObservedTimestamp and router arrival time may be retained as ingestion metadata, but never replace source timestamps. Preserve nanosecond decimal strings inside the body; do not convert them through floating-point numbers. Preserve integer counts, lowercase hex IDs, explicit missing objects, array order and nested references. Extra OTLP transport attributes may remain ingestion metadata; do not insert them into the strictly validated canonical object.

The ten event names are:

- `pq.context`
- `pq.aggregate_received`
- `pq.aggregate_processed`
- `pq.aggregate_published`
- `pq.validation_batch`
- `pq.operation_admitted`
- `pq.operation_completed`
- `pq.duty_scheduled`
- `pq.duty_completed`
- `pq.aggregate_traffic`

The receiver does not require TraceId or SpanId. Human-log parsing is not an alternative encoding of this contract.

## 3. Validation, identity and delivery

Validate reconstructed records against [schema.json](schema.json), using JSON Schema Draft 2020-12 and UUID format checks. Schema validity alone does not prove the lifecycle rules hold: for example, admission/completion fields must agree, references must resolve, and counts/times must follow the documented semantics. Retain validation status and reasons. Keep unsupported versions or malformed records in a bounded diagnostic/quarantine path with visible rejection counters rather than silently counting them as accepted events.

Deduplicate retries by `(process_id, event_seq)`. An identical record is a retry; different content under the same key is a conflict and must be flagged rather than overwritten. Transport delivery order is not event order. A restarted process gets a new UUID.

Resolve context by `(process_id, context_id)` and operation/duty/plan references by their embedded `(process_id, id)`. Context can arrive after the event. Retain unresolved records and expose unresolved status; use bounded caches and durable storage rather than unbounded memory. An incomplete operation or duty remains unknown, not a success, failure or zero-duration sample inferred from absence.

Across nodes, join aggregates using chain identity (network plus genesis root/time), full gossip topic and gossip ID. Client revision, instrumentation configuration and context ID are not part of the cross-node message key. A failed publication may lack a gossip ID and must still be stored, but cannot participate in a message latency join. Several publishers of the same message make causal attribution ambiguous.

Retain `production`, `experiment` and `replay` separately. Default actual-duty reports to production. Do not pool different backend/caller/RPC timing scopes or incompatible traffic accounting scopes without labeling them.

## 4. Storage and analysis requirements

Xatu protobuf names, field numbers and table layouts are implementation choices. They must preserve the canonical record losslessly. A raw canonical representation plus typed, indexed columns is acceptable. At minimum, keep event/version/node/process/context identity, source time, sequence and mode readily queryable, with full body and ingestion/validation metadata retained.

Preserve the distinction between an omitted optional field, explicit `{missing: ...}`, and a measured zero. Do not default missing byte counts, timestamps or durations to zero. Only subtract monotonic timestamps sharing the same clock/process identity. Cross-node wall-clock intervals require the host clock-offset/error data; retain negative or uncertain intervals as flagged data rather than clamping them.

For `pq.aggregate_traffic`, retain all ten ordered 100 ms buckets. Each batch represents one second for one topic. If flattening, retain the original event key and bucket index so retries cannot duplicate counts. Traffic `window_start` and envelope close timestamps are nominal boundary labels derived from one paired UTC/monotonic anchor, not actual timer wakeup samples. The encoded UTC-minus-monotonic offset stays fixed over that observer/process lifetime. Use host clock metadata to flag uncertainty/steps, and never substitute collector arrival time. Derive bucket times from `window_start` and index; do not spread the total uniformly across the second. Do not expand a missing interval into zero traffic or add these payload counts to overlapping cumulative/network counters.

Traffic RX includes decoder-delivered duplicate/invalid publish copies; frames rejected before topic/payload decoding are outside the attributed scope. Traffic TX counts successful per-peer queue handoffs, even if they later expire or fail delivery. Failed enqueue attempts do not count. Keep these payload-copy totals distinct from interface bytes and confirmed deliveries.

Maintain separate receiver/router rejection, loss, retry and lag metrics. These complement client export-loss counters. Provide a node/time mapping to existing host and traffic metrics; this stream does not replace them.

## 5. Acceptance and rollout

Before accepting production measurements:

1. Encode the canonical examples into OTLP and round-trip them through the router/Xatu path without changing types, timestamps, IDs, missing values or arrays.
2. Check valid/invalid records in [conformance-shapes.json](conformance-shapes.json), then the lifecycle and arithmetic cases in [conformance-cases.json](conformance-cases.json).
3. Test duplicate delivery, conflicting keys, out-of-order context, restart, unsupported versions, unavailable collector and partial/lost traffic windows.
4. Confirm queries can join one admitted/completed operation, one duty and its selected result, and a publication/receipt pair across two clients using a real signed-message fixture. The illustrative example gossip IDs do not establish real client interoperability.
5. Pilot collection on a few nodes and compare enabled/disabled overhead, exported volume, losses and ingestion lag before expanding coverage.

The repository's [validation result](validation.json) records local schema/arithmetic checks only. It is not evidence that an OTLP-to-Xatu router or any client exporter has already passed these acceptance tests.
