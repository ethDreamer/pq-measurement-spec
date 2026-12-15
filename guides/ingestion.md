# Ethereum telemetry ingestion

This guide applies the [wire 0.6 contract](../spec/common.md) to collector/router and Xatu ingestion. Start with the [shared export configuration](../spec/common.md#standard-exporter-configuration). Publish the receiver address, TLS/authentication setup and batch/message-size limits with the deployment. Exporter and collector failures must leave validator duties unblocked.

## Reconstruct the canonical event

Use [wire dispatch and typed attribute mapping](../spec/common.md#wire-representation). Store ObservedTimestamp, arrival time and display Body separately if retained. Resolve PQ points and references by their embedded process identity, which may differ from the emitter. Bound and version any quarantine path for unknown families.

For PQ, use the [registered events and shape](../schemas/pq.schema.json), [capture rules](../spec/pq.md) and [example records](../tests/fixtures/pq/examples.json) together. Check the declared [batch applicability](../spec/pq.md#aggregate-events) before interpreting an absence of `pq.validation_batch`.

For [WAP](../spec/wap.md), preserve `pq.wap`, `pq.wap_requests`, `pq.wap_acceleration`, `pq.wap_suppression_ready`, `pq.wap_suppression` and the optional `pq.wap_service` event. Keep index order, both time anchors and unsigned sentinels. Count unresolved contexts for service and suppression records too. For acceleration, retain the assigned arm and actual activation independently, preserve both eligibility snapshots and closure, and join exact duty revisions across process boundaries when available.

## Validation, identity and delivery

Apply Draft 2020-12 with UUID checks and [family reference validators](tooling.md#static-and-round-trip-checks). Keep bounded rejection diagnostics. Use the shared logical retry key and preserve conflicts. Resolve context by family, process and context ID, and resolve references by their embedded process and ID out of order. Keep unavailable receipt identity separate from a genuine unresolved ref, and use the latter for joins when the referenced row arrives. For aggregate context coverage, count one unresolved context per deduplicated publication, complete receipt, incomplete receive or processing record whose process-qualified context is absent. Several distinct records can refer to the same missing context. Retain the records and recompute unresolved counts when late contexts arrive.

Match PQ messages using [chain/topic/transport/identity-rule compatibility](../spec/pq.md#pq-encoding-and-identity) and [publication eligibility](../spec/pq.md#aggregate-publication). For incomplete receives, preserve the terminal native tracking reference and keep it outside receipt-to-processing joins. Persist the independent Waggle readiness point and optional typed progress attachment on both receive outcomes. Preserve context rule, local tracker, exact offsets, sentinel and omitted attachments. Report readiness, complete, usable, terminal-incomplete and unknown receiver coverage using a documented cutoff. Keep `production`, `experiment` and `replay` distinct, and label incompatible timing and traffic scopes.

## Storage and analysis requirements

Xatu protobuf names, field numbers and table layouts are implementation choices. They must preserve the canonical record losslessly. A raw canonical representation plus typed, indexed columns is acceptable. At minimum, keep event/version/node/process/context identity, source time, sequence and mode readily queryable, with full typed event payload and ingestion/validation metadata retained.

Preserve the distinction between an omitted optional field, explicit `{missing: ...}`, and a measured zero. Do not default missing byte counts, timestamps or durations to zero. Only subtract monotonic timestamps sharing the same clock/process identity. Cross-node wall-clock intervals require the host clock-offset/error data; retain negative or uncertain intervals as flagged data rather than clamping them.

For `pq.aggregate_traffic`, retain all ten ordered 100 ms buckets. Each batch represents one second for one topic. If flattening, retain the original event key and bucket index so retries cannot duplicate counts. Traffic `window_start` and envelope close timestamps are nominal boundary labels derived from one paired UTC/monotonic anchor, not actual timer wakeup samples. The encoded UTC-minus-monotonic offset stays fixed over that observer/process lifetime. Use host clock metadata to flag uncertainty/steps, and never substitute collector arrival time. Derive bucket times from `window_start` and index; do not spread the total uniformly across the second. Do not expand a missing interval into zero traffic or add these payload counts to overlapping cumulative/network counters.

Traffic RX includes decoder-delivered duplicate/invalid publish copies; frames rejected before topic/payload decoding are outside the attributed scope. Traffic TX counts successful per-peer queue handoffs, even if they later expire or fail delivery. Failed enqueue attempts do not count. Keep these payload-copy totals distinct from interface bytes and confirmed deliveries.

Maintain separate receiver/router rejection, loss, retry and lag metrics. These complement client export-loss counters. Provide a node/time mapping to existing host and traffic metrics; this stream does not replace them.

### Exporter and ingestion health

Collect the [exporter-health minimum](../spec/exporter-health.md) from **every emitting process**, including a separate VC, alongside receiver/router and output-processor metrics. Use existing private endpoints and stable node/job/instance labels; map the BN and VC separately even when their OTLP `eth.node.id` is shared. An integrated process needs only one scrape. Publish target selectors, metric/label compatibility mappings, applicability and SDK visibility limits with the rollout configuration. Check target `up`, supported zero-initialized series, process resets, scrape gaps and remote-write failures in the same interval as event analysis. A missing target or lazy/unsupported series must not become zero loss.

The [sender accounting rules](../spec/exporter-health.md#partial-rejection-and-unconfirmed-delivery) distinguish logical records, failed calls, rejected submissions, receiver acknowledgements and legacy opaque SDK success. Preserve the deployed revision of each metric mapping. Use counter-aware `rate`/`increase` per target before aggregation. Retries can repeat receiver attempts, partial responses carry counts without record identities, and a sender timeout can occur after remote admission. Use raw event deduplication and lifecycle reconciliation alongside operational health.

For Xatu, collect receiver outcome counts alongside processor queue, drop, export and failure metrics. Verify the deployed acknowledgement boundary, including which configured output admissions it covers and how the receiver reports filtering, rejection and unavailable outcomes. A receiver capable of reporting known admission outcomes can return an aggregate partial acknowledgement for mixed outcomes. A retryable whole-request status for a known transient admission failure is appropriate when the receiver can establish that the request had no output side effects. Verify older `accepted` metrics by revision because the boundary may precede sink queue admission. Collect downstream health and check ClickHouse freshness to establish storage progress.

## Acceptance and rollout

Before accepting production measurements:

1. Encode the canonical examples into OTLP and round-trip them through the router/Xatu path without changing types, timestamps, IDs, missing values or arrays.
2. Check valid/invalid records in [conformance-shapes.json](../tests/fixtures/pq/conformance-shapes.json), then the lifecycle and arithmetic cases in [conformance-cases.json](../tests/fixtures/pq/conformance-cases.json).
3. Test duplicate delivery, conflicting keys, out-of-order context, restart, unsupported versions, unavailable collector and partial/lost traffic windows.
4. Confirm queries can join one admitted/completed operation, one duty and its selected result, and a publication/receipt pair across two clients using real fixtures for each deployed identity rule. Confirm the GossipSub native ID and WOOF header root independently. Exercise a failed reconstruction followed by a real later delivery, plus an eligible receiver with no receive-side evidence.
5. Exercise the exporter-health conformance cases in a controlled environment on each supported sender transport. Verify structured partial-success visibility, no partial-success retry, counter units and deltas, and scrape coverage and resets for all emitting BN/VC/worker processes. Record opaque SDK paths as conformance gaps. Confirm receiver and processor losses remain visible alongside sender health.
6. Pilot collection on a few nodes and compare enabled/disabled overhead, exported volume, losses and ingestion lag before expanding coverage.

Use the [Weaver registry and commands](tooling.md) to live-check the exported event names and attributes. Continue to run the JSON Schema and lifecycle checks: structured `any` attributes need nested validation, and Weaver cannot prove timing hooks or causal relationships.

The repository's [validation result](../tests/validation.json) records the checks actually performed on fixtures and tooling only. It is not evidence that an OTLP-to-Xatu router or any client exporter has already passed these acceptance tests.

## Wire compatibility

Follow the [wire 0.6 migration guide](migrating-to-wire-0.6.md). Coordinate client images, selectors, receiver protocol/authentication and router mappings. Verify a real new-format record through storage before fleet rollout.

## Decoded metadata and unique usable participation

Apply [decoded aggregate metadata and signer coverage](../spec/pq.md#decoded-aggregate-metadata-and-signer-coverage) and the [metadata validator](../tools/metadata.py). Keep full data roots, per-attempt committee context, path-dependent compressed lengths and typed sizes/bits. Check immutable claims across compatible observations. Set value limits to preserve the 516-character bitlist and reject truncation. Report metadata and assignment gaps by hook revision. Count cutoff-specific usable signers only from measured insertion times and compatible resolved assignments. Preserve original first-receipt joins without manufacturing identity.

## CL object ingestion

Use the [shared wire dispatch](../spec/common.md#wire-representation) and [CL context keys](../spec/cl.md#context-and-clocks). Keep original source clocks and missing markers in storage and queries.

Minimum implementation requires new-family converters, decorated-event protobuf enum/oneof/payload entries, event-ingester routes/allowlists, sink routing, actual ClickHouse migrations and query/API fields. Reuse existing generic OTLP decoder, resource envelope, bounded processor/admission and exporter acknowledgement behavior. Add context and lifecycle tables or equivalent typed storage with source/attempt/object/message/outcome/clock fields. Keep legacy block/envelope SSE tables as labeled supplementary observations: their callback times are not equivalent to early receipt and their readiness semantics vary by client. No duplicate SSE schema or broad per-peer tracing is needed.

**Receiver-first rollout is mandatory.** Older receivers can acknowledge and discard unknown event/version combinations. Provision converter/filter/storage/query support before canary emission. Observe unsupported-event counters, sink/drop metrics and actual persisted records; a 200/OK alone proves neither ingestion nor conformance. Then enable `--telemetry-events=cl` or `pq,cl` on supporting clients using the existing logs endpoint. A client implementing only PQ rejects the new selector. Do not change a running collector endpoint or implicitly enable tracing.

Validate persisted data, not just fixture serialization:

1. Independently select all five applicable CL event types from each source process; verify version, exact nanoseconds, unique `(process_id,event_seq)`, stable retry payload and resolvable immutable CL contexts after restart/reordering. Conflicting retries are errors, not replacements. Mixed PQ records still round-trip unchanged.
2. Join original receipts by genuine process-qualified references. Retain unavailable IDs, unresolved refs and missing roots separately. A changed message ID/kind/context on that reference is a conflict. Match published and received Gossipsub objects by network genesis root/time, compatible message-ID algorithm, full topic and gossip ID, then verify decoded kind/root/slot and envelope fields agree.
3. Require verified origin evidence and distinguish API submission, self, RPC repair and republication. Apply [publication result eligibility](../spec/common.md#publication-capture) to origin candidates and preserve other publication attempts. Cross-protocol envelope tuple matches lacking a signed/content root remain candidates, not exact byte-identity matches.
4. Report first-receipt coverage against healthy expected receivers and contemporaneous objects/slots. Show missing contexts/receipts, unsupported hooks, resets, dedup/summary-state losses, exporter drops, ingress filtering and clock sync/uncertainty. Do not interpret missing rows as zero latency or silently discard them from denominators.
5. Check handoff-to-receipt source UTC intervals with combined clock uncertainty. Preserve negative cross-node intervals and asynchronous-return ordering. Apply the [CL processing order](../spec/cl.md#receipt-and-processing-lifecycle) to same-process monotonic points, including decode before dispatch and validation spanning decode. Keep independent DA/EL/import stages and missing markers; do not pool legacy SSE timestamps into those columns.
6. Run the [client and canary acceptance scenarios](implementing-cl.md#acceptance). Check persisted identity, exact source time and results with sender, receiver and downstream health.

The CL observation rate scales with objects and observing processes. At 185 observing processes and 12-second slots, two objects per slot give roughly 31 receipts/s plus their processing summaries and origin publications (~62 events/s normally, excluding contexts/retries). At 1 KiB/event this is about 5.5 GB/day uncompressed before storage replication. Measure actual record sizes and retention; keep bounded dedup/summary state, per-event sender health and clock collection. Native stage results add the [separately estimated stage-event rate](../spec/cl-stages.md#analysis-and-collection-acceptance); experiment-specific announcement/reconstruction additions must not alter the established whole-object baseline.

## Optional PTC vote timing

Use the existing CL routes for the three [PTC vote records](../spec/cl-ptc.md). Extend strict context/object validation, the PTC kind and receipt object in the event converter, persisted nested or typed fields, and queries for both the signed vote root and native message ID. Verify a persisted publication/receipt pair and both identity modes before enabling `cl-ptc` on a fixed cohort. Account for its distinct [collection volume](../spec/cl-ptc.md#collection-volume).

For both vote profiles, persist the declared `slots_per_epoch` and ordered `slot_positions` on the process-qualified context. Resolve the context before checking publication or receipt against its policy. Keep out-of-order records unresolved until their context arrives. Exclude out-of-sample vote slots from receipt fractions and misses. Use [receiver-first registry rollout](migrating-to-wire-0.6.md#registry-0160) for historical and current policies.

## Optional individual attestation timing

For [`cl-attestation`](../spec/cl-attestation.md), extend existing CL context/publication/receipt converters and storage for the new kind, routing field and sampling declaration. Route `eth.cl.attestation_subscription` by exact name to the CL schema and persist fork, operation, subnet IDs, subscription sequence and original paired clocks. Resolve node/process/context and transport before replay. Retain unresolved records, sequence gaps and empty snapshots. Deduplicate by the existing export identity, then replay each fork stream in local subscription order. Validate a persisted pair, effective joins and leaves, missing-delta recovery and overlap of two fork digests before enabling the profile. Budget receipt and history volume [separately](../spec/cl-attestation.md#collection-volume).

## Native CL stage results

Apply the CL rollout and exact routing above to [`eth.cl.object_stage`](../spec/cl-stages.md), including converter, allowlist, protobuf, storage, query and health support. Store stages independently of `object_processed`. Preserve original paired clocks, identities, stage, outcomes and optional references. This addition leaves legacy SSE timestamps and PQ records unchanged.

Store valid stages even when related context, receipt or attempt rows are absent or arrive later. Preserve unresolved references, conflicting identities and later actual outcomes. A late stage is not a receipt retry; the processing summary's two-slot limit does not apply. Use bounded context lookup or durable storage, and the [stage analysis rules](../spec/cl-stages.md#analysis-and-collection-acceptance) when reconciling observed and censored stages.

## Orbit proposer and verifier profile

Deploy exact-name routes for `eth.orbit.context`, `eth.orbit.duty_scheduled`, `eth.orbit.duty_completed`, `eth.orbit.proposal_attempt` and `eth.orbit.block_verification`. Strip `eth.orbit.` from each top-level payload attribute once and validate the [Orbit schema](../schemas/orbit.schema.json) and [lifecycle rules](../spec/orbit.md). Keep typed nested fields and missing-value reasons. Existing PQ or CL routes do not establish Orbit coverage. The emitter may select Orbit alone. Deploy matching converters, event allowlists and storage before enabling the new producer routes.

Persist source points, modes, immutable contexts and the effective limits, the process-qualified duty revision and both attempt identities. Preserve nominal publication target, actual deadline, packing timing and outcome, assessed eligibility scope, selected counts, slashing reservation and selection, ordinary limit, signed and candidate roots, verification counters with coverage and CL references. Reassemble from exact context, duty revision and attempt keys after out-of-order export. Do not merge concurrent builds or receiver reprocessing by block root. An unexposed reference, a missing referenced row, an ambiguous alias and a real zero have separate representations.

For acceptance, persist a published duty with a matching CL publication, a failed signing after successful packing, a superseded revision and a miss with a different abandonment cutoff. Verify a fully counted receiver and a partial/invalid verification followed by a retry for the same root. Cross-check existing CL publication and processing references against the original object and node, and confirm `orbit` accepts no legacy PQ dependency and adds no duplicate CL events. Follow the shared health checks during independent Orbit route rollout.

## Optional bandwidth profile

Dispatch `eth.cl.traffic_context` and `eth.cl.traffic_object_bytes` by their exact names to [bandwidth.schema.json](../schemas/bandwidth.schema.json), with payload prefix `eth.cl.traffic.`. Receive the fixed [bandwidth metric names](../registry/bandwidth_metrics.yaml) over OTLP metrics. Do not route by the broader `eth.cl.` prefix alone. `--telemetry-events=bandwidth` is independent of PQ and CL lifecycle selectors. See [the bandwidth specification](../spec/bandwidth.md) for the authoritative contract.

Store cumulative Sum points with exact integer values, start/end nanoseconds, temporality, instrumentation scope, resource identity and attributes. Keep strict context schema dispatch. For Xatu, extend the existing traffic-context converter and storage for the optional fields, and allowlist the registered Waggle and P2P metric names on the generic sum route. Existing [Xatu generic sum storage](https://github.com/ethpandaops/xatu/blob/0a321f0e465de40c5206f4a1a44ea3e3bf92286f/deploy/migrations/clickhouse/xatu/040_otel_metrics.up.sql#L4-L21) uses Float64. Its [Sentry rejects integer values above 2⁵³](https://github.com/ethpandaops/xatu/blob/0a321f0e465de40c5206f4a1a44ea3e3bf92286f/pkg/sentry/otlp/datapoints.go#L250-L267). Deploy lossless integer storage before collecting counters that can cross that implementation limit.

Contexts are immutable and process-qualified. Keep unresolved context rows visible for later resolution, preserve the order of gossip descriptors, and keep source node identity distinct from collector identity.

`pq.aggregate_traffic` and `eth.cl.gossip.*` are independent; never sum or substitute one for the other. A missing metric point for an observed series is unknown. Unobserved directions emit no series. Treat known-method RPC totals as subsets of total stream I/O, with any undeclared or uncovered methods outside the attributed sum.

Store object-byte batches and coverage seals as typed logs with source interval, protocol, direction, process, context, event sequence, batch index and row position. Keep signed-int64 bytes throughout ingestion, storage and queries. Resolve late aliases and contexts without rewriting native bytes. Retain conflicting retry evidence and partial windows. Apply clock uncertainty to every overlapping process/protocol/direction window before deriving sparse zeros from the matched origin cohort and complete coverage. A generic metric Sum route cannot represent these records.

Upgrade strict readers of older wire 0.6 registries and storage before enabling the new `protocol_io` field, protocol metrics or object-byte event. Verify real records and metric points through HTTP/gRPC, protobuf/storage/query round trips, raw source nanoseconds, out-of-order contexts, retried points, partial acknowledgements and downstream drops. Unknown-event acceptance is not proof of storage.

Brakebear interface/shaper/queue batches use a separate infrastructure contract. Join through deployment node/host/service identities and clock-aware intervals. Do not add payload and interface totals or call their difference protocol overhead. Production bandwidth profiles, infrastructure ingestion and client hooks are not implemented merely by publishing this contract.
