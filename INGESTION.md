# Ethereum telemetry ingestion — PQ event family

Target contract: `eth.telemetry/0.4`.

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
| `event_name` | LogRecord EventName. No legacy event-name attribute fallback. |
| `timestamp_unix_ns` | LogRecord Timestamp, converted to an exact decimal string. |
| `node_id` | Resource attribute `eth.node.id`. |
| `service_name` | Standard resource attribute `service.name`. |
| `process_id` | Standard resource attribute `service.instance.id`. |
| `schema_version` | Log attribute `eth.telemetry.schema_version`, exactly `eth.telemetry/0.4`. |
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

### Exporter and ingestion health

Collect the [exporter-health minimum](EXPORTER_HEALTH.md) from **every emitting process**, including a separate VC, alongside receiver/router and output-processor metrics. Use existing private endpoints and stable node/job/instance labels; map the BN and VC separately even when their OTLP `eth.node.id` is shared. An integrated process needs only one scrape. Publish target selectors, metric/label compatibility mappings, applicability and SDK visibility limits with the rollout configuration. Check target `up`, supported zero-initialized series, process resets, scrape gaps and remote-write failures in the same interval as event analysis. A missing target or lazy/unsupported series must not become zero loss.

The [sender accounting rules](EXPORTER_HEALTH.md#partial-rejection-and-unconfirmed-delivery) distinguish logical records, failed calls, rejected submissions, receiver acknowledgements and legacy opaque SDK success. Preserve the deployed revision of each metric mapping. Use counter-aware `rate`/`increase` per target before aggregation. Retries can repeat receiver attempts, partial responses carry counts without record identities, and a sender timeout can occur after remote admission. Use raw event deduplication and lifecycle reconciliation alongside operational health.

For Xatu, collect receiver outcome counts alongside processor queue, drop, export and failure metrics. Verify the deployed acknowledgement boundary, including which configured output admissions it covers and how the receiver reports filtering, rejection and unavailable outcomes. A receiver capable of reporting known admission outcomes can return an aggregate partial acknowledgement for mixed outcomes. A retryable whole-request status for a known transient admission failure is appropriate when the receiver can establish that the request had no output side effects. Verify older `accepted` metrics by revision because the boundary may precede sink queue admission. Collect downstream health and check ClickHouse freshness to establish storage progress.

## 5. Acceptance and rollout

Before accepting production measurements:

1. Encode the canonical examples into OTLP and round-trip them through the router/Xatu path without changing types, timestamps, IDs, missing values or arrays.
2. Check valid/invalid records in [conformance-shapes.json](conformance-shapes.json), then the lifecycle and arithmetic cases in [conformance-cases.json](conformance-cases.json).
3. Test duplicate delivery, conflicting keys, out-of-order context, restart, unsupported versions, unavailable collector and partial/lost traffic windows.
4. Confirm queries can join one admitted/completed operation, one duty and its selected result, and a publication/receipt pair across two clients using a real signed-message fixture. The illustrative example gossip IDs do not establish real client interoperability.
5. Exercise the exporter-health conformance cases in a controlled environment on each supported sender transport. Verify structured partial-success visibility, no partial-success retry, counter units and deltas, and scrape coverage and resets for all emitting BN/VC/worker processes. Record opaque SDK paths as conformance gaps. Confirm receiver and processor losses remain visible alongside sender health.
6. Pilot collection on a few nodes and compare enabled/disabled overhead, exported volume, losses and ingestion lag before expanding coverage.

Use the [Weaver registry and commands](REGISTRY.md) to live-check the exported event names and attributes. Continue to run the JSON Schema and lifecycle checks: structured `any` attributes need nested validation, and Weaver cannot prove timing hooks or causal relationships.

The repository's [validation result](validation.json) records the checks actually performed on fixtures and tooling only. It is not evidence that an OTLP-to-Xatu router or any client exporter has already passed these acceptance tests.

## 6. Version transition and future families

Version 0.3 strengthens aggregate-summary metadata and bitlist requirements relative to `eth.telemetry/0.2`; it retains the envelope layout, attribute mapping and enable/configuration controls. Route 0.2 and 0.3 through their own schema versions. Existing 0.2 metadata omissions cannot be upgraded into measured signer sets; do not relabel records or derive a bitlist from a signer count. The [0.2 source contract](https://github.com/ethDreamer/pq-measurement-spec/tree/54e255b742ef6046262ffca48193682fc80f7452) remains available. Earlier `pq.measurement/0.1` records also need a separate mapping; their structured Body is not the current wire format. Dual-format exporter support is not required.

For rollout, coordinate new client images, the event enable switch, receiver protocol/auth settings and the router mapping. Test a real new-format record before enabling a fleet. Do not assume a published specification means the client or Xatu router has been upgraded.

The shared envelope and resource identity are usable by future registered `eth.cl.*` and `eth.el.*` families. Route by version and registered event name, then apply that family's schema. Unknown names must not be accepted as PQ data merely because the generic envelope validates. Preserve unknown families only through an explicit bounded/versioned intake policy.

## 7. Decoded metadata and unique usable participation

Preserve `pq.metadata_status`, `pq.vote`, and `pq.sizes` on processing/publication summaries as typed attributes. Do not expect metadata on early receipt records. Join a processing summary to its own first receipt using `(receipt_attempt.process_id, receipt_attempt.id)` and check its full `message` identity; the summary's attempt is different on reprocessing. Do not depend on a second Xatu sentry having seen that message. Retain unresolved references and unavailable fields as coverage gaps. Out-of-order export and later reprocessing may fill gaps but cannot retroactively change the captured receipt time.

After schema validation, run the arithmetic checks in [tools/metadata.py](tools/metadata.py): bitlist byte length, delimiter and zero unused bits, signer popcount, applicable committee-length equality and proof-versus-object size. Use [conformance-metadata.json](conformance-metadata.json) for valid/invalid records and cross-event joins. Weaver alone cannot validate these nested relationships. The SSZ bytes are a bounded lowercase hex string including the delimiter (up to 257 bytes, 516 characters); configure attribute-value limits accordingly and reject truncation. Do not export/store full proofs to recover this information.

Store complete AttestationData roots unchanged. They include the original payload-vote/index field; neither the committee index nor an observer's rewritten AttestationData is a replacement. For the same chain/topic/gossip ID, conflict-check exposed immutable decoded fields and uncompressed sizes across summaries. State-dependent committee contexts may differ between attempts; observed compressed lengths may differ between publication paths. Do not resolve conflicting immutable values with an arbitrary first/any row.

For each node/assignment and cutoff, union bit positions for each full data root using only summaries with captured production-pool `usable` time by that cutoff. A repeated processing attempt or export retry adds no signers. Keep invalid claims, accepted-but-not-inserted messages and published-only observations outside that usable union. A deferred but inserted aggregate is historically pool available, not necessarily eligible in the current block. This minimum does not track later pool removals/reorg invalidations, so the result is cumulative availability, not guaranteed current packing eligibility.

Resolved committee assignment is essential: slot/index alone can become ambiguous after a reorg. Map actual state identities to their ordered committees, or prove assignment equality; do not infer equality solely from slot/index or silently substitute the canonical state. Different state roots do not necessarily mean different committees. Missing committee/root/bitlist values must be reported in the analysis denominator. Without assignment resolution, retain per-message timing/counts and flag or partition signer unions as ambiguous. Absolute validator identities and eventual canonical inclusion require the corresponding state/committee and canonical-claim join; bitlists do not make that join automatic.

Record missing-field/status counts, including `limit_exceeded`, by client/hook revision. Malformed and never-decoded messages are intentionally exempt from decoded metadata. Successfully decoded but invalid/deferred/dropped messages retain the metadata that exists; it is not evidence of verification. Compressed size is measured only; never recompress or estimate it in the router.

## CL object family addition

The independently enabled [`cl` family](CL.md) uses the same shared wire envelope `eth.telemetry/0.4`; it is not a reinterpretation of a PQ event. Dispatch **exact event name and version** to `cl.schema.json` for `eth.cl.context`, `eth.cl.object_published`, `eth.cl.object_received`, `eth.cl.object_processed`, and `eth.cl.object_stage`. Strip one `eth.cl.` prefix from payload attributes, preserving nested AnyValues; do not send these records through the strict PQ schema or infer family support from a dotted event name. `tools/otlp.py` demonstrates mixed-family protobuf transport; `tools/validate_cl.py` checks independent shape and lifecycle rules. The CL context namespace is independent of `pq.context`; lookup uses family, process and context ID. CL payload meanings remain unchanged; dispatch old 0.3 records using their preserved schema during migration.

Collector/API source clocks and node source clocks remain distinct. Store original source envelope/process/sequence and UTC/mono values unchanged; store ingestion time separately. A sidecar forwarding source records must preserve their source identity. Raw nanoseconds must survive query APIs without floating-point conversion or millisecond truncation. Timing missing states are not zero or null-without-reason. An optional envelope root may be unavailable; never compute expensive hashes in the collector merely to hide that gap.

Minimum implementation requires new-family converters, decorated-event protobuf enum/oneof/payload entries, event-ingester routes/allowlists, sink routing, actual ClickHouse migrations and query/API fields. Reuse existing generic OTLP decoder, resource envelope, bounded processor/admission and exporter acknowledgement behavior. Add context and lifecycle tables or equivalent typed storage with source/attempt/object/message/outcome/clock fields. Keep legacy block/envelope SSE tables as labeled supplementary observations: their callback times are not equivalent to early receipt and their readiness semantics vary by client. No duplicate SSE schema or broad per-peer tracing is needed.

**Receiver-first rollout is mandatory.** Some existing receivers (including the audited Xatu PQ release) acknowledge and discard unknown event/version combinations. Provision converter/filter/storage/query support before canary emission. Observe unsupported-event counters, sink/drop metrics and actual persisted records; a 200/OK alone proves neither ingestion nor conformance. Then enable `--telemetry-events=cl` or `pq,cl` on supporting clients using the existing logs endpoint. A client implementing only PQ rejects the new selector. Do not change a running collector endpoint or implicitly enable tracing.

Validate persisted data, not just fixture serialization:

1. Independently select all five applicable CL event types from each source process; verify version, exact nanoseconds, unique `(process_id,event_seq)`, stable retry payload and resolvable immutable CL contexts after restart/reordering. Conflicting retries are errors, not replacements. Mixed PQ records still round-trip unchanged.
2. Join processed attempts to original receipts by process-qualified receipt ID; preserve unresolved references and missing roots. A changed message ID/kind/context on that reference is a conflict. Match published and received Gossipsub objects by network genesis root/time, compatible message-ID algorithm, full topic and gossip ID, then verify decoded kind/root/slot and envelope fields agree.
3. Require verified origin evidence and distinguish API submission, self, RPC repair and republication. Retain all competing publication attempts; report ambiguity instead of choosing an arbitrary causal origin. Cross-protocol envelope tuple matches lacking a signed/content root remain candidates, not exact byte-identity matches.
4. Report first-receipt coverage against healthy expected receivers and contemporaneous objects/slots. Show missing contexts/receipts, unsupported hooks, resets, dedup/summary-state losses, exporter drops, ingress filtering and clock sync/uncertainty. Do not interpret missing rows as zero latency or silently discard them from denominators.
5. Check handoff-to-receipt source UTC intervals with combined clock uncertainty and same-process mono decode/validation intervals. Preserve negatives and asynchronous-return ordering. Keep independent DA/EL/import stages and missing markers; do not pool legacy SSE timestamps into those columns.
6. Canary both kinds with each originating client and receiving client, wrong/deferred/duplicate/encode-failure/no-peer paths, collector outage/partial acceptance/restart, and collection-off/on overhead. A full 40-epoch rotation cycle is a useful PQ control window, extended until each client has real originating examples. No static schema test establishes live hooks, network ID equivalence or deployed images.

The CL observation rate is proportional to objects/nodes, not validators/peers: at 185 observing processes and 12-second slots, two objects per slot give roughly 31 receipts/s plus their processing summaries and origin publications (~62 events/s normally, excluding contexts/retries). At 1 KiB/event this is about 5.5 GB/day uncompressed before storage replication. Measure actual record sizes and retention; keep bounded dedup/summary state, per-event sender health and clock collection. Native stage results add the [separately estimated stage-event rate](CL_READINESS.md#analysis-and-collection-acceptance); experiment-specific announcement/reconstruction additions must not alter the established whole-object baseline.


## Native CL stage results

The `cl` selector includes [native readiness results](CL_READINESS.md) as `eth.cl.object_stage` under the unchanged envelope. Add exact conversion/schema and server dispatch, protobuf/storage/query routes, event allowlists and counters before enabling the revised `cl` selector. Xatu #1004's original four-event implementation is not sufficient. Preserve `stage_id`, stage-specific outcome/reason, paired source `observed`, decoded object identity and optional `related_receipt`/`related_attempt` references losslessly. Add a stage result table or equivalent typed storage; this is not an in-place update of `object_processed`.

A stage after processing terminal or two slots is valid. No artificial processing attempt is needed. Retain unresolved context/reference rows, conflicting object IDs, non-final EL statuses and later real outcomes. `tools/readiness.py` adds reference checks; a valid record without its receipt/context must still be stored. No collector may replace source stage time with SSE arrival, current cache state or a processing finish. Keep missing data explicit and existing PQ behavior intact.

For each experiment, validate native hook scope and ingress coverage, including data-last availability, long-running work, optimistic import, EL SYNCING/ACCEPTED→VALID, errors/cancellation and unavailable sources. Reconcile original receipt/validation with late stage results without filtering away non-arrivals or unfinished observations. Expected stages depend on actual applicable work, not three mandatory successes per receipt. Do not count legacy snapshots and the same new native milestone twice. Event/source identity and exact timestamps must round-trip before enabling all clients. Sender loss-before-generation, generated/drop/export failures and receiver/downstream losses remain separately visible.

## Optional bandwidth profile

Dispatch `eth.cl.traffic_context` separately to [bandwidth.schema.json](bandwidth.schema.json), with payload prefix `eth.cl.traffic.`. Receive `eth.cl.gossip.*` over OTLP metrics. Do not route by the broader `eth.cl.` prefix alone. `--telemetry-events=bandwidth` is independent of PQ and CL lifecycle selectors. See [BANDWIDTH.md](BANDWIDTH.md) for the authoritative contract.

Required Xatu changes: converter/validation and event-name registration; protobuf variants and server/sink routes; a traffic context table; and an OTLP metrics receiver storing cumulative Sum points with exact integer values, start/end nanoseconds, temporality, resource identity and attributes. Use new additive migrations coordinated with all pending migrations—this spec reserves no migration number. Contexts are immutable and process-qualified; unresolved context rows remain visible and can resolve later. Descriptor vectors retain ordering. Preserve source logical node separately from collector identity.

`pq.aggregate_traffic` and `eth.cl.gossip.*` are independent; never sum or substitute one for the other. A missing metric point for an observed series is unknown, not zero; unobserved directions have no series.

Receiver/storage support comes before canary client enablement. Verify real records and metric points through HTTP/gRPC, protobuf/storage/query round trips, raw source nanoseconds, out-of-order contexts, retried points, partial acknowledgements and downstream drops. Unknown-event acceptance is not proof of storage.

Brakebear interface/shaper/queue batches are a separate infrastructure contract, not `eth.cl.gossip.*` points. Join through deployment node/host/service identities and clock-aware intervals. Do not add payload and interface totals or call their difference protocol overhead. Production bandwidth profiles, infrastructure ingestion and client hooks are not implemented merely by publishing this contract.

## Wire 0.4 rollout

Follow [SCHEMA_0_4.md](SCHEMA_0_4.md). Deploy receivers/storage/query support for both 0.3 and 0.4 before updating producers. Preserve declared versions, keep old columns for history, and add nullable new columns where a shared table is used. Map new `pq.scheduled_publish_unix_ns` and `pq.deadline_unix_ns` losslessly; absent deadlines stay absent/NULL. Never convert a historical `late=true` into `missed_deadline`. Current reference tooling validates 0.4 only; dual-version production routing uses separate versioned validators. OTLP Metrics are unchanged and must not be rejected for lacking log-only envelope fields.
