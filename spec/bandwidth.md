# Optional bandwidth profile

**Registry 0.9.0 · event wire `eth.telemetry/0.4` · 2 December 2026**

This profile measures the **encoded gossip payload copies a node receives and hands to outbound peer buffers**, by a small set of categories, as two cumulative OpenTelemetry counters. It adds no network subscriptions or protocol messages and schedules no proving work.

These are application/network-library accounting boundaries, **not packet transmission, socket delivery, physical-wire bandwidth or end-to-end dissemination**. Use independent interface/shaper/queue collection (for example Brakebear) to study actual capacity and congestion. Never add those two views together or interpret their difference as measured control overhead.

Publication defines a contract, not evidence of implemented hooks or live coverage. The current cross-client hook gaps are listed in [BANDWIDTH_HOOKS.md](../guides/implementing-bandwidth.md).

## Enablement, events and compatibility

Use the common selector `--telemetry-events=bandwidth`, independently or as `--telemetry-events=pq,cl,bandwidth`. It selects exactly:

| Signal | Name | Purpose |
| --- | --- | --- |
| Event | `eth.cl.traffic_context` | Immutable chain, deployment and actual traffic-hook coverage. |
| Metric | `eth.cl.gossip.io` | Encoded payload bytes per category/representation/direction. |
| Metric | `eth.cl.gossip.messages` | Payload copies or partial units per category/representation/direction. |
| Metric | `eth.cl.gossip.capture.dropped` | Capture loss, only from clients whose capture path can lose increments. |

The context uses the existing OTLP Logs endpoint/protocol/authentication configuration and [exporter-health requirements](exporter-health.md). The metrics use the standard OTLP metrics exporter, configured with `OTEL_EXPORTER_OTLP_METRICS_*` (general `OTEL_EXPORTER_OTLP_*` fallback), and the same resource attributes as the logs exporter: `service.name`, `service.instance.id` (the process UUID) and `eth.node.id`. Do not implicitly enable tracing, the other profiles, a supernode role or all-subnet subscriptions. `cl` still selects its five object lifecycle/native-stage events; neither `cl` nor `pq` implicitly selects this profile. Absence of this selector means no bandwidth records or high-resolution accounting work.

The shared envelope, resource identity, event sequence and Body rules are unchanged. Dispatch the context to [bandwidth.schema.json](../schemas/bandwidth.schema.json), not `schemas/cl.schema.json`. Traffic contexts describe only the `eth.cl.gossip.*` metrics of the same process. A single emitting process shares its instance UUID and event-sequence allocator across all selected profiles, but uses distinct context IDs for their separate context kinds. Repeating `(process_id,event_seq)` with changed content is a conflict. Re-exporting an immutable context uses a new sequence number and unchanged context ID/data.

**OTLP mapping:** each top-level `data.<field>` becomes an `eth.cl.traffic.<field>` log attribute on the context. Nested maps/arrays stay typed AnyValues. Body is absent or a display string; no structured payload goes into it. The narrower payload prefix avoids overloading attributes from the object-lifecycle family. There is no `error.type` on the context.

Package **0.8.0** replaces the 0.7.0 `eth.cl.traffic` bucket record with the metrics above and removes the context's clock, window and legacy-aggregate fields. That release kept wire `eth.telemetry/0.3`. Registry **0.9.0** moves the traffic-context event to `eth.telemetry/0.4` with unchanged payload semantics; see [the migration guide](../guides/migrating-to-wire-0.4.md). The counters themselves are unchanged OTel Metrics and have no event sequence, context ID or `eth.telemetry.schema_version` requirement. Deploy receiver/schema/storage support before enablement. An older receiver may acknowledge unsupported names and discard them; acceptance is not evidence of storage. No published collector implementation or migration number is assumed here.

## Scope and descriptors

Every context contains a fixed ordered list of descriptors. IDs are contiguous integers starting at zero, at most 16. Each descriptor direction with status `observed` is exported as one series of each metric; other directions export no series. Group topics/subnets/fork digests into fixed categories; do not export a series per topic, peer, validator, message or slot.

Exactly one `complete_payload` descriptor is required for each category:

| Category | Included payloads |
| --- | --- |
| `attestation` | Individual attestation gossip on the subnets actually handled by the node. |
| `aggregate` | Signed aggregate-and-proof gossip. |
| `beacon_block` | Complete signed beacon-block gossip. |
| `execution_payload_envelope` | Complete signed execution-payload-envelope gossip. |
| `data_availability` | Complete blob/data-column gossip. |
| `other_cl_gossip` | Other recognized CL gossip: sync messages/contributions, slashings, exits and light-client updates. |

Recognize registered topic grammar using the actual network/fork configuration; unknown/malformed topics are outside attributed scope and must not create dynamic labels. Count copies decoded from recognized topics even when the peer is unsubscribed or subsequently rejected. The node need not receive all network topics. If a category/path does not exist under this configuration, declare it `not_applicable`; if it exists but cannot be observed, declare `not_exposed`. Neither emits a series, and neither is a healthy zero.

The initial protocol enum is `gossipsub`. Descriptor identity is `(category,representation)`; overlapping descriptors, including separate compressed and uncompressed views of the same copies, are forbidden. Complete payload encoding is `snappy` or `uncompressed`, according to the bytes actually exposed. Different byte representations must not be pooled as equivalent measurements. A context must not combine differently encoded copies in one descriptor; unsupported alternate paths are a coverage gap until a future descriptor extension defines a nonoverlapping partition.

When a configured DA partial-message extension is active, include **both** additional `data_availability` descriptors: `partial_body` and `partial_metadata`, encoding `opaque`. They are distinct from complete payloads. If hooks are missing, keep those descriptors with explicit unavailable capabilities in the context; do not omit the active partial path. When no such extension is active, omit both. Thus the initial contract uses six or eight descriptors; the 16 bound leaves room for separately reviewed future extensions, not arbitrary new categories.

For complete messages, one unit is one actual per-peer publish payload. For partial bodies, one unit is one nonempty opaque body field in an actual partial-message entry. For metadata, one unit is one present metadata field/entry, including an empty-but-present field when the transport exposes presence. Count its existing encoded content length, excluding its enclosing field tag/length prefix. If raw content length/presence is not exposed without reserialization, declare that path unavailable. Do not charge the reconstructed full object's size or create a complete-copy observation on local reassembly. Metadata-only exchanges are included. Duplicate and retransmitted payloads are counted again when crossing the boundary; this profile does not classify individual copies as duplicates.

Ordinary Gossipsub control messages, req/resp, discovery, framing, encryption and transport retransmissions are outside these payload counters. A cached IWANT response **containing a publish payload** is included; the IWANT request itself is not. Future announce/pull, SEACAST or WOOF control/repair accounting requires concrete protocol extensions before claiming equivalent attribution. Independent interface collection still sees the traffic crossing its boundary, including otherwise unattributed traffic.

## Exact RX/TX boundaries

**RX:** count each decoded complete publish/partial payload at the networking library, before subscription/peer filtering, deduplication and application validation. Include decoded invalid and repeated messages. A completely undecodable or rejected oversized frame cannot reliably be attributed; it is outside scope. The callback may follow an internal decoder-to-router dispatch queue, but must precede the stated filters. Capture callback monotonic time once and declare the queue/delay in `dispatch_before_hook`. This profile does not claim all clients expose identical physical-arrival clocks. A callback after dedup/filtering is not a conforming substitute; mark unavailable until a suitable hook exists.

**TX:** count separately for each peer only after successful local outbound queue/buffer acceptance, including local publication, forwarding and cached retransmission. Failed admission, stopped/missing peers and payloads never enqueued contribute nothing. A later expiry/disconnection/write failure does not undo an accepted handoff. For a batch/split RPC, count only the accepted sub-batches and their actual payloads. Count neither intended fanout nor the number of publish API calls. Callback-before-write and socket-write-completion are not substitutes for accepted-buffer semantics.

Direct-write stacks must name and test an equivalent local acceptance boundary that excludes immediate rejection. Until that is established, declare TX `not_exposed`; retain separate attempted/write-completion diagnostics outside this profile if useful. This is currently a focused Teku/Netty implementation question, not permission to claim its existing send callback is conforming.

Use existing payload byte slices/lengths. No telemetry-only serialization, compression, decompression, hashing, decoding or per-copy export. Preserve encode-once broadcasts and existing queue behavior. Hook semantics include every active complete/partial path the descriptor claims; partial coverage cannot be reported as full observed coverage. Count capture drops in `eth.cl.gossip.capture.dropped`; never subtract them or substitute estimates.

## Context fields and lifecycle

`traffic_context` requires:

- Chain: `network`, `genesis_validators_root`, `genesis_time_unix_ns`, positive `slot_duration_ns`.
- Implementation: `client_version`, `network_library_revision`, `instrumentation_revision` identifying the actual code/contract used. If a revision is unknown, explicitly say `unknown`; it is not a conformance proof.
- `deployment_ref` and `subscription_config_ref`: stable, resolvable references to the deployment/service mapping and actual role/subscription policy. A literal `unknown` denotes an unavailable source and prevents analysis from assuming matched cohorts. Never put credentials or unbounded configuration text in these fields.
- Ordered `descriptors`.

Every descriptor has `rx` and `tx` capability objects: `{status,hook,dispatch_before_hook}`. Status is `observed`, `not_exposed` or `not_applicable`; `hook` names the actual code boundary or reason unavailable, and `dispatch_before_hook` names any preceding dispatch/buffering or explicitly `none`/`unknown`. No stack traces or per-peer values. `observed` is only permitted for the specified boundary across the entire descriptor's active scope. The capability says instrumentation exists, not that every increment survived.

Contexts are immutable for the process lifetime. Emit the context when the traffic observer starts, periodically at most once per minute and on reconnect; re-export uses a new sequence number and unchanged context ID/data. A configuration change requires a process restart, which changes the process UUID. Downstream joins metric series to the context by `service.instance.id`; a series without a resolvable context remains visible as unresolved.

## Metrics

| Metric | Instrument | Unit | Attributes |
| --- | --- | --- | --- |
| `eth.cl.gossip.io` | Counter | `By` | `eth.cl.gossip.category`, `eth.cl.gossip.representation`, `network.io.direction` (all required) |
| `eth.cl.gossip.messages` | Counter | `{message}` | same as `eth.cl.gossip.io` |
| `eth.cl.gossip.capture.dropped` | Counter | `{message}` | `network.io.direction` required; category and representation recommended |

`network.io.direction` is `receive` for RX and `transmit` for TX. Each boundary crossing adds its byte count to `eth.cl.gossip.io` and the units defined above to `eth.cl.gossip.messages`, both at the hook; there is no bucket, window or timer logic in the client. A unit may add zero bytes (an empty payload/metadata field). The instruments, units and attributes are registered in [registry/bandwidth_metrics.yaml](../registry/bandwidth_metrics.yaml).

Export with **cumulative** aggregation temporality, as monotonic integer Sums. Each point carries the series total since `StartTimeUnixNano`. Consumers compute the per-interval value as the difference between consecutive points of a series with the same start time, covering `[previous TimeUnixNano, TimeUnixNano)`; a changed start time, or a value lower than the previous one, is a reset, and the new point's value counts from its own start. Resolution is the standard `OTEL_METRIC_EXPORT_INTERVAL`; pilots use 100 ms. Actual intervals vary with collection scheduling and are not nominal buckets. Analysis aligns by these timestamps and host clock data, not by assumed boundaries.

Each `observed` descriptor direction should export a point every interval, including zero when idle, so that a missing point indicates export loss rather than inactivity. Asynchronous (observable) counters over per-series atomics achieve this and keep the hook at one atomic add per value. A client whose SDK omits idle points must say so in `hook`. A point lost in export loses only resolution: the next point's total still includes those crossings, so the difference spans the longer interval.

Keep the hook path free of locks, allocation and attribute hashing: pre-bind the series or read fixed atomics at collection. Series cardinality is bounded by the context (at most 16 descriptors × 2 directions). A client whose capture can lose increments (bounded queues, try-locks, overflow) counts each lost crossing in `eth.cl.gossip.capture.dropped`; one that cannot lose increments does not emit it. Exporter and Collector failures are not capture loss; report them with the SDK/Collector's own health signals.

## Existing aggregate traffic

Keep `pq.aggregate_traffic` unchanged. It and `eth.cl.gossip.*` are independent measurements of overlapping scope: never add them, and never fill one from the other. This profile defines no mirror or reconciliation between them.

## Ingestion, analysis and rollout

Xatu needs explicit registration/conversion of the immutable traffic context and an OTLP metrics receiver for `eth.cl.gossip.*`. Preserve exact integer values, source start/end timestamps, temporality, resource identity (`service.instance.id`, `eth.node.id`, `service.name`) and attributes. Deduplicate retried points by process, metric, attributes and start/end time. Unknown or late contexts do not invalidate otherwise valid points. Source logical node identity is distinct from the collecting service's identity.

Brakebear collection remains a separate infrastructure contract and deployment. Join it by logical node/host/service mapping and bounded time intervals with clock coverage, not a fabricated common process UUID or byte-total equality. Shared namespaces, exemptions, BN/EL limits and provider caps are infrastructure facts. A provider cap may remain unknown. No new Brakebear schema is standardized by this document.

Rollout: receiver/schema/storage/query support → client/library hooks and conformance tests → small paired client/Brakebear pilot → measured overhead and collection cohort → geometry experiment. Source/configuration claims require runtime verification. Collector failure must not affect gossip/shaping. Keep existing ordinary Prometheus scrapes; no 10 Hz scrape of every metric is required.

## Required conformance and pilot tests

`tools/validate_bandwidth.py` checks saved context shapes/sequences, lossless OTLP protobuf round trips and the metric registry; `tools/live_check.py` sends context and metric fixtures through Weaver. Neither is **a live hook test**. Implementers must also exercise:

1. Repeated copies, forwarding, invalid/subscription-rejected messages, multiple publishes/RPC, and malformed whole frames outside attributed scope.
2. Closed/full/missing peer buffers, partial batch admission, immediate rejection and later failure. Only accepted handoffs count; later failures do not subtract.
3. Partial bodies, metadata-only entries, split/mixed complete/partial peers and local reassembly without fabricated full copies.
4. Point start/end widths at the configured export interval under load, idle zero points, restart, and capture/export loss. Unobserved directions export no series.
5. Fork-topic changes and `pq.aggregate_traffic` enabled alongside, without shared state or double counting.
6. Collection-off/on with the same workload and an unavailable collector; verify CPU/memory/export volume and preserve existing encoding/queue fast paths.
7. Controlled restriction on 2–4 isolated pilot hosts; validate mappings, actual limits, payload-vs-interface differences and queue behavior before interpreting mainnet projections.

The profile does not claim observed overhead, complete network coverage or sufficient sampling from a specific number of hosts. Cohort design should cover clients, resource/bandwidth tiers and regions, remain stable across comparisons, and state excluded nodes/paths.
