# Shared event envelope, clocks and export

The [envelope schema](../schemas/envelope.schema.json) defines the normalized JSON representation used for fixtures, validation and storage. Dispatch exact event names and wire versions to the matching family schema. Validating the envelope establishes only the shared shape. Use the [OTLP wire mapping](#wire-representation) to carry event data as typed attributes.

## Encoding and identity

Every event record has these required fields.

| Field | Type and meaning |
| --- | --- |
| `schema_version` | Literal `eth.telemetry/0.6`. |
| `event_name` | Registered event name. |
| `node_id` | Stable, operator-assigned logical node/group identity. For PQ, an associated BN and VC/prover share this value. |
| `service_name` | Nonempty service identity, mapped to standard `service.name`. Identify the client and role, for example `lighthouse-bn`. |
| `process_id` | UUID generated on each emitting process start. |
| `event_seq` | Nonnegative integer that increases within the process, assigned before export enqueue. |
| `context_id` | Nonempty string identifying an immutable context within that process. |
| `timestamp_unix_ns` | Source event time, a decimal string of UTC nanoseconds since Unix epoch. |
| `mode` | `production` for live gossip and actual duties. `experiment` and `replay` identify records from separate tooling and are excluded from actual-duty reports. |
| `data` | Event-specific object in normalized JSON. Each top-level field maps to a log attribute using its family prefix. |

The required process identity is a process-lifetime UUID mapped to standard `service.instance.id`. References and clock points retain `process_id` in normalized objects and identify the actual owning process. A local reference is `{process_id, id}`. Local IDs are never reused within a process.

Use `(process_id, event_seq)` to deduplicate export retries. Different payloads with the same key constitute a conflict. Transport delivery can be out of order.

## Source clocks and missing points

A captured timing point has the following shape.

```json
{"process_id":"11111111-1111-4111-8111-111111111111","unix_ns":"1800000000000000000","mono_ns":"1000000000"}
```

Capture UTC and monotonic time together at the stated source boundary. Monotonic time is nanoseconds from a fixed origin within that process. Use monotonic subtraction only for points with the same process identity. Native addons and language runtimes sharing a process ID must convert to the same monotonic origin; otherwise use a distinct clock/process identity. UTC is used for cross-process/node matching, with clock-offset/error/synchronization metadata from host monitoring. Flag clock errors and negative intervals, and retain the measured values.

Where the schema expects a timing point but no timestamp exists, use exactly one of:

- `{"missing":"not_reached"}`: execution had not reached the boundary as of the applicable observation or summary closure.
- `{"missing":"not_exposed"}`: the boundary may have occurred but this implementation cannot observe it.
- `{"missing":"not_applicable"}`: this path has no such boundary, such as individual execution timing for an inseparable batch.

## Summary capture

Capture `submitted` when work is presented to the named queue that dispatches this attempt's validation, including a worker that decodes before validating. Record the actual queue disposition in `admission` and its acceptance or refusal instant in `admission.at` when exposed. Immediate dispatch may share the execution start point. An inline path with no such queue uses `submitted={missing:"not_applicable"}` and `admission={outcome:"not_applicable"}`. A pending, unreached or refused admission precludes work dispatched by that queue. Keep earlier inline work and any actual decode points. Unavailable admission evidence can coexist with execution.

A dependency holding, pending or quarantine store reached during processing is downstream of the current attempt's admission boundary. Preserve the actual decision and completed work. Report `deferred` when work is retained for later processing, `dropped/queue_full` for observed discard due to capacity, or another actual disposition, such as an ignored duplicate. A handoff to the store can be submission for a real retry if it dispatches that retry's validation and its ownership is observed. Use the real retry's timing and identity. Downstream readiness alone creates no new validation attempt.

A successful send may return after the worker starts. It establishes `admission.outcome=accepted`. Use `at={missing:"not_exposed"}` when only the return from the send is observable and the acceptance instant is unavailable.

A known result can have an unavailable time. `pending` means known still pending, and `unknown` means the disposition is unavailable. Neither supplies a completion timestamp. A genuine first-observation reference stays resolvable even when its record is missing. Use `{missing:"not_exposed"}` for unavailable identity without creating a placeholder. The attempt and its independent observations remain valid.

For processing and publication, `closed.at` is actual summary closure and supplies occurrence. Close once from the definitive result visible at that opportunity, or mark existing observation expiry/interruption in `closed.cause`. Preserve work and loss accounting when observation ends.

## Publication capture

Capture application `handoff` before caller encoding/queues, and `invoked` immediately before the networking API. A local pre-call disposition uses `result.stage=local`. Capture the observed network API return or actual async callback. A successful API return is `accepted` at `stage=network`, even if the API can silently suppress a send. Apply the [PQ native disposition rules](pq.md#aggregate-publication) to an API return shared by Waggle acceptance and a stale no-op. Use `accepted_zero_recipients` when that return reports zero recipients and supplies no more specific disposition. Use `failed/no_peers` or `duplicate_suppressed/duplicate` only with direct evidence of the corresponding refusal or suppression. If the API reports a definite failure with no exposed cause, use `failed/other`. Use `unknown` when the disposition itself is unavailable at observation closure, with no completion point. An unavailable invocation or result timestamp can coexist with a known result. Record one reference per actual measured attempt.

For aggregate-specific native dispatch evidence and closure, see [PQ publication capture](pq.md#aggregate-publication). Declare ambiguous API returns in the network-result hook description and retain reported counts where the family has a count field. Exclude known suppression and accepted zero recipients from sender attribution. If an accepted return can hide suppression and lacks evidence distinguishing it from dispatch, qualify it as a candidate only where independent origin evidence supports that role. Exclude unresolved ambiguity from precise attribution. API acceptance alone gives no evidence of transmission or peer receipt.

## Common enable switch

All clients expose:

```text
--telemetry-events=pq
```

Use a case-sensitive, comma-separated list of registered selectors with no whitespace.

| Selector | Measurements |
| --- | --- |
| `pq` | All applicable [base PQ events](pq.md). |
| `orbit` | [Orbit proposal duties, packing and block signature verification](orbit.md). Independent of PQ and CL. |
| `wap` | [Waggle request, provider and suppression timing](wap.md). Requires `pq` in the same list. |
| `cl` | All five [CL object events](cl.md), including [native stage results](cl-stages.md). |
| `cl-ptc` | [PTC vote context, publication and receipt](cl-ptc.md). |
| `cl-attestation` | [Individual attestation timing and effective subnet history](cl-attestation.md). |
| `bandwidth` | The [traffic context and enabled optional bandwidth signals](bandwidth.md). |

Use `cl,orbit` for Orbit and native CL object timing. Use `pq,cl,bandwidth` to enable those three profiles and add `cl-ptc` for PTC timing or `cl-attestation` for individual attestation timing and subnet history. Omission disables the measurement hooks and export. Specify the option at most once. Duplicate option occurrences, empty values/items, unknown selectors and wildcards are startup configuration errors. Repeated selectors in one list are idempotent. Each supported measurement requires explicit enablement. Future registered families can reuse the envelope.

The two optional CL vote profiles also accept [explicit lists of slots within an epoch](cl.md#vote-slot-sampling). An enabled vote profile captures all slots by default.

This switch enables **measurement events only**. It must not implicitly enable general tracing, ordinary-log export, extra subnet subscriptions or observer proving experiments. Existing metrics are unaffected. `OTEL_*` variables configure transport/resources but do not, by themselves, enable these event hooks. Traces and ordinary application logs have their own switches. Trace sampling must not sample or suppress measurement events; queue/size/export losses remain explicitly counted.

## Standard exporter configuration

Use the standard OpenTelemetry Logs SDK/exporter configuration, independently of whether tracing is enabled. Prefer a batch log processor and the client's existing SDK setup for resource configuration, TLS/authentication, compression and retry handling. A logs provider/exporter is a separate signal from the trace provider; sharing setup does not require installing a tracing layer or forwarding ordinary log statements.

Example gRPC configuration (operator-supplied endpoint):

```sh
export OTEL_EXPORTER_OTLP_LOGS_ENDPOINT=http://otel-collector:4317
export OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=grpc
export OTEL_RESOURCE_ATTRIBUTES=eth.node.id=lighthouse-1
export OTEL_SERVICE_NAME=lighthouse-bn
# Append --telemetry-events=pq to the normal beacon-node command.
```

For OTLP/HTTP protobuf, use `OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=http/protobuf` and a signal-specific endpoint such as `http://otel-collector:4318/v1/logs`. A signal-specific HTTP endpoint is used as supplied; the general `OTEL_EXPORTER_OTLP_ENDPOINT` is a base URL with standard signal path derivation. Never apply the old gRPC-only no-path restriction to HTTP endpoints.

The portable configuration contract follows the [OTLP exporter specification](https://opentelemetry.io/docs/specs/otel/protocol/exporter/):

| Setting | Behavior |
| --- | --- |
| `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` / `OTEL_EXPORTER_OTLP_ENDPOINT` | Signal-specific value takes precedence; otherwise SDK defaults apply. Use an explicit endpoint in deployment manifests. |
| `OTEL_EXPORTER_OTLP_LOGS_PROTOCOL` / `OTEL_EXPORTER_OTLP_PROTOCOL` | Signal-specific value takes precedence. `grpc` and `http/protobuf` are the defined choices here. If unset, this contract chooses `grpc` to avoid language-specific defaults. |
| `OTEL_EXPORTER_OTLP_LOGS_HEADERS` / `OTEL_EXPORTER_OTLP_HEADERS` | Standard header configuration/encoding, including deployment authentication. Never export or log secret values. |
| `OTEL_EXPORTER_OTLP_LOGS_COMPRESSION` / `OTEL_EXPORTER_OTLP_COMPRESSION` | Standard compression setting; support `gzip` where enabled, no compression when unset. |
| `OTEL_EXPORTER_OTLP_LOGS_TIMEOUT` / `OTEL_EXPORTER_OTLP_TIMEOUT` | Standard export timeout in milliseconds. Applies off the duty path, not as permission to block a duty. |
| `OTEL_EXPORTER_OTLP_LOGS_CERTIFICATE`, `..._CLIENT_CERTIFICATE`, `..._CLIENT_KEY` and general counterparts | Standard trust/mTLS configuration when supported; preserve normal certificate verification. |
| `OTEL_RESOURCE_ATTRIBUTES` | Supplies stable `eth.node.id` and optional deployment resource attributes. Missing/empty `eth.node.id` is a configuration error when these events are enabled. |
| `OTEL_SERVICE_NAME` | Supplies `service.name`; otherwise the client provides a documented client/role default. |

Clients must document their SDK version, enabled transport features and supported configuration. Both transport protocols are deployment options, not a claim that every pinned SDK already supports both. Implementations must support `grpc`; they should also support `http/protobuf`. These guarantees apply to the event export path even if the existing tracing configuration is narrower. If a requested protocol, compression or TLS/auth option is unsupported, fail configuration clearly rather than silently ignoring it. A locally configured Collector may bridge missing transport features. An unavailable collector must not prevent node startup or block duties. Follow standard endpoint precedence/path rules and validate malformed configuration at startup.

Generate `service.instance.id` once at process startup and use it as `process_id` throughout the measurement stream. It must change on restart and be shared by this process's event-producing components. A static `service.instance.id` supplied through resource configuration must not override it; warn without printing unrelated secret configuration. Do not confuse it with `process.pid`. Keep `eth.node.id` stable and shared across associated BN/VC processes; their instance UUIDs remain distinct.

## Wire representation

Export through OTLP LogsService using **LogRecord EventName**, without requiring TraceId or SpanId. No legacy event-name attribute fallback is defined in version 0.6. Use default SeverityNumber `INFO` (9); producers may use `ERROR` (17) for a recorded local operation failure. Do not define a contract-specific SeverityText. Body may be absent or an optional human-readable display string; it must contain no structured event payload and is not used for calculations or retry identity.

| Normalized field | OTLP location |
| --- | --- |
| `event_name` | LogRecord EventName. |
| `timestamp_unix_ns` | LogRecord Timestamp. ObservedTimestamp is independently populated by the observing SDK/collector; it never replaces source time. |
| `node_id` | Resource attribute `eth.node.id`. |
| `service_name` | Standard resource attribute `service.name`. |
| `process_id` | Standard resource attribute `service.instance.id`. |
| `schema_version` | String log attribute `eth.telemetry.schema_version`, exactly `eth.telemetry/0.6`. |
| `event_seq` | Integer log attribute `eth.telemetry.event_seq`. |
| `context_id` | String log attribute `eth.telemetry.context_id`. |
| `mode` | String log attribute `eth.telemetry.mode`. |
| each `data.<field>` | Family-specific log attribute with the same typed value. Flat scalars remain scalars, and structured references, timing points, workload objects, missing values and ordered arrays remain OTLP AnyValue maps/arrays. |

Dispatch by exact event name and wire version to the matching schema before accepting the normalized record. Prefix each top-level payload field once on export and strip that prefix once on intake. Preserve nested names and types. Reject duplicate attribute and map keys, undeclared payload fields, payload wrappers and JSON strings in place of structured values. Keep other transport metadata separate.

| Registered records | Payload prefix | Schema |
| --- | --- | --- |
| Registered PQ events | `pq.` | [PQ](../schemas/pq.schema.json) |
| Orbit proposer and verifier events | `eth.orbit.` | [Orbit](../schemas/orbit.schema.json) |
| CL object lifecycle and native stages | `eth.cl.` | [CL](../schemas/cl.schema.json) |
| `eth.cl.traffic_context`, `eth.cl.traffic_object_bytes` | `eth.cl.traffic.` | [Bandwidth](../schemas/bandwidth.schema.json) |

Use a documented instrumentation scope name/version. Register future families before enablement.

### Failure attribute

Export the first matching actual failure as `error.type` outside normalized data. Observation expiry, unavailable results and ordinary cancellation alone omit it.

<!-- BEGIN GENERATED OTLP ERROR TYPE -->

Tested reference decision [`PROCESSING_FAILURES`](../tools/otlp.py#L33) and [`FAILURES`](../tools/otlp.py#L34) and [`error_type`](../tools/otlp.py#L57).

```python
PROCESSING_FAILURES = {"rejected", "error", "dropped", "decode_error"}


FAILURES = {
    "eth.orbit.duty_completed": ((None, "outcome", {"failed", "missed_deadline"}, "reason"),),
    "eth.orbit.proposal_attempt": ((None, "outcome", {"failed"}, "reason"),),
    "eth.orbit.block_verification": ((None, "outcome", {"invalid", "failed"}, "reason"),),
    "eth.cl.object_stage": ((None, "outcome", {"invalid", "error"}, "reason"),),
    "eth.cl.object_publication": (("result", "outcome", {"failed"}, "reason"),),
    "pq.aggregate_receive_incomplete": ((None, "outcome", {"failed", "expired"}, "reason"),),
    "pq.aggregate_publication": (("result", "outcome", {"failed"}, "reason"),),
    "eth.cl.object_processed": (
        (None, "outcome", PROCESSING_FAILURES, "reason"),
        ("admission", "outcome", {"rejected"}, "reason"),
    ),
    "pq.aggregate_processed": (
        (None, "pool_outcome", {"error"}, "pool_reason"),
        (None, "outcome", PROCESSING_FAILURES, "reason"),
        ("admission", "outcome", {"rejected"}, "reason"),
    ),
    "pq.validation_batch": ((None, "outcome", {"failed"}, "reason"),),
    "pq.operation_completed": ((None, "outcome", {"failed", "expired"}, "reason"),),
    "pq.duty_completed": ((None, "outcome", {"failed", "unavailable", "missed_deadline"}, "reason"),),
}


def error_type(record):
    data = record["data"]
    for scope, field, failures, reason_field in FAILURES.get(record["event_name"], ()):
        result = data if scope is None else data[scope]
        outcome = result.get(field)
        if outcome in failures:
            reason = result.get(reason_field)
            return reason if reason and reason != "none" else outcome
    return None
```

<!-- END GENERATED OTLP ERROR TYPE -->

## Bounded collection and delivery

Reuse SDK batching rather than writing a second bespoke transport when practical, but verify behavior in the pinned SDK. SDK defaults do not establish conformance. Admission and summary state must be bounded, record size/depth bounded, and queue exhaustion must drop/count records instead of waiting for export. Constructing attributes and accessing internal locks still has a cost on the calling thread; test it. Configure attribute count/value limits so required fields are not silently truncated. If a complete record cannot be admitted without truncation, drop it and count the loss.

Apply the [exporter-health contract](exporter-health.md) to every emitting process, including its structured acknowledgement and loss accounting rules. Retain the original deduplication IDs on retries. Preserve completed traffic windows and results before the bounded exporter shutdown drain.

The router reconstructs the normalized record before JSON Schema and lifecycle validation. It preserves IDs, exact timestamps and context references. Additional OTel transport/resource metadata and display Body are stored separately, not inserted into the strict event payload. Xatu protobuf field numbering is a transport detail; round-trip the normalized record without loss. No attributes are added to gossip messages.

## Registry and family validation

The [Weaver registry](../registry/) defines shared metadata/resources, PQ, Orbit and CL events, the bandwidth context event and metrics. It is an experimental community registry. Its version is separate from the event wire version.

Scalar types and event-attribute requirements are registered. Maps and arrays use `any` in Weaver 0.28. The matching JSON Schema and family rules remain required for nested structure, conditional fields, ranges and lifecycle checks. See [tooling](../guides/tooling.md) for registry checks, generation and live OTLP fixture checks. See the [wire 0.6 migration guide](../guides/migrating-to-wire-0.6.md) for versioned intake.
