# Optional bandwidth profile

This profile measures encoded GossipSub payload copies and optional Waggle aggregate entries at receive and outbound queue acceptance. It also defines optional counters for all P2P stream bytes and consensus peer Req/Resp bytes by method. It adds no network subscriptions or protocol messages and schedules no proving work.

The counters describe application and network-library I/O. Use independent interface/shaper/queue collection (for example Brakebear) to study actual capacity and congestion. Keep these views separate when interpreting the measured rates.

Use the [hook implementation checklist](../guides/implementing-bandwidth.md) to verify capture in the target client and networking library.

## Enablement, events and compatibility

Select `bandwidth` independently of PQ and CL using the [common switch](common.md#common-enable-switch). With this selector disabled, bandwidth records and high-resolution accounting work are disabled.

| Signal | Name | Purpose |
| --- | --- | --- |
| Event | `eth.cl.traffic_context` | Immutable chain, deployment and actual traffic-hook coverage. |
| Metric | `eth.cl.gossip.io` | Encoded payload bytes per category/representation/direction. |
| Metric | `eth.cl.gossip.messages` | Payload copies or partial units per category/representation/direction. |
| Metric | `eth.cl.gossip.capture.dropped` | Gossip capture loss when the capture path can lose increments. |
| Metric | `eth.cl.waggle.io` | Optional encoded Waggle application-field bytes by category, component and direction. |
| Metric | `eth.cl.waggle.messages` | Optional enclosing Waggle entries by category and direction. |
| Metric | `eth.cl.p2p.stream.io` | Optional bytes crossing the P2P stream boundary, by direction. |
| Metric | `eth.cl.p2p.rpc.io` | Optional framed consensus peer Req/Resp bytes at that boundary, by method and direction. |

The context uses [shared OTLP Logs configuration](common.md#standard-exporter-configuration), [wire mapping](common.md#wire-representation) and [exporter health](exporter-health.md#bandwidth-profile). The standard OTLP metrics exporter uses `OTEL_EXPORTER_OTLP_METRICS_*` with general `OTEL_EXPORTER_OTLP_*` fallback and the same `service.name`, `service.instance.id` and `eth.node.id` resource attributes as the logs exporter. Preserve the configured node role and subscriptions.

Apply the [shared envelope and identity](common.md#encoding-and-identity) and the [traffic-context schema](../schemas/bandwidth.schema.json). Traffic contexts describe the process's bandwidth metrics. Share the instance UUID and event-sequence allocator across selected profiles and use distinct context IDs for separate context kinds.

The traffic-context event uses wire `eth.telemetry/0.6`. The optional `stream_io` and `rpc_io` fields keep their wire 0.5 shapes. Receive older producer records under their original version. Deploy context and metric receiver support before emitting an added capability. The counters use OTLP Metrics resource identities without event sequence, context ID or event schema version. Clients may implement the existing gossip accounting without implementing either stream capability.

## Gossip scope and descriptors

Every context contains a fixed ordered list of descriptors. IDs are contiguous integers starting at zero, at most 16. Each descriptor direction with status `observed` exports one gossip byte series and one gossip message series. Other directions export neither. Group topics/subnets/fork digests into fixed categories; do not export a series per topic, peer, validator, message or slot.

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

Ordinary Gossipsub control messages, req/resp, discovery, framing, encryption and transport retransmissions are outside these payload counters. A cached IWANT response **containing a publish payload** is included; the IWANT request itself is not. Waggle announce/pull field accounting uses the independent scope below. Independent interface collection still sees the traffic crossing its boundary, including otherwise unattributed traffic.

## Exact gossip RX/TX boundaries

**RX:** count each decoded complete publish/partial payload at the networking library, before subscription/peer filtering, deduplication and application validation. Include decoded invalid and repeated messages. A completely undecodable or rejected oversized frame cannot reliably be attributed; it is outside scope. The callback may follow an internal decoder-to-router dispatch queue, but must precede the stated filters. Capture callback monotonic time once and declare the queue/delay in `dispatch_before_hook`. This profile does not claim all clients expose identical physical-arrival clocks. A callback after dedup/filtering is not a conforming substitute; mark unavailable until a suitable hook exists.

**TX:** count separately for each peer only after successful local outbound queue/buffer acceptance, including local publication, forwarding and cached retransmission. Failed admission, stopped/missing peers and payloads never enqueued contribute nothing. A later expiry/disconnection/write failure does not undo an accepted handoff. For a batch/split RPC, count only the accepted sub-batches and their actual payloads. Count neither intended fanout nor the number of publish API calls. Callback-before-write and socket-write-completion are not substitutes for accepted-buffer semantics.

Direct-write stacks must name and test an equivalent local acceptance boundary that excludes immediate rejection. Until that is established, declare TX `not_exposed`; retain separate attempted/write-completion diagnostics outside this profile if useful. This is currently a focused Teku/Netty implementation question, not permission to claim its existing send callback is conforming.

Use existing payload byte slices/lengths. No telemetry-only serialization, compression, decompression, hashing, decoding or per-copy export. Preserve encode-once broadcasts and existing queue behavior. Hook semantics include every active complete/partial path the descriptor claims; partial coverage cannot be reported as full observed coverage. Count capture drops in `eth.cl.gossip.capture.dropped`; never subtract them or substitute estimates.

## Waggle aggregate entries

Count the encoded values exposed in each enclosing `ObjectPieces` entry for the registered `aggregate` category. Use three byte components:

| Component | Value bytes |
| --- | --- |
| `pieces` | Actual encoded piece field, including the signed header or inclusion branches it carries. |
| `pieces_metadata` | Actual encoded combined metadata field. A field can carry both holdings and requests. |
| `object_id` | Actual object-ID field once per entry, including metadata-only or ID-only entries. |

Increment `eth.cl.waggle.messages` once per entry, including combined, empty-valued and ID-only entries. Absent and empty field values contribute zero bytes. Count enclosing entries even if a field contains more than one piece. The three byte values exclude protobuf tags/lengths, envelope/frame prefixes, subscription and negotiation. Exact announce/request byte attribution within a combined metadata field is outside this profile.

**RX** counts after successful envelope decode on the recognized subscription receive stream and before inner field decode, filtering, deduplication or topic dispatch. Count all exposed values even if the topic queue later closes, the inner field is malformed, or the values repeat. Only values the outer decoder exposes count, including its handling of repeated singular fields. Undecodable/oversized frames, partial reads and bytes on unrecognized or wrong-direction subscriptions remain outside attributed entry bytes.

**TX** counts after actual per-peer outbound queue acceptance, before framing/write, for origin sends, forwards and resends. Full/closed queues, skipped sends and no-op return paths contribute nothing. Later resets leave accepted counts intact. Observe every active peer send path. Reuse encoded lengths and prebound counters.

The audited Lighthouse path can capture RX inside the pinned library's decoded envelope branch before `TopicEvent::Pieces`, and TX in the successful per-peer `try_send` branch of `Aggregate::send`. The app receives RX after topic dispatch, and the outer TX boolean can include a no-op. [Pinned Waggle RX](https://github.com/dknopik/waggle/blob/b9181c6ae67b6c4d2fc843892feb4d3a1b36b6fd/src/substream.rs#L203-L245) · [Lighthouse TX](https://github.com/sigp/lighthouse/blob/54ccb90be1fe8e73de68ab1f0eec5dd5f81b3da2/beacon_node/network/src/waggle_handlers/aggregate.rs#L1933-L1963)

## P2P stream and Req/Resp boundaries

Both byte counters observe the local decrypted, demultiplexed stream. RX counts bytes the stream actually delivers to its consumer. TX counts bytes the stream transport or multiplexer actually accepts, before transmission and after protocol-side buffering. Count the transferred prefix of a partially successful operation, including a positive byte count returned with an error. Pending I/O, zero-byte results and unaccepted bytes contribute nothing. Keep bytes already counted when a later reset, timeout or codec error occurs. A retry at the application layer counts again if it crosses the boundary.

- `eth.cl.p2p.stream.io` counts across all active P2P stream paths. Include stream-level protocol selection bytes, even when selection fails, plus GossipSub and Waggle framing and control, Req/Resp and other stream protocols. Exclude connection setup and handshakes below the stream, lower-layer security/mux/packet framing and control, transport retransmissions, and non-stream traffic such as UDP discovery, HTTP and Engine API. Count the same transfer at one layer on nested paths.
- `eth.cl.p2p.rpc.io` counts bytes assigned to a registered consensus peer Req/Resp method on a stream. Include actual encoded bytes, framing, length prefixes, optional context bytes, response codes, all response chunks including errors, and transferred bytes of malformed or incomplete messages. Exclude stream protocol selection even when coalesced with initial RPC bytes. Count only the exact accepted RPC prefix when the local method is known and the prefix can be distinguished. Empty requests and termination without a payload add zero bytes. Other libp2p protocols and Engine API are outside scope.

Assign the method from the selected [consensus Req/Resp protocol ID](https://ethereum.github.io/consensus-specs/specs/phase0/p2p-interface/#protocol-identification) before request or response decoding. Map recognized versions and encodings to the same canonical method. RX/TX refer to local I/O in either initiator role. For example, a locally opened `data_column_sidecars_by_root` stream puts the request in TX and every received response chunk in RX. A peer-opened stream reverses those roles. One method series may therefore contain both request and response traffic. Unregistered protocol IDs produce no RPC series and their bytes remain in the all-stream view. Only the canonical methods in the [closed registry](../registry/bandwidth_metrics.yaml) may be used as attribute values. Do not derive attribute values from arbitrary peer-provided strings.

## Context fields and lifecycle

`traffic_context` requires:

- Chain: `network`, `genesis_validators_root`, `genesis_time_unix_ns`, positive `slot_duration_ns`.
- Implementation: `client_version`, `network_library_revision`, `instrumentation_revision` identifying the actual code/contract used. If a revision is unknown, explicitly say `unknown`; it is not a conformance proof.
- `deployment_ref` and `subscription_config_ref`: stable, resolvable references to the deployment/service mapping and actual role/subscription policy. A literal `unknown` denotes an unavailable source and prevents analysis from assuming matched cohorts. Never put credentials or unbounded configuration text in these fields.
- Ordered `descriptors`.

Every descriptor has `rx` and `tx` capability objects: `{status,hook,dispatch_before_hook}`. Status is `observed`, `not_exposed` or `not_applicable`; `hook` names the actual code boundary or reason unavailable, and `dispatch_before_hook` names any preceding dispatch/buffering or explicitly `none`/`unknown`. No stack traces or per-peer values. `observed` is only permitted for the specified boundary across the entire descriptor's active scope. The capability says instrumentation exists, not that every increment survived.

Optional capability fields are independent.

- `waggle_io` declares `category="aggregate"`, the selected `protocol`, the exact Waggle `network_library_revision`, and `rx`/`tx` capability objects. Declare it for an active Waggle aggregate path even when instrumentation is unavailable. Omission leaves applicability undeclared. Mark an inactive path `not_applicable`. Report actual GossipSub aggregate coverage independently, including fallback or pre-PQ traffic where active.
- `stream_io` contains `rx` and `tx` capability objects in the same shape as a gossip descriptor direction. `observed` covers all active P2P streams in that direction.
- `rpc_io` contains shared `rx` and `tx` hook objects with `hook` and `dispatch_before_hook`, and a `methods` list. Each entry has a unique registered `method` and `rx` and `tx` statuses. `observed` covers all active versions, encodings, initiator roles and transport paths for that method and direction.

Use `not_exposed` for an active path lacking complete, verifiable accounting and `not_applicable` if no path applies. Omitted fields or RPC methods have undeclared coverage. Only `observed` emits a series. An unsupported or undeclared method contributes no fabricated zero. A client may support one counter or one direction without covering the others.

Contexts are immutable for the process lifetime. Emit the context when the traffic observer starts, periodically at most once per minute and on reconnect; re-export uses a new sequence number and unchanged context ID/data. A configuration change requires a process restart, which changes the process UUID. Downstream joins metric series to the context by `service.instance.id`; a series without a resolvable context remains visible as unresolved.

## Metrics

| Metric | Instrument | Unit | Attributes |
| --- | --- | --- | --- |
| `eth.cl.gossip.io` | Counter | `By` | `eth.cl.gossip.category`, `eth.cl.gossip.representation`, `network.io.direction` (all required) |
| `eth.cl.gossip.messages` | Counter | `{message}` | same as `eth.cl.gossip.io` |
| `eth.cl.gossip.capture.dropped` | Counter | `{message}` | `network.io.direction` required; category and representation recommended |
| `eth.cl.waggle.io` | Counter | `By` | `eth.cl.waggle.category`, `eth.cl.waggle.component`, `network.io.direction` (all required) |
| `eth.cl.waggle.messages` | Counter | `{message}` | `eth.cl.waggle.category` and `network.io.direction` only |
| `eth.cl.p2p.stream.io` | Counter | `By` | `network.io.direction` only |
| `eth.cl.p2p.rpc.io` | Counter | `By` | `eth.cl.p2p.rpc.method` and `network.io.direction` only |

`network.io.direction` is `receive` for RX and `transmit` for TX. Each boundary crossing adds its byte count to `eth.cl.gossip.io` and the units defined above to `eth.cl.gossip.messages`, both at the hook; there is no bucket, window or timer logic in the client. A unit may add zero bytes (an empty payload/metadata field). The instruments, units and attributes are registered in [registry/bandwidth_metrics.yaml](../registry/bandwidth_metrics.yaml).

Export **cumulative** monotonic integer Sums with nonnegative values and source `StartTimeUnixNano` and `TimeUnixNano`. Each Waggle and P2P counter starts at zero for its epoch and reports a positive start time no later than the point time. Consumers difference consecutive points of the same series and start time, covering `[previous TimeUnixNano, TimeUnixNano)`. A changed start time starts a new epoch; its first value covers its own start to the point time. A decrease with an unchanged start time breaks continuity; flag the discontinuity and resume differencing from the new baseline. Resolution is the standard `OTEL_METRIC_EXPORT_INTERVAL`; pilots use 100 ms. Actual intervals vary with collection scheduling and are not nominal buckets. Analysis aligns by these timestamps and host clock data, not by assumed boundaries.

Each `observed` series should export a point every interval. When idle, repeat the cumulative total, which is zero before any counted I/O. A client whose SDK omits idle points must say so in `hook`. Treat missing points and OTLP points flagged as having no recorded value as unknown. The next point in the same uninterrupted epoch retains the cumulative total, so its difference spans the longer interval.

Keep the hook path free of locks, allocation and attribute hashing. Pre-bind the series or read fixed atomics at collection. The gossip byte and message instruments each have at most 16 descriptors × 2 directions. Waggle adds three component sums and one entry sum per observed direction, at most eight series per node. There are at most two total-stream series and 17 methods × 2 directions for RPC. A client whose gossip capture can lose increments (bounded queues, try-locks, overflow) counts each lost crossing in `eth.cl.gossip.capture.dropped`; one that cannot lose increments does not emit it. For Waggle, declare any lost increments as capture gaps using separate bounded health and exclude affected windows from complete attribution. Exporter and Collector failures use the SDK/Collector's own health signals.

## Existing aggregate traffic

Keep `pq.aggregate_traffic` scoped to complete GossipSub payload copies. It and `eth.cl.gossip.*` are independent measurements of overlapping scope: never add them, and never fill one from the other. This profile defines no mirror or reconciliation between them.

## Ingestion, analysis and rollout

A receiver must accept the immutable traffic context and the registered profile counters. See [ingestion](../guides/ingestion.md#optional-bandwidth-profile). Preserve exact integer values, source start/end timestamps, temporality, resource identity (`service.instance.id`, `eth.node.id`, `service.name`) and attributes. Deduplicate retried points by process, instrumentation scope, metric, attributes and start/end time. Unknown or late contexts do not invalidate otherwise valid points. Source logical node identity is distinct from the collecting service's identity.

For each direction and matched interval, reconstruct the attributed dissemination categories by summing covered encoded GossipSub representations and Waggle fields once per path. An aggregate category can include both protocols if both are active. Include DA body and metadata each once when both are within scope. Keep uncompressed observations separate. Add covered framed consensus Req/Resp once for a total attributed CL application view, retaining its method breakdown and all uncovered paths.

This sum combines decoded receive/accepted-buffer observations and actual streamed Req/Resp. Total stream bytes already include streamed GossipSub, Waggle and Req/Resp, with additional framing/control. Show stream and attributed totals separately and report signed accounting differences with coverage and clock alignment. A gap is neither zero nor an overhead measurement. Keep matched whole-window totals alongside phase profiles.

Brakebear collection remains a separate infrastructure contract and deployment. Join it by logical node/host/service mapping and bounded time intervals with clock coverage, not a fabricated common process UUID or byte-total equality. Shared namespaces, exemptions, BN/EL limits and provider caps are infrastructure facts. A provider cap may remain unknown. No new Brakebear schema is standardized by this document.

Rollout: receiver/schema/storage/query support → client/library hooks and conformance tests → small paired client/Brakebear pilot → measured overhead and collection cohort → geometry experiment. Source/configuration claims require runtime verification. Collector failure must not affect gossip/shaping. Keep existing ordinary Prometheus scrapes; no 10 Hz scrape of every metric is required.

## Required conformance and pilot tests

`tools/validate_bandwidth.py` checks saved context shapes/sequences, lossless OTLP protobuf round trips and the metric registry; `tools/live_check.py` sends context and metric fixtures through Weaver. Neither is **a live hook test**. Implementers must also exercise:

1. Repeated copies, forwarding, invalid/subscription-rejected messages, multiple publishes/RPC, and malformed whole frames outside attributed scope.
2. Closed/full/missing peer buffers, partial batch admission, immediate rejection and later failure. Only accepted handoffs count; later failures do not subtract.
3. Partial bodies, metadata-only entries, split/mixed complete/partial peers and local reassembly without fabricated full copies.
4. Actual point intervals under load, idle totals, restart, and capture/export loss. Unobserved directions export no series.
5. Fork-topic changes and `pq.aggregate_traffic` enabled alongside, without shared state or double counting.
6. Collection-off/on with the same workload and an unavailable collector; verify CPU/memory/export volume and preserve existing encoding/queue fast paths.
7. For the optional P2P counters, known bidirectional bytes over every supported transport, protocol version fallback, negotiation success/failure, partial I/O, malformed and error responses, empty requests, and multiple response chunks. On aligned quiescent reads, verify that the known-method sum is within the all-stream total. Exercise coalesced selection and payload on stacks that support it.
8. For Waggle, exercise piece-only, metadata-only, combined, ID-only, empty and malformed-inner entries, repetitions, malformed outer frames, successful/failed queues, and no-op sends. Verify one entry increment and the exact three exposed lengths. Test inactive paths, unsupported hooks and observed idle zero independently.
9. Controlled restriction on 2–4 isolated pilot hosts; validate mappings, actual limits, payload-vs-interface differences and queue behavior before interpreting mainnet projections.

The profile does not claim observed overhead, complete network coverage or sufficient sampling from a specific number of hosts. Cohort design should cover clients, resource/bandwidth tiers and regions, remain stable across comparisons, and state excluded nodes/paths.
