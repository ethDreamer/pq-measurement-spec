# PQ Gasper measurement requirements

**Version 0.4 · 2 December 2026**

## Purpose

Measure the time and resources needed to produce, distribute, verify, and merge PQ attestation aggregates. The measurements should let us compare committee geometries and determine whether nodes can complete their duties before the relevant deadlines.

Record actual network activity and validator duties. Each measurement must identify the node, the workload, and when it occurred.

## 1. Aggregate publication and receipt

Match the same aggregate across nodes using its existing gossip message ID, gossip topic, and chain identity.

| Measurement | Definition |
| --- | --- |
| Publication time | When the producing node hands the aggregate to the actual libp2p publish API, after any application-to-network queue. |
| Publication result | When that API returns, and whether publication was accepted or failed. |
| Receipt time | First delivery to the receiving node's application, before application validation is queued. |
| Validation queued | When the received aggregate is submitted for validation. |
| Validation started | When a worker begins expensive application validation, after decoding and cheap early gates. |
| Validation finished | When validation returns, with an accepted, rejected, ignored, deferred, or error outcome. |
| Usable time | When the accepted aggregate is installed in the production proposal pool, or the reason it was not inserted. |

Processing and publication summaries carry decoded vote slot, committee index, the complete original AttestationData root, signer count, compact signer bitlist and exact available size measurements, with explicit reasons for unavailable fields. Malformed and never-decoded messages are exempt. Do not delay first receipt for decoding. The bitlist allows unique usable participation to be computed without another sentry observing the aggregate; committee state must still be resolved before unioning positions across reorgs. Decoding alone does not authenticate votes, and historical pool availability does not prove continued packing eligibility. Identify retries separately while retaining the original message ID and receipt time.

Publication-to-receipt measures dissemination from the publish API boundary, including library-internal work, but excluding earlier application-to-network queueing. Record an earlier handoff separately when available. Receipt-to-validation-start includes decoding, cheap prechecks and local waiting; validation-start-to-finish measures validation work; validation-finish-to-usable measures the remaining delay before packing can use the result.

Record where the receipt timestamp is taken relative to decompression and gossip deduplication. Multiple publishers of the same message must be distinguishable. Missing publication or receipt records must not be treated as zero latency.

Keep malformed receipts, early rejection, queue drops, timeouts and deferred pool-insertion failures. Validation verdict and pool insertion are independent: a deferred message can be available for later eligible packing, while a dependency-pending holding queue is not the proposal pool. Unreached boundaries remain explicit. A publication failing before gossip-ID creation retains its topic and an unavailable-ID reason. Duplicate suppression or zero recipients is not evidence of transmission.

## 2. Committee proving

For each committee proof request, record:

| Measurement | Definition |
| --- | --- |
| Enqueue time | Inputs are fixed and the request is submitted to the proving executor. |
| Start time | A worker begins the proving backend call. |
| Backend finish time | The backend returns, including a failed return. |
| Ready time | The proof has passed required local checks and is available for publication. |
| Outcome | Success, failure, expiry, cancellation, or a completed result discarded as late. |

Attach the duty slot, committee index, committees per slot, assigned committee size, number of signatures actually proved, and output proof size. Record its purpose and link it to an actual owning duty when one exists. A proposer may prove raw committee signatures; that belongs to its proposal duty. Cached preparation shared across future proposals need not have an owning duty. Later consumer duties reference the same operation without counting its compute again. Link resulting aggregate publications where applicable.

Retain evidence of admitted requests that never finish, so completed requests alone do not define the success rate.

## 3. Aggregate verification

Measure full application validation using the timestamps in section 1. This includes state checks and cryptographic verification.

Where the client already exposes it, also retain the duration of aggregate-proof verification separately. Identify whether a duration covers one aggregate or a batch. A batch measurement includes its message count and links to the affected messages. Emit it only for an actual inseparable validation batch, not independent validations grouped by a queue or exporter. Clients doing only individual validation need not emit batch events; document applicability in the hook mapping.

Do not assign a batch's full execution cost independently to every message. Proof-verification time contained within full validation time must not be added to that time again.

## 4. Recursive merging

For each merge request, record enqueue, start, backend finish, ready time, and outcome using the same boundaries as committee proving.

Attach:

- Target proposal slot and the vote slots represented by the inputs.
- Number of input proofs, raw signatures, and distinct signing messages across both. Zero child proofs are allowed when raw signatures are supplied.
- Backend-call attempt number within the proposal sequence, plus preparation-plan identity and call ordinal within that plan.
- Reference to an earlier proof only when it is actually an input; identify a previously retained comparison result separately.
- Output proof size.
- Input, baseline, output, and newly added claim counts where already available from proving or packing.

Each operation measures one backend call. A multi-call plan links those calls and records final prepared-result installation separately from intermediate proof readiness.

A claim is a unique validator/signing-root pair. Distinguish the sum of child claim counts from the unique union: overlapping inputs can contain the same claim more than once.

Where already computed, record newly credited participation and the parent state used to calculate it. This allows us to compare merge duration with useful participation gained. Unavailable counts should be marked missing rather than recomputed solely for measurement.

Reusing an existing proof is recorded as reuse, not as a zero-duration merge. Attempt number counts requests; it does not imply recursive depth.

## 5. Duty deadlines and selected results

Record when each actual committee or proposal duty becomes known, its scheduled times, and any updates or cancellation. Identify every duty so its operations and final outcome can be linked.

| Committee duty | Proposal duty |
| --- | --- |
| Scheduled and actual collection cutoff. | Scheduled proposal time and actual proof/attestation selection time. |
| Scheduled aggregate broadcast time and aggregator position, if staggered. | Parent block root and the result selected for inclusion. |
| Committee size, unique valid signers available for the selected vote data, and signers selected, where already counted. | Selected operation reference or received aggregate IDs when reusing a proof. |
| Proof operation and publication reference. | Number of attestation records and claims grouped by vote slot, where available from packing. |
| Published, suppressed, no inputs, failed, cancelled, or missed-deadline outcome. | Published, empty, unavailable, failed, cancelled, or missed-deadline outcome. |

Treat scheduled publication as a nominal target, not an abandonment cutoff. Keep actual publication times even when publication is after that target; derive a signed offset in analysis, retaining zero and negative values. Record the actual cutoff when a duty is abandoned for missing its deadline, and do not label a successful publication as missed-deadline. A proof finishing successfully does not establish that it was published or selected for a proposal. An unfinished duty remains visible as unknown rather than being removed from the results.

## 6. Aggregate traffic and node load

Measure aggregate payload bytes and message copies received and sent over time. Include duplicate copies and each outbound recipient copy. Record the accounting boundary, whether bytes are compressed, and the collection interval. Keep payload accounting separate from total interface traffic.

Also record aggregate traffic in 100 ms buckets, batched for export once per second per topic. Count received copies before deduplication and outgoing copies per recipient at outbound queue handoff; these are payload counts, not confirmed wire delivery. Use existing hooks and fixed-size counters. Label compressed versus uncompressed bytes. Emit zero only for fully observed empty intervals; missing or partially observed intervals remain unknown. No per-peer or per-message traffic records are needed. Decoder-delivered invalid or duplicate copies count; undecodable frames without exposed topic/payload are outside attributed traffic. TX remains counted after successful queue handoff even if later delivery fails. Nominal traffic-window timestamps are derived from a fixed paired UTC/monotonic anchor, not claimed timer wakeup times; wall-clock uncertainty remains visible through clock metadata. Lost observations make affected buckets unknown rather than partial measured totals.

Collect node CPU use, memory use, network RX/TX, and CPU throttling or steal time where available. Existing metrics can supply these measurements when they can be joined to the node and time window.

Operation intervals provide evidence of concurrent proving and merging. Where inexpensive counters exist, snapshot active and queued prover jobs immediately before submitting each proof request, excluding the new job from both counts. Record the sample time and pool identity, and preserve that snapshot alongside execution-start counters. Do not lock or walk queues solely for measurement; unavailable counters remain explicit. Validation backlog at operation start remains useful where already exposed.

## 7. Context and data quality

Provide enough context to compare like workloads:

- Network identity, genesis time, slot duration, and applicable duty schedule.
- Client and prover versions, proof security parameters, CPU model, CPU allocation, and effective prover thread count where known.
- Node identity, process/restart identity, operation and duty IDs.
- Sync status, relevant gossip subscriptions, and peer count over the measurement period.

Static context can be recorded once and referenced by subsequent measurements. Existing host metrics and deployment metadata may supply it.

Capture timestamps at the measurement boundary, not when a record is exported. Use UTC for cross-node matching and monotonic clocks for durations within one process. Never subtract monotonic times from different processes. Record clock synchronization, estimated offset/error, and their observation times where available; flag unknown precision and clock jumps.

Distinguish one native backend API call from async caller/promise or external RPC duration. Native elapsed time can include internal lock waiting and is not CPU time; caller time can also include worker queueing. Document conversion/serialization boundaries and retain failure timings. Exact internal lock-wait separation is not required. For all clients, label unavailable timing boundaries rather than substituting another interval under the same name.

Every process emitting PQ events, including a separate VC, must expose generated records, terminally dropped records and failed export calls on its existing private Prometheus endpoint, and the deployment must collect them. Expose supported counters at zero from startup and retain process resets and scrape gaps. Track pre-record observation loss and summary-state evictions separately. The exporter must read structured partial acknowledgements on each supported OTLP transport, count known rejections and close valid partial requests without retrying them. An SDK that hides this response leaves a conformance gap. Use downstream checks for durable ingestion. See the [exporter-health minimum](EXPORTER_HEALTH.md).

Track dropped measurement records and incomplete timing summaries. Distinguish absent values from zero, and measurement loss from failed duties. Preserve failed, cancelled, suppressed, and unfinished work alongside successful samples.

Measurements must be collected without blocking duties. Compare matched runs with collection enabled and disabled to quantify its CPU, memory, traffic, and timing impact.

## Expected analysis

The data should support distributions of arrival, validation, proving, and merging times; queue delays; margins before broadcast and proposal; useful participation gained; traffic rates; and missed-duty rates. Report sample counts and incomplete observations alongside timing percentiles.

Compare committee geometries under documented hardware, connectivity, bandwidth, and scheduling conditions. Testnet dissemination measurements explain differences within those conditions; extrapolating to a larger network still requires assumptions about topology and load.

## Collection interface

Enable this family with `--telemetry-events=pq`. Configure the independently enabled OpenTelemetry logs signal with standard `OTEL_EXPORTER_OTLP_LOGS_*` settings. This must not turn on general tracing or ordinary log export. Use `service.instance.id` for the per-process UUID and a separate `eth.node.id` for stable node grouping.

Events use a shared Ethereum telemetry envelope and named `pq.*` conventions. Structured details are typed log attributes; the optional Body is a display string only. A Weaver registry supports tooling, while the JSON Schema and behavioral checks preserve exact timing, identity and nested-value requirements. Later event families can reuse the envelope without being part of this measurement scope.
