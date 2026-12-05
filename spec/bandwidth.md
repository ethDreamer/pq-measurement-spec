# Optional bandwidth profile

This profile measures encoded GossipSub payload copies and optional Waggle aggregate entries at receive and outbound queue acceptance. Optional capabilities measure P2P stream totals, consensus peer Req/Resp by method, selected dissemination protocol I/O, topic partitions and native object bytes. It adds no network subscriptions or protocol messages and schedules no proving work.

The counters describe application and network-library I/O. Use independent interface/shaper/queue collection (for example Brakebear) to study actual capacity and congestion. Keep these views separate when interpreting the measured rates.

Use the [hook implementation checklist](../guides/implementing-bandwidth.md) to verify capture in the target client and networking library.

## Enablement, events and compatibility

Select `bandwidth` independently of PQ and CL using the [common switch](common.md#common-enable-switch). With this selector disabled, bandwidth records and high-resolution accounting work are disabled.

| Signal | Name | Purpose |
| --- | --- | --- |
| Event | `eth.cl.traffic_context` | Immutable chain, deployment and actual traffic-hook coverage. |
| Event | `eth.cl.traffic_object_bytes` | Optional batched native object bytes and window coverage. |
| Metric | `eth.cl.gossip.io` | Encoded payload bytes per category/representation/direction. |
| Metric | `eth.cl.gossip.messages` | Payload copies or partial units per category/representation/direction. |
| Metric | `eth.cl.gossip.capture.dropped` | Gossip capture loss when the capture path can lose increments. |
| Metric | `eth.cl.waggle.io` | Optional encoded Waggle application-field bytes by category, component and direction. |
| Metric | `eth.cl.waggle.messages` | Optional enclosing Waggle entries by category and direction. |
| Metric | `eth.cl.p2p.stream.io` | Optional bytes crossing the P2P stream boundary, by direction. |
| Metric | `eth.cl.p2p.rpc.io` | Optional framed consensus peer Req/Resp bytes at that boundary, by method and direction. |
| Metric | `eth.cl.p2p.protocol.io` | Optional post-negotiation dissemination protocol totals. |
| Metric | `eth.cl.p2p.protocol.topic.io` | Optional partition bytes with an established single topic owner. |
| Metric | `eth.cl.p2p.protocol.remainder.io` | Optional settled partition bytes by remainder reason. |

The context uses [shared OTLP Logs configuration](common.md#standard-exporter-configuration), [wire mapping](common.md#wire-representation) and [exporter health](exporter-health.md#bandwidth-profile). The standard OTLP metrics exporter uses `OTEL_EXPORTER_OTLP_METRICS_*` with general `OTEL_EXPORTER_OTLP_*` fallback and the same `service.name`, `service.instance.id` and `eth.node.id` resource attributes as the logs exporter. Preserve the configured node role and subscriptions.

Apply the [shared envelope and identity](common.md#encoding-and-identity) and the [traffic-context schema](../schemas/bandwidth.schema.json). Traffic contexts describe the process's bandwidth metrics. Share the instance UUID and event-sequence allocator across selected profiles and use distinct context IDs for separate context kinds.

The traffic-context event uses wire `eth.telemetry/0.6`. The optional `stream_io` and `rpc_io` fields keep their wire 0.5 shapes. Receive older producer records under their original version. Registry 0.13.0 adds optional `protocol_io`, the protocol metrics and the object-byte log under wire 0.6. Earlier 0.6 shapes and metrics retain their meaning. Deploy exact-name routing and support for the extended context, metrics and object logs before enabling the added capabilities. The counters use OTLP Metrics resource identities without event sequence, context ID or event schema version. Clients may implement the existing gossip accounting without implementing either stream capability.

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

## Dissemination protocol I/O

The optional protocol total counts every positive plaintext read or write result on the selected substream, before the protocol codec and application filtering. Include actual frame prefixes, contents, control, malformed or abandoned prefix bytes and retries that transfer bytes again. A scalar or vectored result of `n > 0` counts the first `n` bytes of the offered range once. Keep positive results before a subsequent reset or error. Pending, EOF, zero, errors with no byte count, queue acceptance and unaccepted suffixes add nothing. Local TX describes bytes accepted at this boundary. Delivery to a peer requires independent evidence.

Use the local RX/TX direction for both stream initiator roles. Install the observer before any counted I/O in either role and preserve it across codec transitions, including Waggle's transition from subscription to carrier entry framing. Exclude protocol selection, lower-layer security/mux/packet bytes and retransmissions. Other selected protocols, including FloodSub fallback, remain in the all-stream view. With a stack that coalesces selection and protocol traffic, count only a separable, successfully selected protocol prefix. Declare an incomplete total `not_exposed`. The registered negotiated IDs are MeshSub `/meshsub/1.{0,1,2,3}.0` and `/waggle/1.0`.

`waggle` identifies the selected carrier. WOOF and Pollinate are distinct application dissemination strategies. The Waggle total covers all positive I/O on the declared selected Waggle streams, across active strategy and application paths. Coverage includes paths whose frame semantics, topic categories or native objects cannot be attributed. Use deployment and [effective policy evidence](pq.md#context-and-hooks) when comparing dissemination strategies.

### Topic and remainder partition

An optional partition accounts for each accepted byte of a declared protocol direction once, in an observed topic category or a fixed remainder. It does not require per-object telemetry. Derive byte spans from the actual encoding, before normalization can discard duplicate or unknown fields. TX intersects those spans with the accepted prefix, including a prefix ending inside a field or varint. A second serialization is unnecessary.

| Span | Ownership |
| --- | --- |
| Known topic-bearing entry | Charge supported fields and its entry header to the full topic, including GossipSub publishes, partials, subscriptions, IHAVE, GRAFT and PRUNE, and Waggle subscriptions and correctly directed piece entries. Later validation, filtering or refusal does not remove owned bytes. |
| GossipSub IWANT and IDONTWANT | Resolve each ID occurrence separately using bounded native topic evidence. Its key, length and value follow that owner. An enclosing header follows the container rule. |
| Known protocol-wide control | `protocol_control`, including the control's own field header. |
| Established topic outside registered or observed category coverage | `uncovered_topic`. |
| Recognized entry or reference whose topic owner is missing or cannot be established | `unresolved_topic`. |
| Complete unsupported field | `unknown_field`, including its field header. This does not change the header owner of an otherwise established topic-bearing entry. |
| Bytes terminally abandoned during normal framing or decoding | `unclassified_io`, including unread-by-codec read-ahead when the stream closes and decoded frames with no registered role in that direction. Count only bytes already read at the selected boundary. |
| Instrumentation lost the span classification | `capture_loss`, including accounting state or queue exhaustion. Keep the protocol total and exclude affected intervals from complete topic attribution. |

For outer frame prefixes and shared container headers, use the full topic before grouping categories. If all enclosed units have the same established topic, charge it once. If there are distinct established topics, a topic and known protocol-wide control, or an empty or wholly protocol-scoped container, charge `shared_framing`. Otherwise use the first applicable remainder from `capture_loss`, `unclassified_io`, `unknown_field`, `unresolved_topic`. Apply the rule to each length-delimited control container, including a multi-ID entry.

An ID-to-topic association comes from the native operation or bounded local state, such as a read-only cache or the particular peer's advertisement that caused a request. Require the same chain, ID rule, process and peer/request scope where the evidence depends on it. On omission, expiry, miss or disagreement, leave the reference unresolved. A neighboring publish, current mesh membership or a match in a different scope cannot assign ownership. An instrumentation failure to process an otherwise covered span uses `capture_loss`. Do not alter native cache or request behavior for accounting.

Group topics into the existing categories plus `ptc` for `payload_attestation_message` and `proposer_preferences` for its own topic. The only registered Waggle topic category in this profile is `aggregate`. Use it for established aggregate topic traffic regardless of strategy when the category is observed. If aggregate topic coverage is incomplete, declare `not_exposed` and settle its known topic bytes in `uncovered_topic` when the partition is observed. Both new categories leave the older GossipSub descriptor categories unchanged. No metric labels expose topic strings, native IDs, forks, subnets, slots, peers or connections.

At a coherent cumulative snapshot, let `T` be the protocol total, `A` the sum of its topic categories, `R` the sum of its remainder reasons and `P` accepted RX bytes still awaiting classification.

```text
TX: T = A + R
RX: T = A + R + P, P >= 0
RX interval: ΔT = ΔA + ΔR + ΔP
```

RX classification can trail I/O across collection intervals. On orderly abandonment, settle pending bytes once. A crash can leave them unresolved. A closed, settled window has zero pending at both endpoints and supports the exact partition identity. A live residual or change in pending cannot be interpreted as framing. Use matched source times, process epochs and coherent snapshots when testing conservation. The partition overlaps the protocol total; both also overlap the old field/queue metrics and all-stream I/O. Keep these views separate.

## Context fields and lifecycle

`traffic_context` requires:

- Chain: `network`, `genesis_validators_root`, `genesis_time_unix_ns`, positive `slot_duration_ns`.
- Implementation: `client_version`, `network_library_revision`, `instrumentation_revision` identifying the actual code/contract used. If a revision is unknown, explicitly say `unknown`; it is not a conformance proof.
- `deployment_ref` and `subscription_config_ref`: stable, resolvable references to the deployment/service mapping and actual role/subscription policy. A literal `unknown` denotes an unavailable source and prevents analysis from assuming matched cohorts. Never put credentials or unbounded configuration text in these fields.
- Ordered `descriptors`.

Every descriptor has `rx` and `tx` capability objects: `{status,hook,dispatch_before_hook}`. Status is `observed`, `not_exposed` or `not_applicable`; `hook` names the actual code boundary or reason unavailable, and `dispatch_before_hook` names any preceding dispatch/buffering or explicitly `none`/`unknown`. No stack traces or per-peer values. `observed` is only permitted for the specified boundary across the entire descriptor's active scope. The capability says instrumentation exists, not that every increment survived.

Declare each optional capability separately.

- `waggle_io` declares `category="aggregate"`, the selected `protocol`, the exact Waggle `network_library_revision`, and `rx`/`tx` capability objects. Declare it for an active Waggle aggregate path even when instrumentation is unavailable. Omission leaves applicability undeclared. Mark an inactive path `not_applicable`. Report actual GossipSub aggregate coverage independently, including fallback or pre-PQ traffic where active.
- `stream_io` contains `rx` and `tx` capability objects in the same shape as a gossip descriptor direction. `observed` covers all active P2P streams in that direction.
- `rpc_io` contains shared `rx` and `tx` hook objects with `hook` and `dispatch_before_hook`, and a `methods` list. Each entry has a unique registered `method` and `rx` and `tx` statuses. `observed` covers all active versions, encodings, initiator roles and transport paths for that method and direction.
- `protocol_io` maps `gossipsub` or `waggle` to the observed scope of `negotiated_ids` and optional `rx` and `tx` declarations. Each direction independently declares `total`, `partition` and `objects`. Total and partition reuse the capability shape. An observed partition requires a total in the same direction and may include a `categories` map of directional statuses. Only observed categories emit a topic series. An observed partition emits all registered remainder reasons.
- A direction can declare bounded `id_topic_resolution` with `max_entries`, positive `max_age_ns` and the local evidence rule. Without that declaration the producer cannot assign a topic from ID-only evidence. An observed `objects.kinds` entry for `reference_control` requires this resolver. This requirement does not apply to `owned_frames` or explicit-topic partitioning.
- `objects.kinds` maps supported families to independent `owned_frames` and `reference_control` statuses. Observed paths require native `id_rule` and `id_scope` and the directional source `hook`, `followup_ns`, `max_window_ns`, `max_rows_per_window` and `max_pending_windows`. Capture covers the active declared path for the kind. The hook/dispatch description identifies where the original encoded span, identity and accepted prefix are available and what precedes the capture. Object coverage does not require protocol totals or a topic partition.

Use `not_exposed` for an active path lacking complete, verifiable accounting and `not_applicable` if no path applies. Omitted capabilities, categories, object paths and RPC methods have undeclared coverage. Only observed series and object paths emit measurements. Unsupported and inapplicable paths cannot be read as zero. A client may support one counter or one direction without covering the others. A producer with only the new capabilities still supplies the required gossip descriptors with unavailable or inapplicable directional statuses.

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
| `eth.cl.p2p.protocol.io` | Counter | `By` | `eth.cl.p2p.protocol.family`, `network.io.direction` |
| `eth.cl.p2p.protocol.topic.io` | Counter | `By` | Same, plus `eth.cl.p2p.protocol.category` |
| `eth.cl.p2p.protocol.remainder.io` | Counter | `By` | Same base attributes, plus `eth.cl.p2p.protocol.remainder` |

`network.io.direction` is `receive` for RX and `transmit` for TX. Each boundary crossing updates `eth.cl.gossip.io` and `eth.cl.gossip.messages` at the hook. Metric counters use cumulative increments. Only object batches use the accounting windows below. A unit may add zero bytes (an empty payload/metadata field). The instruments, units and attributes are registered in [registry/bandwidth_metrics.yaml](../registry/bandwidth_metrics.yaml).

Export **cumulative** monotonic integer Sums with nonnegative values and source `StartTimeUnixNano` and `TimeUnixNano`. Each Waggle and P2P counter starts at zero for its epoch and reports a positive start time no later than the point time. Consumers difference consecutive points of the same series and start time, covering `[previous TimeUnixNano, TimeUnixNano)`. A changed start time starts a new epoch; its first value covers its own start to the point time. A decrease with an unchanged start time breaks continuity; flag the discontinuity and resume differencing from the new baseline. Resolution is the standard `OTEL_METRIC_EXPORT_INTERVAL`; pilots use 100 ms. Actual intervals vary with collection scheduling and are not nominal buckets. Analysis aligns by these timestamps and host clock data, not by assumed boundaries.

Each `observed` series should export a point every interval. When idle, repeat the cumulative total, which is zero before any counted I/O. A client whose SDK omits idle points must say so in `hook`. Treat missing points and OTLP points flagged as having no recorded value as unknown. The next point in the same uninterrupted epoch retains the cumulative total, so its difference spans the longer interval.

Keep the hook path free of locks, allocation and attribute hashing. Pre-bind the series or read fixed atomics at collection. The gossip byte and message instruments each have at most 16 descriptors × 2 directions. Waggle adds three component sums and one entry sum per observed direction, at most eight series per node. There are at most two total-stream series and 17 methods × 2 directions for RPC. The new protocol metrics add up to four totals, 18 topic series and 28 remainder series. These three series sets have no category-by-reason product. A client whose gossip capture can lose increments (bounded queues, try-locks, overflow) counts each lost crossing in `eth.cl.gossip.capture.dropped`; one that cannot lose increments does not emit it. For Waggle, declare any lost increments as capture gaps using separate bounded health and exclude affected windows from complete attribution. Exporter and Collector failures use the SDK/Collector's own health signals.

## Native object byte accounting

The optional `eth.cl.traffic_object_bytes` log measures accepted bytes under a native object key in a declared protocol, direction and family. An initial deployment can count only aggregate TX owned frames. It can declare RX, separate reference control and all other kinds unavailable without doing a topic partition. The same record covers `aggregate`, `ptc`, `attestation`, `beacon_block`, `execution_payload_envelope`, `data_column_full` and `data_column_partial` where declared. The registered object path on the Waggle carrier is WOOF `aggregate` under `woof-aggregate-id-v1`. A different active identity rule is outside this path. If a producer has active Waggle aggregate traffic and cannot observe any registered object path, declare its aggregate object coverage `not_exposed`. If registered and unsupported application paths coexist, scope the observed declaration to the registered rule and identify the uncovered paths in the context's hook description.

### Owned spans

| Path | Byte fields and scope |
| --- | --- |
| `owned_frames` | `data_bytes` contains encoded complete publishes, partial bodies or WOOF pieces carried by Waggle. `control_bytes` covers intrinsic group/ID and metadata values for a single object. `framing_bytes` covers the keys, length prefixes and recognized encoding fields with that same unique object owner. |
| `reference_control` | `reference_bytes` covers standalone GossipSub IHAVE, IWANT and IDONTWANT spans with one established native object reference. Count every occurrence including its ID field header. Include other fields and container framing only where they exclusively serve that one object. |

Attribute only I/O prefixes from the selected boundary. Use the encoded spans of origin, fan-out, forwards, cached replies and retries. Counting a native claim such as a metadata-only WOOF entry does not certify the claimed object. Bind each supported publish or piece entry to its actual native key even when an application-level result fails later. A local reconstruction or queue operation alone adds no stream bytes. Combined WOOF request and holdings metadata stays one control value.

Keep shared framing, topic maintenance such as subscription/GRAFT/PRUNE, protocol-wide controls, unknown extensions, unsupported paths and unresolved object references outside the owned bytes. A header covering several native objects can still have one topic owner. Multi-ID advertisement topic fields and headers with multiple owners stay shared. An object-only producer needs no exhaustive residual classification. Object-owned spans are a subset of protocol bytes and can overlap the topic partition. Report the views separately. A modeled allocation of shared bytes can accompany the measured figures with its own method and scope. Never call the remainder of total minus selected object bytes framing.

### Native keys and verified aliases

Each row carries `kind`, exact `topic` including fork scope, and the original `native_id` as lowercase hex. The process context supplies protocol, chain and `id_rule` and `id_scope` for that kind. Key by network, genesis root/time, protocol, kind, full topic, rule and native ID. For `id_scope=process`, include the process UUID. Use `network` only when identical rules and topics yield the same native identity across processes. Document the versioned rule and any normalization in the context's hook or instrumentation revision. Keep complete GossipSub MessageIds and partial group IDs in their distinct kind/rule scopes. The registered WOOF aggregate path uses its [48-byte native ID](pq.md#pq-encoding-and-identity). Native IDs and aliases appear only in logs.

An optional `alias` declares a versioned semantic rule, exact commitment, verified origin slot and bounded provenance naming the verified source hook or evidence reference. A row can provide an alias without bytes when verified evidence arrives later. Declare evidence as `verified_typed_object` or `verified_native_binding`. WOOF and partial groups require a verified binding to the claimed native ID. A claimed native ID, a matching slot/actor or an unverified peer assertion alone cannot establish an alias. A distinct signed workload may share these fields. Retain native bytes even when aliases are absent or conflict, and leave the semantic join unresolved when one native key has conflicting verified mappings.

- For aggregate and individual votes, include the full object/commitment domain in the rule. A vote alias preserves actor, slot, complete vote data and flags. Preserve distinctions relevant to the rule, including competing variants and proof/signer commitments where needed.
- Use the established beacon message root for blocks and a proven signed-envelope commitment for envelopes. An associated beacon root and execution hash alone do not identify an envelope.
- `da-column-v1` uses the verified beacon block root as `commitment` and the verified `column_index`. Keep the verified slot too. Bind both complete sidecars and partial groups using typed evidence for root and index. A subnet label or group root alone is insufficient. Two columns sharing a root but with different indices are distinct.

Compare independent origin cohorts or predefined duty strata across GossipSub and WOOF over Waggle. Join the same object across protocols only after proven, compatible bindings to the same versioned commitment, including fork/signing domain as applicable. Similar native IDs do not establish that relationship.

### Batches, seals and cohort coverage

Capture additive deltas in disjoint half-open windows `[window_start_unix_ns, window_end_unix_ns)` for one process/context, protocol and direction. Assign bytes to the window of the positive I/O operation, including RX resolved after the read. Use a monotonic process clock to order operations and close windows after a bounded drain. Map window bounds to source UTC while alignment is reliable. A pending span that cannot settle by closure makes that window partial. Use an orderly drain where possible, keep capture nonblocking and bound live keys, outstanding windows, wire scratch and pending export state. Overflow preserves unrelated capture and marks the affected window partial. A source receipt, publication, tracker closure or pool insertion never closes this accounting window.

The event uses the common envelope and `eth.cl.traffic.` payload prefix. Its source timestamp is the actual UTC reading at batch or seal creation. For an aligned window this is at or after window end. The payload contains protocol, direction and window bounds and exactly one of the following fields.

- `batch` has zero-based `index` and 1–64 rows. A window has at most one positive byte delta per native key. Include only the byte fields of observed paths. Values and their per-row sum are exact nonnegative signed-int64 integers, with a positive total for each byte row. Alias-only rows carry no byte values.
- `seal` gives the expected count of contiguous batch indices starting at zero, including zero for an idle window. It carries `status` (`complete` or `partial`) and `unresolved_bytes` for counted candidate spans in declared paths that could not be assigned to one native object. A complete seal requires `capture_lost_bytes=0`. A partial seal gives known loss bytes when measurable and omits that field when the quantity is unknown. Ordinary unresolved ownership remains distinguishable from telemetry loss. A missing seal leaves coverage unknown.

On a detected clock step or unreliable UTC mapping, stop claiming exact coverage for each affected capture. Retain any affected open window's already chosen bounds and emit its seal as `partial` with `clock_uncertain_since_unix_ns`. Set the same field on affected batches created after detection. If detection follows the last seal and there is no open window, mark the first resumed window and seal it as partial. The field is a conservative lower bound for the discontinuity, at or before both window start and the actual record timestamp. Use zero if the lower bound is unknown. A marked record can carry an earlier source timestamp after a backward step. Keep the measured timestamp. Resume new windows only after alignment is reliable at a nonoverlapping bound, and leave skipped intervals as gaps.

A clock marker makes every overlapping window for that process, protocol and direction ineligible for exact UTC cutoffs or sparse zeros. Its affected interval runs from the marker's lower bound up to the marked window's end, so a backward step can also censor a previously sealed window. Preserve the observed byte deltas; a clock marker asserts uncertainty in time placement. A missing partial seal does not undo a marker observed on a batch. Use the host clock evidence for exact alignment, including when capture stops before a marker can be emitted.

Use the same process/sequence identity and stable row order for a retransmission. Count an identical retried batch only once. Detect a conflicting event, a batch index or seal reused under a different event identity and a second byte delta for the same native key/window. Keep conflict evidence and withhold exact coverage for affected data. Scope row identity by process, event sequence and row position. Missing or late contexts and batches can resolve later. A collector acknowledgment alone does not establish complete storage. Process restart creates a separate segment; crashes, missing seals, missing indices, unresolved ownership and lost windows leave affected coverage unknown.

Freeze the eligible origin cohort, sender set, native identity scope and follow-up before comparing runs. Base the distinct-origin denominator on independently identified eligible handoffs, including known objects with no peers or failed encoding, queueing or delivery. Use duty failure separately when no object exists. Receive-cache admissions are observations at a local hook and cannot supply this denominator. The declared positive `followup_ns` runs from the end of the last eligible origin slot; start observing before eligible handoffs. Match the chosen cohort window boundaries to the delta windows for exact cutoff accounting. Writes after the deadline appear in later windows if capture continues and are outside the original follow-up total. Treat an unobserved tail as unknown.

Left-join eligible origin keys to covered sender segments. Sparse absence implies a zero only for a declared path with the complete contiguous window sequence, all batches, zero relevant losses/unresolved bytes and established native identity. A zero for a sender subset only describes those senders. Exact cohort comparisons require the documented origin and sender coverage and all needed identity bindings. Sampling and fractional population estimates are outside this initial contract.

## Existing aggregate traffic

Keep `pq.aggregate_traffic` scoped to complete GossipSub payload copies. It and `eth.cl.gossip.*` are independent measurements of overlapping scope: never add them, and never fill one from the other. This profile defines no mirror or reconciliation between them.

## Ingestion, analysis and rollout

A receiver must accept the immutable traffic context, registered profile counters and optional object-byte records. See [ingestion](../guides/ingestion.md#optional-bandwidth-profile). Preserve exact integer values, source start/end timestamps, temporality, resource identity (`service.instance.id`, `eth.node.id`, `service.name`) and attributes. Deduplicate retried points by process, instrumentation scope, metric, attributes and start/end time. Unknown or late contexts do not invalidate otherwise valid points. Source logical node identity is distinct from the collecting service's identity.

For each direction and matched interval, reconstruct the attributed dissemination categories by summing covered encoded GossipSub representations and Waggle fields once per path. An aggregate category can include both protocols if both are active. Include DA body and metadata each once when both are within scope. Keep uncompressed observations separate. Add covered framed consensus Req/Resp once for a total attributed CL application view, retaining its method breakdown and all uncovered paths.

This sum combines decoded receive/accepted-buffer observations and actual streamed Req/Resp. Total stream bytes already include streamed GossipSub, Waggle and Req/Resp, with additional framing/control. Show stream and attributed totals separately and report signed accounting differences with coverage and clock alignment. A gap is neither zero nor an overhead measurement. Keep matched whole-window totals alongside phase profiles.

Brakebear collection remains a separate infrastructure contract and deployment. Join it by logical node/host/service mapping and bounded time intervals with clock coverage, not a fabricated common process UUID or byte-total equality. Shared namespaces, exemptions, BN/EL limits and provider caps are infrastructure facts. A provider cap may remain unknown. No new Brakebear schema is standardized by this document.

Rollout: receiver/schema/storage/query support → client/library hooks and conformance tests → small paired client/Brakebear pilot → measured overhead and collection cohort → geometry experiment. Source/configuration claims require runtime verification. Collector failure must not affect gossip/shaping. Keep existing ordinary Prometheus scrapes; no 10 Hz scrape of every metric is required.

## Required conformance and pilot tests

`tools/validate_bandwidth.py` checks saved context shapes/sequences, lossless OTLP protobuf round trips and the metric registry; `tools/live_check.py` sends context and metric fixtures through Weaver. Neither is **a live hook test**. Implementers must also exercise:

1. Repeated copies, forwarding, invalid/subscription-rejected messages, multiple publishes/RPC, and malformed whole frames outside attributed scope.
2. Exercise closed, full and missing peer buffers, partial batch admission, immediate rejection and later failure. For the legacy GossipSub and Waggle TX metrics, count accepted peer-queue handoffs and keep them after later failure. For protocol and object TX, script an accepted queue handoff followed by reset before any write. Both accepted-I/O byte views must stay at zero.
3. Partial bodies, metadata-only entries, split/mixed complete/partial peers and local reassembly without fabricated full copies.
4. Actual point intervals under load, idle totals, restart, and capture/export loss. Unobserved directions export no series.
5. Fork-topic changes and `pq.aggregate_traffic` enabled alongside, without shared state or double counting.
6. Collection-off/on with the same workload and an unavailable collector; verify CPU/memory/export volume and preserve existing encoding/queue fast paths.
7. For the optional P2P counters, known bidirectional bytes over every supported transport, protocol version fallback, negotiation success/failure, partial I/O, malformed and error responses, empty requests, and multiple response chunks. On aligned quiescent reads, verify that the known-method sum is within the all-stream total. Exercise coalesced selection and payload on stacks that support it.
8. For Waggle, exercise piece-only, metadata-only, combined, ID-only, empty and malformed-inner entries, repetitions, malformed outer frames, successful/failed queues, and no-op sends. Verify one entry increment and the exact three exposed lengths. Test inactive paths, unsupported hooks and observed idle zero independently.
9. For protocol totals and partitions, script partial and vectored I/O, queue-only traffic, positive I/O before reset, repeats, mixed topics in one category, maintenance, unknown fields, ID evidence expiry/conflict and a read-ahead prefix. Verify conservation at settled endpoints, including loss and unresolved spans. Exercise selected Waggle traffic without supported application attribution and verify that its positive I/O still appears in the carrier total.
10. For observed object paths, verify independent TX-only operation, positive rows above 2⁵³, missing seals and batches, restart, capture bounds, late writes and aliases, conflicting retries, complete/partial column bindings with the same root and distinct indices, and forward/backward clock steps that censor UTC cutoffs without changing source timestamps.
11. Controlled restriction on 2–4 isolated pilot hosts; validate mappings, actual limits, payload-vs-interface differences and queue behavior before interpreting mainnet projections.

The profile does not claim observed overhead, complete network coverage or sufficient sampling from a specific number of hosts. Cohort design should cover clients, resource/bandwidth tiers and regions, remain stable across comparisons, and state excluded nodes/paths.
