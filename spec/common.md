# Shared event envelope, clocks and export

The [envelope schema](../schemas/envelope.schema.json) defines the normalized JSON representation used for fixtures, validation and storage. Dispatch exact event names and wire versions to the matching family schema. Validating the envelope establishes only the shared shape. Use the [OTLP wire mapping](#wire-representation) to carry event data as typed attributes.

## Encoding and identity

Every event record has these required fields.

| Field | Type and meaning |
| --- | --- |
| `schema_version` | Literal `eth.telemetry/0.4`. |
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

## Publication capture

Application handoff is submission to dissemination. Capture invocation immediately before the networking API call. Caller encoding and queues precede invocation. Library encoding and queues follow it. Capture the result at the API return or its actual asynchronous result callback. A successful application enqueue supplies no API result. Library acceptance proves neither transmission nor peer receipt. Give each measured publication its own reference.

## Common enable switch

All clients expose:

```text
--telemetry-events=pq
```

Use a case-sensitive, comma-separated list of registered selectors with no whitespace.

| Selector | Measurements |
| --- | --- |
| `pq` | All applicable [PQ events](pq.md). |
| `cl` | All five [CL object events](cl.md), including [native stage results](cl-stages.md). |
| `bandwidth` | The [traffic-context event and gossip metrics](bandwidth.md). |

Use `pq,cl,bandwidth` for all three. Omission disables the measurement hooks and export. Specify the option at most once. Duplicate option occurrences, empty values/items, unknown selectors and wildcards are startup configuration errors. Repeated selectors in one list are idempotent. Each supported family requires explicit enablement. Future registered families can reuse the envelope.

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

Export through OTLP LogsService using **LogRecord EventName**, without requiring TraceId or SpanId. No legacy event-name attribute fallback is defined in version 0.4. Use default SeverityNumber `INFO` (9); producers may use `ERROR` (17) for a recorded local operation failure. Do not define a contract-specific SeverityText. Body may be absent or an optional human-readable display string; it must contain no structured event payload and is not used for calculations or retry identity.

| Normalized field | OTLP location |
| --- | --- |
| `event_name` | LogRecord EventName. |
| `timestamp_unix_ns` | LogRecord Timestamp. ObservedTimestamp is independently populated by the observing SDK/collector; it never replaces source time. |
| `node_id` | Resource attribute `eth.node.id`. |
| `service_name` | Standard resource attribute `service.name`. |
| `process_id` | Standard resource attribute `service.instance.id`. |
| `schema_version` | String log attribute `eth.telemetry.schema_version`, exactly `eth.telemetry/0.4`. |
| `event_seq` | Integer log attribute `eth.telemetry.event_seq`. |
| `context_id` | String log attribute `eth.telemetry.context_id`. |
| `mode` | String log attribute `eth.telemetry.mode`. |
| each `data.<field>` | Family-specific log attribute with the same typed value. Flat scalars remain scalars, and structured references, timing points, workload objects, missing values and ordered arrays remain OTLP AnyValue maps/arrays. |

Dispatch by exact event name and wire version to the matching schema before accepting the normalized record. Prefix each top-level payload field once on export and strip that prefix once on intake. Preserve nested names and types. Reject duplicate attribute and map keys, undeclared payload fields, payload wrappers and JSON strings in place of structured values. Keep other transport metadata separate.

| Registered records | Payload prefix | Schema |
| --- | --- | --- |
| Registered PQ events | `pq.` | [PQ](../schemas/pq.schema.json) |
| CL object lifecycle and native stages | `eth.cl.` | [CL](../schemas/cl.schema.json) |
| `eth.cl.traffic_context` | `eth.cl.traffic.` | [Traffic context](../schemas/bandwidth.schema.json) |

Use a documented instrumentation scope name/version. Register future families before enablement.

### Failure attribute

Derive `error.type` from the recorded outcome and bounded reason. Keep it outside normalized data and omit it when the function returns `None`.

<!-- BEGIN GENERATED OTLP ERROR TYPE -->

Tested reference decision [`FAILURES`](../tools/otlp.py#L23) and [`error_type`](../tools/otlp.py#L35).

```python
FAILURES = {
    "eth.cl.object_stage": ("outcome", {"invalid", "error", "cancelled"}),
    "eth.cl.object_published": ("outcome", {"failed", "not_observed"}),
    "eth.cl.object_processed": ("outcome", {"rejected", "decode_error", "error", "dropped", "expired", "cancelled"}),
    "pq.aggregate_processed": ("validation_outcome", {"rejected", "error", "dropped", "expired", "cancelled"}),
    "pq.aggregate_published": ("outcome", {"failed"}),
    "pq.validation_batch": ("outcome", {"failed", "cancelled"}),
    "pq.operation_completed": ("outcome", {"failed", "expired", "cancelled", "discarded_late"}),
    "pq.duty_completed": ("outcome", {"failed", "unavailable", "missed_deadline"}),
}


def error_type(record):
    field, failures = FAILURES.get(record["event_name"], ("outcome", set()))
    outcome = record["data"].get(field)
    if record["event_name"] == "pq.aggregate_processed" and record["data"].get("pool_outcome") == "error":
        reason = record["data"].get("reason")
        return reason if reason and reason != "none" else "pool_error"
    if outcome not in failures:
        return None
    reason = record["data"].get("reason")
    return reason if reason and reason != "none" else outcome
```

<!-- END GENERATED OTLP ERROR TYPE -->

## Bounded collection and delivery

Reuse SDK batching rather than writing a second bespoke transport when practical, but verify behavior in the pinned SDK. SDK defaults do not establish conformance. Admission and summary state must be bounded, record size/depth bounded, and queue exhaustion must drop/count records instead of waiting for export. Constructing attributes and accessing internal locks still has a cost on the calling thread; test it. Configure attribute count/value limits so required fields are not silently truncated. If a complete record cannot be admitted without truncation, drop it and count the loss.

Apply the [exporter-health contract](exporter-health.md) to every emitting process, including its structured acknowledgement and loss accounting rules. Retain the original deduplication IDs on retries. Preserve completed traffic windows and results before the bounded exporter shutdown drain.

The router reconstructs the normalized record before JSON Schema and lifecycle validation. It preserves IDs, exact timestamps and context references. Additional OTel transport/resource metadata and display Body are stored separately, not inserted into the strict event payload. Xatu protobuf field numbering is a transport detail; round-trip the normalized record without loss. No attributes are added to gossip messages.

## Registry and family validation

The [Weaver registry](../registry/) defines shared metadata/resources, PQ and CL events, the bandwidth context event and gossip metrics. It is an experimental community registry. Its version is separate from the event wire version.

Scalar types and event-attribute requirements are registered. Maps and arrays use `any` in Weaver 0.28. The matching JSON Schema and family rules remain required for nested structure, conditional fields, ranges and lifecycle checks. See [tooling](../guides/tooling.md) for registry checks, generation and live OTLP fixture checks. See the [wire 0.4 migration guide](../guides/migrating-to-wire-0.4.md) for versioned intake.
