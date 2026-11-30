# Ethereum telemetry ingestion — PQ event family

Target contract: `eth.telemetry/0.2`.

This guide is for the collector/router and Xatu implementation. The [client contract](README.md), [schema](schema.json), and [examples](examples.json) define the canonical records. No receiver address or deployed ingestion support is assumed here.

## 1. Collection setup

Enable the family explicitly and configure the independent logs signal:

```sh
export OTEL_EXPORTER_OTLP_LOGS_ENDPOINT=http://otel-collector:4317
export OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=grpc
export OTEL_RESOURCE_ATTRIBUTES=eth.node.id=lighthouse-1
export OTEL_SERVICE_NAME=lighthouse-bn
# Append --telemetry-events=pq to the normal client command.
```

For HTTP protobuf, set protocol `http/protobuf` and the signal-specific endpoint including `/v1/logs`. Use standard `OTEL_EXPORTER_OTLP_LOGS_HEADERS`, compression, timeout and TLS settings; see the [exact enable/configuration contract](README.md#7-enablement-and-opentelemetry-mapping). Do not enable traces or ordinary-log forwarding merely to receive these events. The resource `service.instance.id` is a fresh process UUID; associated BN and VC instances share `eth.node.id`, not the UUID. Standard resource metadata may accompany these required fields.

The deployment needs to supply the receiver address, TLS/authentication configuration, and any batch/message-size limits. Please publish those settings with the rollout instructions. Receiving this stream must not require enabling general tracing. Neither exporter nor collector failure may block validator duties.

## 2. Reconstruct the canonical event

| Normalized JSON field | OTLP source |
| --- | --- |
| `event_name` | LogRecord EventName. No legacy event-name attribute fallback in 0.2. |
| `timestamp_unix_ns` | LogRecord Timestamp, converted to an exact decimal string. |
| `node_id` | Resource attribute `eth.node.id`. |
| `service_name` | Standard resource attribute `service.name`. |
| `process_id` | Standard resource attribute `service.instance.id`. |
| `schema_version` | Log attribute `eth.telemetry.schema_version`, exactly `eth.telemetry/0.2`. |
| `event_seq` | Log attribute `eth.telemetry.event_seq`, integer. |
| `context_id` | Log attribute `eth.telemetry.context_id`. |
| `mode` | Log attribute `eth.telemetry.mode`. |
| `data.<field>` | Each `pq.<field>` attribute, preserving its typed value. Strip **one** leading `pq.`; do not recursively rename or flatten nested keys. |

Body must be absent or a display string. It is not event data. Retain it separately if useful; do not parse it for measurements or include it in retry identity. Preserve nested timing/reference/workload objects and arrays as OTLP AnyValue maps/arrays, not JSON strings. Scalars are top-level attributes, for example `pq.reason`, `pq.member_count`, and `pq.output_proof_bytes`. There is no `pq.data` wrapper.

ObservedTimestamp and router arrival time may be retained as ingestion metadata, but never replace source timestamps. Preserve nanosecond decimal strings inside attributes; do not convert them through floating-point numbers. Preserve integer counts, lowercase hex IDs, explicit missing objects, array order and nested references. Reject duplicate keys in each attribute/map list rather than silently choosing one. Extra non-contract OTLP attributes can remain ingestion metadata; unknown `pq.*` payload attributes fail the strict PQ schema. `error.type` is derived from failure outcome/reason as defined by the client contract; check it without copying it into normalized `data`.

Resource `service.instance.id` equals the emitter's normalized `process_id`. A nested reference or timestamp may legitimately name another process, so do not rewrite its `process_id` to the emitter's UUID. Validate and resolve it as emitted. Preserve distinct node, service and process identities.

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

`pq.validation_batch` is conditional on real inseparable validation batches. Its absence from a client using only individually timed validation is expected, not export loss. Do not infer support from an event-name list alone; consult the client hook/applicability declaration.

The receiver does not require TraceId or SpanId. Human-log parsing is not an alternative encoding of this contract.

## 3. Validation, identity and delivery

Validate reconstructed records against [schema.json](schema.json), using JSON Schema Draft 2020-12 and UUID format checks. Schema validity alone does not prove the lifecycle rules hold: for example, admission/completion fields must agree, references must resolve, and counts/times must follow the documented semantics. Retain validation status and reasons. Keep unsupported versions or malformed records in a bounded diagnostic/quarantine path with visible rejection counters rather than silently counting them as accepted events.

Deduplicate retries by `(process_id, event_seq)`. An identical record is a retry; different content under the same key is a conflict and must be flagged rather than overwritten. Transport delivery order is not event order. A restarted process gets a new UUID.

Resolve context by `(process_id, context_id)` and operation/duty/plan references by their embedded `(process_id, id)`. Context can arrive after the event. Retain unresolved records and expose unresolved status; use bounded caches and durable storage rather than unbounded memory. An incomplete operation or duty remains unknown, not a success, failure or zero-duration sample inferred from absence.

Across nodes, join aggregates using chain identity (network plus genesis root/time), full gossip topic and gossip ID. Client revision, instrumentation configuration and context ID are not part of the cross-node message key. A failed publication may lack a gossip ID and must still be stored, but cannot participate in a message latency join. Several publishers of the same message make causal attribution ambiguous.

Retain `production`, `experiment` and `replay` separately. Default actual-duty reports to production. Do not pool different backend/caller/RPC timing scopes or incompatible traffic accounting scopes without labeling them.

## 4. Storage and analysis requirements

Xatu protobuf names, field numbers and table layouts are implementation choices. They must preserve the canonical record losslessly. A raw canonical representation plus typed, indexed columns is acceptable. At minimum, keep event/version/node/process/context identity, source time, sequence and mode readily queryable, with full typed event payload and ingestion/validation metadata retained.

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

Use the [Weaver registry and commands](REGISTRY.md) to live-check the exported event names and attributes. Continue to run the JSON Schema and lifecycle checks: structured `any` attributes need nested validation, and Weaver cannot prove timing hooks or causal relationships.

The repository's [validation result](validation.json) records the checks actually performed on fixtures and tooling only. It is not evidence that an OTLP-to-Xatu router or any client exporter has already passed these acceptance tests.

## 6. Version transition and future families

Version 0.2 is deliberately incompatible with `pq.measurement/0.1`. Old Lighthouse images through source commit `2fd31f14` emit the old structured Body format and use `--pq-measurement-otlp-endpoint`; this specification update does not modify those images. Keep old records labeled/quarantined separately until an explicit old-format ingestion path is chosen. Do not relabel them or silently guess a mapping. Dual-format exporter support is not required.

For rollout, coordinate new client images, the event enable switch, receiver protocol/auth settings and the router mapping. Test a real new-format record before enabling a fleet. Do not assume a published specification means the client or Xatu router has been upgraded.

The shared envelope and resource identity are usable by future registered `eth.cl.*` and `eth.el.*` families. Route by version and registered event name, then apply that family's schema. Unknown names must not be accepted as PQ data merely because the generic envelope validates. Preserve unknown families only through an explicit bounded/versioned intake policy.
