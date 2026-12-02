# Optional bandwidth profile

**Registry 0.7.0 · shared wire `eth.telemetry/0.3` · 1 December 2026**

This profile measures the **encoded gossip payload copies a node receives and hands to outbound peer buffers**, by a small set of categories. Ten 100 ms buckets are exported in one record per second. It adds no network subscriptions or protocol messages and schedules no proving work.

These are application/network-library accounting boundaries, **not packet transmission, socket delivery, physical-wire bandwidth or end-to-end dissemination**. Use independent interface/shaper/queue collection (for example Brakebear) to study actual capacity and congestion. Never add those two views together or interpret their difference as measured control overhead.

Publication defines a contract, not evidence of implemented hooks or live coverage. The current cross-client hook gaps are listed in [BANDWIDTH_HOOKS.md](BANDWIDTH_HOOKS.md).

## Enablement, events and compatibility

Use the common selector `--telemetry-events=bandwidth`, independently or as `--telemetry-events=pq,cl,bandwidth`. It selects exactly:

| Event | Purpose |
| --- | --- |
| `eth.cl.traffic_context` | Immutable chain, clock, deployment and actual traffic-hook coverage. |
| `eth.cl.traffic` | One nominal second containing all configured category/representation series. |

Use the existing OTLP Logs endpoint/protocol/authentication configuration and [exporter-health requirements](EXPORTER_HEALTH.md). Do not implicitly enable tracing, the other profiles, a supernode role or all-subnet subscriptions. `cl` still selects its five object lifecycle/native-stage events; neither `cl` nor `pq` implicitly selects this profile. Absence of this selector means no bandwidth records or high-resolution accounting work.

The shared envelope, resource identity, event sequence and Body rules are unchanged. Dispatch these two names to [bandwidth.schema.json](bandwidth.schema.json), not `cl.schema.json`. Traffic contexts resolve only traffic records. A single emitting process shares its instance UUID and event-sequence allocator across all selected profiles, but uses distinct context IDs for their separate context kinds. Repeating `(process_id,event_seq)` with changed content is a conflict. Re-exporting an immutable context uses a new sequence number and unchanged context ID/data.

**OTLP mapping:** each top-level `data.<field>` becomes an `eth.cl.traffic.<field>` log attribute on both events. Nested maps/arrays stay typed AnyValues. Body is absent or a display string; no structured payload goes into it. The narrower payload prefix avoids overloading attributes from the object-lifecycle family. There is no `error.type` for missing traffic samples: loss is represented in buckets and health counters, not as a fabricated operation failure.

Package **0.7.0** is additive. Wire stays `eth.telemetry/0.3`; existing PQ/CL payload schemas and shapes do not change. Deploy receiver/schema/storage support before enablement. An older receiver may acknowledge unsupported names and discard them; acceptance is not evidence of storage. No published collector implementation or migration number is assumed here.

## Scope and descriptors

Every context contains a fixed ordered list of descriptors. IDs are contiguous integers starting at zero, at most 16. Every traffic record includes exactly those descriptors, in that order. Group topics/subnets/fork digests into fixed categories; do not export a series per topic, peer, validator, message or slot.

Exactly one `complete_payload` descriptor is required for each category:

| Category | Included payloads |
| --- | --- |
| `attestation` | Individual attestation gossip on the subnets actually handled by the node. |
| `aggregate` | Signed aggregate-and-proof gossip. |
| `beacon_block` | Complete signed beacon-block gossip. |
| `execution_payload_envelope` | Complete signed execution-payload-envelope gossip. |
| `data_availability` | Complete blob/data-column gossip. |
| `other_cl_gossip` | Other recognized CL gossip: sync messages/contributions, slashings, exits and light-client updates. |

Recognize registered topic grammar using the actual network/fork configuration; unknown/malformed topics are outside attributed scope and must not create dynamic labels. Count copies decoded from recognized topics even when the peer is unsubscribed or subsequently rejected. The node need not receive all network topics. If a category/path does not exist under this configuration, declare it `not_applicable`; if it exists but cannot be observed, declare `not_exposed`. Neither is a healthy zero.

The initial protocol enum is `gossipsub`. Descriptor identity is `(category,representation)`; overlapping descriptors, including separate compressed and uncompressed views of the same copies, are forbidden. Complete payload encoding is `snappy` or `uncompressed`, according to the bytes actually exposed. Different byte representations must not be pooled as equivalent measurements. A context must not combine differently encoded copies in one descriptor; unsupported alternate paths are a coverage gap until a future descriptor extension defines a nonoverlapping partition.

When a configured DA partial-message extension is active, include **both** additional `data_availability` descriptors: `partial_body` and `partial_metadata`, encoding `opaque`. They are distinct from complete payloads. If hooks are missing, keep those descriptors with explicit unavailable capabilities; do not omit the active partial path. When no such extension is active, omit both. Thus the initial contract uses six or eight descriptors; the 16 bound leaves room for separately reviewed future extensions, not arbitrary new categories.

For complete messages, one unit is one actual per-peer publish payload. For partial bodies, one unit is one nonempty opaque body field in an actual partial-message entry. For metadata, one unit is one present metadata field/entry, including an empty-but-present field when the transport exposes presence. Count its existing encoded content length, excluding its enclosing field tag/length prefix. If raw content length/presence is not exposed without reserialization, declare that path unavailable. Do not charge the reconstructed full object's size or create a complete-copy observation on local reassembly. Metadata-only exchanges are included. Duplicate and retransmitted payloads are counted again when crossing the boundary; this profile does not classify individual copies as duplicates.

Ordinary Gossipsub control messages, req/resp, discovery, framing, encryption and transport retransmissions are outside these payload counters. A cached IWANT response **containing a publish payload** is included; the IWANT request itself is not. Future announce/pull, SEACAST or WOOF control/repair accounting requires concrete protocol extensions before claiming equivalent attribution. Independent interface collection still sees the traffic crossing its boundary, including otherwise unattributed traffic.

## Exact RX/TX boundaries

**RX:** count each decoded complete publish/partial payload at the networking library, before subscription/peer filtering, deduplication and application validation. Include decoded invalid and repeated messages. A completely undecodable or rejected oversized frame cannot reliably be attributed; it is outside scope. The callback may follow an internal decoder-to-router dispatch queue, but must precede the stated filters. Capture callback monotonic time once and declare the queue/delay in `dispatch_before_hook`. This profile does not claim all clients expose identical physical-arrival clocks. A callback after dedup/filtering is not a conforming substitute; mark unavailable until a suitable hook exists.

**TX:** count separately for each peer only after successful local outbound queue/buffer acceptance, including local publication, forwarding and cached retransmission. Failed admission, stopped/missing peers and payloads never enqueued contribute nothing. A later expiry/disconnection/write failure does not undo an accepted handoff. For a batch/split RPC, count only the accepted sub-batches and their actual payloads. Count neither intended fanout nor the number of publish API calls. Callback-before-write and socket-write-completion are not substitutes for accepted-buffer semantics.

Direct-write stacks must name and test an equivalent local acceptance boundary that excludes immediate rejection. Until that is established, declare TX `not_exposed`; retain separate attempted/write-completion diagnostics outside this profile if useful. This is currently a focused Teku/Netty implementation question, not permission to claim its existing send callback is conforming.

Use existing payload byte slices/lengths. No telemetry-only serialization, compression, decompression, hashing, decoding or per-copy export. Preserve encode-once broadcasts and existing queue behavior. Hook semantics include every active complete/partial path the descriptor claims; partial coverage cannot be reported as full observed coverage. Capture drops/overflows make affected buckets incomplete.

## Context fields and lifecycle

`traffic_context` requires:

- Chain: `network`, `genesis_validators_root`, `genesis_time_unix_ns`, positive `slot_duration_ns`.
- Implementation: `client_version`, `network_library_revision`, `instrumentation_revision` identifying the actual code/contract used. If a revision is unknown, explicitly say `unknown`; it is not a conformance proof.
- `deployment_ref` and `subscription_config_ref`: stable, resolvable references to the deployment/service mapping and actual role/subscription policy. A literal `unknown` denotes an unavailable source and prevents analysis from assuming matched cohorts. Never put credentials or unbounded configuration text in these fields.
- `clock_anchor`, `window_origin_mono_ns`, `effective_from_mono_ns`, `bucket_ns="100000000"`, `window_ns="1000000000"`.
- Ordered `descriptors` and `legacy_aggregate` compatibility declaration.

Every descriptor has `rx` and `tx` capability objects: `{status,hook,dispatch_before_hook}`. Status is `observed`, `not_exposed` or `not_applicable`; `hook` names the actual code boundary or reason unavailable, and `dispatch_before_hook` names any preceding dispatch/buffering or explicitly `none`/`unknown`. No stack traces or per-peer values. `observed` is only permitted for the specified boundary across the entire descriptor's active scope. The capability says instrumentation exists, not that every sample survived.

Choose one paired actual UTC/monotonic clock anchor when the traffic observer starts; its monotonic value is the window origin. Keep it fixed for the process lifetime across context changes and legacy aggregate mirrors. Contexts activate on a nominal one-second boundary and remain immutable. Preserve origin/anchor when configuration changes. There is at most one effective traffic context per process/window. If a change occurs mid-window, mark affected directions/buckets `not_observed`, retaining the old context through that window; activate the replacement at the next boundary. An unknown new category/path must invalidate affected coverage instead of being silently ignored as observed zero. A context change does not reassign earlier observations.

Emit context before its windows where possible, periodically at most once per minute during normal operation and on reconnect. Context loss must remain visible: downstream retains unresolved windows and reports missing context rather than guessing from a different profile. Startup/restart changes the process UUID. Publication of a context records actual source wall time; later wall-clock steps must not cause context rejection solely because that value precedes the original anchor.

## Windows, counts and missingness

For monotonic origin `M0` and UTC anchor `U0`, window k starts at `M=M0+k*1e9`. Its nominal UTC label is `U0+(M-M0)`. `window_start` contains that paired derived boundary and the source process ID; the envelope timestamp is nominal window close. These boundary labels are derived, not clocks sampled by a timer. Never silently re-anchor on a wall-clock step; preserve uncertainty and use host clock data for cross-node comparisons.

Each series contains exactly ten ordered buckets, with `rx` and `tx` in every bucket. Bucket i covers `[M+i*1e8, M+(i+1)*1e8)`. A complete payload is assigned wholly at its callback time; bytes are not spread over hypothetical packet transmission intervals. Advance windows from callbacks as well as timers; delayed timers cannot move copies between buckets. Emit only after nominal close. Bound catch-up work; missed/evicted windows remain unknown. Shutdown flushes completed windows and drops/counts the incomplete window; do not emit future close timestamps.

A direction is one of:

| Shape | Meaning |
| --- | --- |
| `{"payload_bytes":"0","units":"0"}` (or other counts) | Fully observed bucket, including genuine idle zero. |
| `{"missing":"not_observed"}` | Hook exists but this bucket is incomplete: startup, local loss, overflow, configuration transition or similar. |
| `{"missing":"not_exposed"}` | Capability is unavailable. |
| `{"missing":"not_applicable"}` | Context declares no such configured path. |

Counts are **canonical decimal uint64 strings**, range 0 through 18446744073709551615, in JSON and OTLP. This avoids signed-OTLP/JavaScript rounding. They are not floating point or JSON numbers. Other shared envelope counts remain unchanged. Bytes without any units are invalid; a unit may expose zero bytes (for an empty payload/metadata field). Never saturate/wrap as if totals were complete: mark the affected bucket missing and count loss. Missing capability and bucket reason must agree. No null, omitted series/buckets or partial numeric totals masquerading as full observations.

Retain fixed counters and a bounded completed-window ring/export queue; recommended implementation starting limits are 64 completed windows and the shared exporter limits. The schema hard bound is 16 series × 10 buckets. No dynamic peer/topic cardinality. On contention/loss, mark affected direction/bucket; if the exact bucket/category cannot be recovered, invalidate the whole possible affected interval/set, not a convenient arbitrary bucket. A dirty generation/atomic loss marker can be used without blocking network work. Timer/export work must never hold consensus/network locks or wait for remote delivery. Apply existing generated/dropped/pre-record loss/partial-success accounting; unknown exporter outcomes remain unknown.

## Existing aggregate traffic and canonical queries

Keep `pq.aggregate_traffic` unchanged. If `pq` and `bandwidth` are enabled together, derive both from the **same hook capture, monotonic origin/anchor and loss state**; do not install duplicate observers or incur duplicate hashing. The legacy record is a compatibility mirror, not additional traffic.

`legacy_aggregate` is:

- `disabled`: no legacy traffic producer enabled; empty `topics`, no `pq_context_id`.
- `mirror`: exact nonempty topic list and `pq_context_id` for this process; the new complete aggregate descriptor uses the same Snappy bytes and RX/TX coverage. Its counts equal the sum of those topic windows when all are observed.
- `not_comparable`: legacy is enabled but scope/encoding/anchor cannot be matched. Supply a bounded explanation, any known topics and optional context ID. Do not present the two as additive or interchangeable.

The new descriptor combines fork-digest topics. Keep the list bounded at 32; if the legacy producer cannot represent the whole scope, declare `not_comparable`. Changing this mapping creates a new context. Mirrors retain legacy JSON integer limits; if a count exceeds that contract's representable range, the legacy bucket becomes missing and is not comparable for that bucket even if the new uint64 bucket remains valid.

Canonical aggregate selection is **per process, aligned window/bucket and direction** after resolving chain, contexts, representation and scope:

1. Use an observed new aggregate value when present.
2. Otherwise, use the sum of **all** matching observed legacy-topic buckets only when mirror equivalence is established. Never treat an absent topic/window as zero.
3. Otherwise report unknown. Never sum new and legacy records, or substitute a differently scoped legacy record to fill a gap.

A complete mirror discrepancy is an accounting/conformance failure, not an opportunity to choose the larger value. Reject conflicts from canonical analysis and report them. Context and export duplicates are deduplicated before comparison. Traffic buckets describe current activity, which can contain votes from multiple slots/geometries; do not label each copy with the current slot's committee geometry without an object-level join.

## Ingestion, analysis and rollout

Xatu needs explicit registration/conversion, protobuf dispatch/routes, immutable traffic contexts, traffic-window storage and typed query support. Preserve exact decimal counts, raw/mapped source timestamps, process/sequence/context identity, descriptor order and missing-value reasons. Nullable query projections may be convenient, but must retain the reason and never map missing to zero. Unknown parents/late context delivery do not invalidate otherwise valid records. Verify context immutability, conflicting records for one process/window, monotonic alignment and aggregate mirror precedence. Source logical node identity is distinct from the collecting service's identity.

Brakebear collection remains a separate infrastructure contract and deployment. Join it by logical node/host/service mapping and bounded time intervals with clock coverage, not a fabricated common process UUID or byte-total equality. Shared namespaces, exemptions, BN/EL limits and provider caps are infrastructure facts. A provider cap may remain unknown. No new Brakebear schema is standardized by this document.

Rollout: receiver/schema/storage/query support → client/library hooks and conformance tests → small paired client/Brakebear pilot → measured overhead and collection cohort → geometry experiment. Source/configuration claims require runtime verification. Collector failure must not affect gossip/shaping. Keep existing ordinary Prometheus scrapes; no 10 Hz scrape of every metric is required.

## Required conformance and pilot tests

`tools/validate_bandwidth.py` checks saved shapes/sequences, lossless OTLP protobuf round trips, bounds, selection and arithmetic examples. It is **not a live hook test**. Implementers must also exercise:

1. Repeated copies, forwarding, invalid/subscription-rejected messages, multiple publishes/RPC, and malformed whole frames outside attributed scope.
2. Closed/full/missing peer buffers, partial batch admission, immediate rejection and later failure. Only accepted handoffs count; later failures do not subtract.
3. Partial bodies, metadata-only entries, split/mixed complete/partial peers and local reassembly without fabricated full copies.
4. Exact 100 ms boundaries, delayed timers, wall-clock steps, restart, idle zeros, overflow, dropped callbacks and mid-window changes. Missingness survives storage/query.
5. New/legacy mirrors, fork-topic changes, incomplete mirrors, disagreements and canonical-source precedence without double counting.
6. Collection-off/on with the same workload and an unavailable collector; verify CPU/memory/export volume and preserve existing encoding/queue fast paths.
7. Controlled restriction on 2–4 isolated pilot hosts; validate mappings, actual limits, payload-vs-interface differences and queue behavior before interpreting mainnet projections.

The profile does not claim observed overhead, complete network coverage or sufficient sampling from a specific number of hosts. Cohort design should cover clients, resource/bandwidth tiers and regions, remain stable across comparisons, and state excluded nodes/paths.
