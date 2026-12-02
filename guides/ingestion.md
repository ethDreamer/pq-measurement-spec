# Ethereum telemetry ingestion

This guide applies the [wire 0.4 contract](../spec/common.md) to collector/router and Xatu ingestion. Start with the [shared export configuration](../spec/common.md#standard-exporter-configuration). Publish the receiver address, TLS/authentication setup and batch/message-size limits with the deployment. Exporter and collector failures must leave validator duties unblocked.

## Reconstruct the canonical event

Apply the [shared OTLP wire mapping](../spec/common.md#wire-representation) and strip the event family's payload prefix once. Dispatch by exact event name and declared schema version, then apply its schema. The generic envelope alone cannot admit an unknown family as PQ. If an intake policy retains unknown families, keep that path explicitly versioned and bounded.

| Record | Payload prefix | Schema |
| --- | --- | --- |
| Registered PQ events | `pq.` | [PQ schema](../schemas/pq.schema.json) |
| Five CL object lifecycle and native stage events | `eth.cl.` | [CL schema](../schemas/cl.schema.json) |
| `eth.cl.traffic_context` | `eth.cl.traffic.` | [Traffic-context schema](../schemas/bandwidth.schema.json) |

Preserve the emitter's resource and source identity. A nested PQ reference or timestamp may name another process, so resolve its `process_id` as emitted. Preserve separate node, service and process identities, exact integer/nanosecond types, lowercase hex IDs, explicit missing objects, array order and nested names. Reject duplicate attribute/map keys. Keep additional OTLP attributes, ObservedTimestamp, arrival time and display Body as separate metadata if needed. Unknown family payload keys fail the strict schema. Check derived `error.type` according to the applicable [PQ](../spec/pq.md#otlp-payload-mapping), [CL](../spec/cl.md#enablement-and-export) or [readiness](../spec/cl-readiness.md#exact-record-shape) rules without copying it into normalized `data`. Traffic contexts omit it.

For PQ, use the [registered events and shape](../schemas/pq.schema.json), [capture rules](../spec/pq.md) and [example records](../tests/fixtures/pq/examples.json) together. Check the declared [batch applicability](../spec/pq.md#aggregate-events) before interpreting an absence of `pq.validation_batch`.

## Validation, identity and delivery

Validate each reconstructed record with the schema for its event family and declared wire version. Follow the [dispatch table](#reconstruct-the-canonical-event) and use JSON Schema Draft 2020-12 with UUID format checks. Schema validity alone does not prove the lifecycle rules hold: for example, admission/completion fields must agree, references must resolve, and counts/times must follow the documented semantics. Retain validation status and reasons. Keep unsupported versions or malformed records in a bounded diagnostic/quarantine path with visible rejection counters rather than silently counting them as accepted events.

Deduplicate retries by `(process_id, event_seq)`. An identical record is a retry; different content under the same key is a conflict and must be flagged rather than overwritten. Transport delivery order is not event order. A restarted process gets a new UUID.

Resolve context by `(process_id, context_id)` and operation/duty/plan references by their embedded `(process_id, id)`. Context can arrive after the event. Retain unresolved records and expose unresolved status; use bounded caches and durable storage rather than unbounded memory. An incomplete operation or duty remains unknown, not a success, failure or zero-duration sample inferred from absence.

Across nodes, join aggregates using chain identity (network plus genesis root/time), full gossip topic and gossip ID. Client revision, instrumentation configuration and context ID are not part of the cross-node message key. A failed publication may lack a gossip ID and must still be stored, but cannot participate in a message latency join. Several publishers of the same message make causal attribution ambiguous.

Retain `production`, `experiment` and `replay` separately. Default actual-duty reports to production. Do not pool different backend/caller/RPC timing scopes or incompatible traffic accounting scopes without labeling them.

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
4. Confirm queries can join one admitted/completed operation, one duty and its selected result, and a publication/receipt pair across two clients using a real signed-message fixture. The illustrative example gossip IDs do not establish real client interoperability.
5. Exercise the exporter-health conformance cases in a controlled environment on each supported sender transport. Verify structured partial-success visibility, no partial-success retry, counter units and deltas, and scrape coverage and resets for all emitting BN/VC/worker processes. Record opaque SDK paths as conformance gaps. Confirm receiver and processor losses remain visible alongside sender health.
6. Pilot collection on a few nodes and compare enabled/disabled overhead, exported volume, losses and ingestion lag before expanding coverage.

Use the [Weaver registry and commands](tooling.md) to live-check the exported event names and attributes. Continue to run the JSON Schema and lifecycle checks: structured `any` attributes need nested validation, and Weaver cannot prove timing hooks or causal relationships.

The repository's [validation result](../tests/validation.json) records the checks actually performed on fixtures and tooling only. It is not evidence that an OTLP-to-Xatu router or any client exporter has already passed these acceptance tests.

## Wire compatibility

Follow the [wire 0.4 migration guide](migrating-to-wire-0.4.md). Coordinate client images, selectors, receiver protocol/authentication and router mappings. Verify a real new-format record through storage before fleet rollout.

## Decoded metadata and unique usable participation

Preserve `pq.metadata_status`, `pq.vote`, and `pq.sizes` on processing/publication summaries as typed attributes. Do not expect metadata on early receipt records. Join a processing summary to its own first receipt using `(receipt_attempt.process_id, receipt_attempt.id)` and check its full `message` identity; the summary's attempt is different on reprocessing. Do not depend on a second Xatu sentry having seen that message. Retain unresolved references and unavailable fields as coverage gaps. Out-of-order export and later reprocessing may fill gaps but cannot retroactively change the captured receipt time.

After schema validation, run the arithmetic checks in [tools/metadata.py](../tools/metadata.py): bitlist byte length, delimiter and zero unused bits, signer popcount, applicable committee-length equality and proof-versus-object size. Use [conformance-metadata.json](../tests/fixtures/pq/conformance-metadata.json) for valid/invalid records and cross-event joins. Weaver alone cannot validate these nested relationships. The SSZ bytes are a bounded lowercase hex string including the delimiter (up to 257 bytes, 516 characters); configure attribute-value limits accordingly and reject truncation. Do not export/store full proofs to recover this information.

Store complete AttestationData roots unchanged. They include the original payload-vote/index field; neither the committee index nor an observer's rewritten AttestationData is a replacement. For the same chain/topic/gossip ID, conflict-check exposed immutable decoded fields and uncompressed sizes across summaries. State-dependent committee contexts may differ between attempts; observed compressed lengths may differ between publication paths. Do not resolve conflicting immutable values with an arbitrary first/any row.

For each node/assignment and cutoff, union bit positions for each full data root using only summaries with captured production-pool `usable` time by that cutoff. A repeated processing attempt or export retry adds no signers. Keep invalid claims, accepted-but-not-inserted messages and published-only observations outside that usable union. A deferred but inserted aggregate is historically pool available, not necessarily eligible in the current block. This minimum does not track later pool removals/reorg invalidations, so the result is cumulative availability, not guaranteed current packing eligibility.

Resolved committee assignment is essential: slot/index alone can become ambiguous after a reorg. Map actual state identities to their ordered committees, or prove assignment equality; do not infer equality solely from slot/index or silently substitute the canonical state. Different state roots do not necessarily mean different committees. Missing committee/root/bitlist values must be reported in the analysis denominator. Without assignment resolution, retain per-message timing/counts and flag or partition signer unions as ambiguous. Absolute validator identities and eventual canonical inclusion require the corresponding state/committee and canonical-claim join; bitlists do not make that join automatic.

Record missing-field/status counts, including `limit_exceeded`, by client/hook revision. Malformed and never-decoded messages are intentionally exempt from decoded metadata. Successfully decoded but invalid/deferred/dropped messages retain the metadata that exists; it is not evidence of verification. Compressed size is measured only; never recompress or estimate it in the router.

## CL object ingestion

Dispatch the five [`cl` events](../spec/cl.md) by exact name and version to the matching [CL schema](../schemas/cl.schema.json). Strip one `eth.cl.` prefix and resolve context by family, process and context ID. Preserve the [source envelope and clocks](../spec/cl.md#context-and-clocks) through storage and queries, with collector time separate and nanoseconds intact. Keep explicit missing markers and apply the [CL OTLP mapping](../spec/cl.md#enablement-and-export).

Minimum implementation requires new-family converters, decorated-event protobuf enum/oneof/payload entries, event-ingester routes/allowlists, sink routing, actual ClickHouse migrations and query/API fields. Reuse existing generic OTLP decoder, resource envelope, bounded processor/admission and exporter acknowledgement behavior. Add context and lifecycle tables or equivalent typed storage with source/attempt/object/message/outcome/clock fields. Keep legacy block/envelope SSE tables as labeled supplementary observations: their callback times are not equivalent to early receipt and their readiness semantics vary by client. No duplicate SSE schema or broad per-peer tracing is needed.

**Receiver-first rollout is mandatory.** Older receivers can acknowledge and discard unknown event/version combinations. Provision converter/filter/storage/query support before canary emission. Observe unsupported-event counters, sink/drop metrics and actual persisted records; a 200/OK alone proves neither ingestion nor conformance. Then enable `--telemetry-events=cl` or `pq,cl` on supporting clients using the existing logs endpoint. A client implementing only PQ rejects the new selector. Do not change a running collector endpoint or implicitly enable tracing.

Validate persisted data, not just fixture serialization:

1. Independently select all five applicable CL event types from each source process; verify version, exact nanoseconds, unique `(process_id,event_seq)`, stable retry payload and resolvable immutable CL contexts after restart/reordering. Conflicting retries are errors, not replacements. Mixed PQ records still round-trip unchanged.
2. Join processed attempts to original receipts by process-qualified receipt ID; preserve unresolved references and missing roots. A changed message ID/kind/context on that reference is a conflict. Match published and received Gossipsub objects by network genesis root/time, compatible message-ID algorithm, full topic and gossip ID, then verify decoded kind/root/slot and envelope fields agree.
3. Require verified origin evidence and distinguish API submission, self, RPC repair and republication. Retain all competing publication attempts; report ambiguity instead of choosing an arbitrary causal origin. Cross-protocol envelope tuple matches lacking a signed/content root remain candidates, not exact byte-identity matches.
4. Report first-receipt coverage against healthy expected receivers and contemporaneous objects/slots. Show missing contexts/receipts, unsupported hooks, resets, dedup/summary-state losses, exporter drops, ingress filtering and clock sync/uncertainty. Do not interpret missing rows as zero latency or silently discard them from denominators.
5. Check handoff-to-receipt source UTC intervals with combined clock uncertainty and same-process mono decode/validation intervals. Preserve negatives and asynchronous-return ordering. Keep independent DA/EL/import stages and missing markers; do not pool legacy SSE timestamps into those columns.
6. Run the [client and canary acceptance scenarios](implementing-cl.md#acceptance). Check persisted identity, exact source time and results with sender, receiver and downstream health.

The CL observation rate scales with objects and observing processes. At 185 observing processes and 12-second slots, two objects per slot give roughly 31 receipts/s plus their processing summaries and origin publications (~62 events/s normally, excluding contexts/retries). At 1 KiB/event this is about 5.5 GB/day uncompressed before storage replication. Measure actual record sizes and retention; keep bounded dedup/summary state, per-event sender health and clock collection. Native stage results add the [separately estimated stage-event rate](../spec/cl-readiness.md#analysis-and-collection-acceptance); experiment-specific announcement/reconstruction additions must not alter the established whole-object baseline.


## Native CL stage results

Apply the CL rollout and exact routing above to [`eth.cl.object_stage`](../spec/cl-readiness.md), including converter, allowlist, protobuf, storage, query and health support. Store stages independently of `object_processed`. Preserve original paired clocks, identities, stage, outcomes and optional references. This addition leaves legacy SSE timestamps and PQ records unchanged.

Store valid stages even when related context, receipt or attempt rows are absent or arrive later. Preserve unresolved references, conflicting identities and later actual outcomes. A late stage is not a receipt retry; the processing summary's two-slot limit does not apply. Use bounded context lookup or durable storage, and the [readiness analysis rules](../spec/cl-readiness.md#analysis-and-collection-acceptance) when reconciling observed and censored stages.

## Optional bandwidth profile

Dispatch `eth.cl.traffic_context` separately to [bandwidth.schema.json](../schemas/bandwidth.schema.json), with payload prefix `eth.cl.traffic.`. Receive `eth.cl.gossip.*` over OTLP metrics. Do not route by the broader `eth.cl.` prefix alone. `--telemetry-events=bandwidth` is independent of PQ and CL lifecycle selectors. See [the bandwidth specification](../spec/bandwidth.md) for the authoritative contract.

Required Xatu changes: converter/validation and event-name registration; protobuf variants and server/sink routes; a traffic context table; and an OTLP metrics receiver storing cumulative Sum points with exact integer values, start/end nanoseconds, temporality, resource identity and attributes. Use new additive migrations coordinated with all pending migrations—this spec reserves no migration number. Contexts are immutable and process-qualified; unresolved context rows remain visible and can resolve later. Descriptor vectors retain ordering. Preserve source logical node separately from collector identity.

`pq.aggregate_traffic` and `eth.cl.gossip.*` are independent; never sum or substitute one for the other. A missing metric point for an observed series is unknown, not zero; unobserved directions have no series.

Receiver/storage support comes before canary client enablement. Verify real records and metric points through HTTP/gRPC, protobuf/storage/query round trips, raw source nanoseconds, out-of-order contexts, retried points, partial acknowledgements and downstream drops. Unknown-event acceptance is not proof of storage.

Brakebear interface/shaper/queue batches are a separate infrastructure contract, not `eth.cl.gossip.*` points. Join through deployment node/host/service identities and clock-aware intervals. Do not add payload and interface totals or call their difference protocol overhead. Production bandwidth profiles, infrastructure ingestion and client hooks are not implemented merely by publishing this contract.
