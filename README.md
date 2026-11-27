# PQ Gasper measurement event contract

**Version 0.1 · 27 November 2026**

This contract defines comparable measurements of aggregate dissemination, verification, committee proving, merging, and duty outcomes. It covers actual network activity and duties. Collection must not change subscriptions or schedule additional proving work.

The accompanying [schema.json](schema.json) defines exact field names, types, required fields, and permitted enum values. [examples.json](examples.json) contains complete illustrative records. [conformance-cases.json](conformance-cases.json) defines expected calculations and additional interoperability cases. [conformance-shapes.json](conformance-shapes.json) provides independent valid/invalid structural test records. This contract defines implementation requirements; publication does not establish deployment or cross-client conformance.

For a plain-language overview, see [measurement requirements](requirements.md). Collector/Xatu implementers should also read the [ingestion guide](INGESTION.md). Implementers should use this contract and schema together; structural schema validation does not replace the lifecycle and timing rules below.

## 1. Encoding and identity

Every record has these required fields:

| Field | Type and meaning |
| --- | --- |
| `schema_version` | Literal `pq.measurement/0.1`. |
| `event_name` | One of the ten event names below. |
| `node_id` | Stable, operator-assigned logical BN identity, shared with its associated VC/prover. |
| `process_id` | UUID generated on each emitting process start. |
| `event_seq` | Nonnegative integer, increasing within that process; assigned before export enqueue. |
| `context_id` | Nonempty string identifying an immutable context within that process. |
| `timestamp_unix_ns` | Source event time, decimal string of UTC nanoseconds since Unix epoch. |
| `mode` | `production` for live gossip and actual duties. `experiment` and `replay` identify records from separate tooling and are excluded from actual-duty reports. |
| `data` | Event-specific object. |

Counts and indices are JSON integers between 0 and 2^53−1. Times and durations in nanoseconds are unsigned decimal strings; they must remain exact through serialization. IDs/hashes are lowercase `0x` hex with whole bytes. Roots are exactly 32 bytes. Null and extra undeclared fields are invalid. Optional fields are omitted when unavailable; absence never means zero.

`(process_id, event_seq)` deduplicates export retries. Repeating the key with a different payload is a data conflict, not a replacement. Delivery may be out of order. Context and operation references must remain resolvable after reconnects. A reference is `{process_id, id}`; local IDs are never reused within a process.

A message reference is `{topic, gossip_id}`. Reuse the networking stack's existing gossip ID. Match messages by **network, genesis root/time, full topic, and gossip ID**, after checking gossip-ID algorithm compatibility. Instrumentation settings and client versions are not part of this join key.

## 2. Context and time

`pq.context` carries chain identity, slot duration, client/prover/instrumentation revisions, proof parameters, effective prover threads where known, and references to hardware, metric-node mapping and the duty schedule. The schema lists required fields. A missing prover revision, parameters or effective thread count must be named in `unavailable`; an exposed thread count must be positive. Hardware metadata must describe CPU model, allocation/quota/affinity, memory limit and native/emulated execution, with unknown values explicit.

Each team supplies `hooks`: actual code locations for receipt, validation start/finish, pool usability, publication and backend start/finish. Receipt declares whether decompression and deduplication occur before or after the timestamp (`before` means the processing happened before receipt was stamped). Required `backend_scope`, `caller_scope`, and `proof_verify_scope` hook descriptions identify the API/version and whether conversion, serialization, worker queueing and internal lock waiting are included; unavailable scopes say so. If a hook is unavailable, its description says so and its timing is `not_exposed`. Different hook semantics must be identified before combining client results.

A captured timing point is:

```json
{"process_id":"11111111-1111-4111-8111-111111111111","unix_ns":"1800000000000000000","mono_ns":"1000000000"}
```

Monotonic time is nanoseconds from a fixed origin within that process. Use monotonic subtraction only for points with the same process identity. Native addons and language runtimes sharing a process ID must convert to the same monotonic origin; otherwise use a distinct clock/process identity. UTC is used for cross-process/node matching, with clock-offset/error/synchronization metadata from host monitoring. Clock errors and negative intervals must be flagged, not clamped.

Where the schema expects a timing point but no timestamp exists, use exactly one of:

- `{"missing":"not_reached"}`: execution never reached the boundary.
- `{"missing":"not_exposed"}`: the boundary may have occurred but this implementation cannot observe it.
- `{"missing":"not_applicable"}`: this path has no such boundary, such as individual execution timing for an inseparable batch.

All named timing fields remain present in summaries. Missing required boundaries make a record unsuitable for that timing comparison even when structurally valid. Capture time at the boundary, not during later summary/export construction.

## 3. Aggregate events

| Event | Required identity and timing |
| --- | --- |
| `pq.aggregate_received` | `message`, first processing `attempt`, and `received` point. Envelope time equals receipt time. |
| `pq.aggregate_processed` | `message`, processing `attempt`, original `receipt_attempt`, `queued`, `started`, `finished`, `usable`, `validation_outcome`, `pool_outcome`, `terminal_stage`, and `reason`. Envelope time is when this processing attempt ends. |
| `pq.aggregate_published` | `message`, unique `publication` reference, `requested`, `returned`, `outcome`, and `reason`. Envelope time is the API result time, or final observation time if outcome is unknown. |
| `pq.validation_batch` | Unique `batch`, queued/start/finish points, member attempt references, `member_count`, and outcome. Envelope time is batch termination time. |

Timing boundaries:

| Point | Exact boundary |
| --- | --- |
| `received` | First application delivery before validation is queued. Capture before metadata enrichment. This is not socket arrival. |
| `queued` | Request becomes eligible for validation work. |
| `started` | Worker begins the expensive application-validation phase, including remaining state checks and cryptography; excludes earlier decoding and cheap gates. |
| `finished` | Application validation returns its decision. |
| `usable` | Successful insertion into the production proposal pool makes the aggregate available to packing; not an observer store or validation promise return. |
| `requested` | Immediately before actual libp2p publish invocation, after any client-to-network queue handoff. Library compression and internal work are inside requested-to-returned. |
| `returned` | Publish API returns. An accepted result is not proof of remote delivery. |

Validation outcomes are `accepted`, `rejected`, `ignored`, `deferred`, `error`, `dropped`, `expired`, `cancelled`. `terminal_stage` is `decode`, `precheck`, `queue`, `validation`, or `pool`: the stage that ends the attempt. Pool outcomes are `inserted`, `already_available`, `not_inserted`, `not_applicable`, `error`. Only `inserted` has a new captured `usable` timestamp. `already_available` uses `not_applicable`; it must not invent the earlier insertion time. Validation/gossip verdict and pool insertion are independent. A deferred verdict may still yield a captured `usable` time if the aggregate enters the production proposal pool for later eligible packing. Pool availability does not imply immediate eligibility in the current block. A dependency-pending holding queue alone is not usable.

Emit receipt before SSZ decoding, including malformed messages with known topic/ID. Early rejection, queue drop, dependency timeout and cancellation retain the attempt, with unreached timestamps marked `not_reached`. `queued` is absent in this sense if admission never succeeded. An accepted validation followed by asynchronous pool insertion is one attempt: hold its summary until insertion resolves, preserving accepted validation even if insertion fails (`pool_outcome=error`, `reason=pool_error`). Interrupted observation must use `not_exposed` for an unknown insertion boundary, never invent success.

Deferred reprocessing creates a new attempt ID, references the original receipt attempt, and does not create a second first-receipt record. A message inserted later after deferred processing is represented by the later attempt's result. Export one first receipt per message/process; retained summary state and deduplication state must be bounded, with evictions reported as measurement loss.

In a batch, `members` lists unique attempt references and its length equals `member_count`. Message summaries reference the batch, set inseparable individual `started`/`finished` to `not_applicable`, and retain each message's validation result. Batch duration counts once. Optional `proof_verify_ns` requires `proof_verify_scope=backend|caller` and the corresponding context hook description. It measures nested aggregate-proof verification elapsed time, once per message or batch; never both for the same work, and never add it to its enclosing validation duration.

Parallel cryptographic intervals are not additive CPU costs. If a batch is actually a loop of individually timed verifier calls, record those calls individually; only genuinely inseparable timings use a shared batch.

Optional `vote` fields are decoded slot, committee index, AttestationData root and signer count. Do not fill them from guesses on invalid input. Optional `sizes` distinguishes exact full-object uncompressed SSZ bytes, measured compressed gossip payload bytes, and proof-only bytes. Do not recompress a reconstructed object to claim measured traffic size.

For a failed library publication before ID creation, `message` is `{topic, missing: "not_created"}`; only failed outcomes allow this shape. Optional `handoff` records an earlier application enqueue separately. Optional `recipient_count` is the library-reported count, not confirmed delivery. Preserve `duplicate_suppressed` and `accepted_zero_recipients` reasons where applicable; neither proves transmission. Exclude these from sender-attributed dissemination samples.

Publication records link `operation`, `duty` and `duty_revision` when applicable. Repeated API calls use distinct publication IDs. Latency joins use successful publication attempts; if several sources/attempts could have supplied a receipt, mark source attribution ambiguous rather than picking a causal sender without evidence.

## 4. Proof operation events

`pq.operation_admitted` contains the operation reference, workload and `queued`, plus an owning duty reference/revision when one exists. `pq.operation_completed` repeats these unchanged, adding start/finish/readiness/terminal timing, outcome, and output fields. One operation ID describes one actual backend call. A proposal preparation plan may make several calls; it must not appear as a single backend sample.

| Point | Exact boundary |
| --- | --- |
| `queued` | Inputs fixed; request submitted to executor/scheduler. |
| `started` | Worker immediately before the backend API call. |
| `backend_finished` | Backend API returns, including failure. |
| `ready` | Required existing-policy postprocessing/checks complete; result installed for its consumer. `ready_kind` identifies `committee`, `intermediate`, `proposal`, or `reusable` (installed in a reusable preparation cache). |
| `terminal` | Attempt ends. Envelope time equals this time. |

Outcomes: `success`, `failed`, `expired`, `cancelled`, `discarded_late`. Success requires an actual ready point and output proof byte count. A non-preemptible call that finishes after cancellation still records its backend finish; if its result was never installed, ready is `not_reached`. Terminal success is not subsequently rewritten if another result replaces it.

For `timing_scope=backend`, start/finish delimit one synchronous/native proving API invocation, excluding input gathering, caller transport and async worker queueing. Prefer the boundary immediately around `lean_vm::aggregate`; record the exact API/version and conversion scope in hooks. Backend elapsed **includes internal mutex waiting** and is not CPU time. Separating internal wait from execution is outside this minimum contract and must not require changing scheduling.

For async addons, optional `caller_started`/`caller_finished` delimit submission to resolution/rejection; optional `worker_started` marks native worker entry. If native timing is unavailable, use `timing_scope=caller`, require caller points, and mark backend start/finish `not_exposed`. External-process `rpc_started`/`rpc_finished` and `timing_scope=rpc` follow the same rule. Preserve available failure timestamps too. Caller, RPC and backend intervals overlap and must not be added. Use backend process clocks for backend points; never subtract monotonic clocks across identities. Known pre-execution expiry/cancellation uses `not_reached` and `timing_scope=backend`, even when execution would have used an async adapter.

Every workload has required `purpose`: `committee_duty`, `proposal_preparation`, or `reusable_preparation`. `kind` describes the computation; `purpose` describes why it runs. Committee proving done by a proposer is `kind=committee, purpose=proposal_preparation`, linked to its actual proposal duty, not an invented aggregator duty.

`duty` and `duty_revision` are present together when there is an actual owning duty; they are required for committee_duty/proposal_preparation. Reusable work without one omits both and may omit `proposal_slot`. It retains actual vote-slot and local sequence/plan identity. Multiple later duty outcomes can select the same completed operation; count its compute once. `proposal_preparation` requires `proposal_slot` regardless of computation kind.

Workload fields:

| Kind | Required fields |
| --- | --- |
| `committee` | `vote_slot`, `committee_index`, `committees_per_slot`, assigned `committee_members`, actual `signatures`. Signatures must not exceed assigned members. |
| `merge` | `proposal_slot` when tied to a proposal, unique sorted `vote_slots`, `input_proofs`, `raw_signatures`, `input_messages`, `sequence`, 1-based `attempt_index`, `plan`, and 1-based `plan_call_index`. Include `baseline` only when that earlier result is actually an input. |

`sequence` identifies a local preparation/improvement sequence, usually for one proposal; reusable preparation may instead be scoped to cached vote-slot work. `attempt_index` increases for every admitted merge, including retries/failures; it is not recursion depth. `plan` groups calls for one packing/preparation attempt; `plan_call_index` increases for every admitted call in that plan. A later improvement uses a new plan within the same sequence. Intermediate results use `ready_kind=intermediate`; their availability does not mean a usable proposal exists. The last completed operation summary carries `plan_ready` after final prepared-result installation (or reusable-plan cache installation, labeled `ready_kind=reusable`); use a missing point if installation fails or is unobserved. Use `ready_kind=proposal` only when its result is installed for proposal use. Delay that summary until the plan resolves; other call summaries can be emitted immediately. A plan that crashes remains incomplete. The two timing points differ if individual output preparation precedes final bundle installation. Do not add extra verification to match another client's readiness policy; document the policy used.

Hybrid proposal calls may supply both proofs and raw signatures. `input_proofs=0` is valid only with `raw_signatures>0`; both cannot be zero. `input_messages` counts distinct signing roots across both sources. Pure merges explicitly set `raw_signatures=0`.

No-baseline merges omit `baseline`. An optional `previous_retained_result` references an older local result used only for replacement comparison; it must not imply that proof was fed into this call. For committee calls participating in a multi-call plan, also include `plan`/`plan_call_index`; those fields must occur together. Single-proof reuse produces no operation event; the duty result identifies the reused message or earlier operation.

Optional `claims` fields have exact meanings:

- `input_sum`: sum of each input proof's unique claims plus raw-signature claim occurrences, counting overlap repeatedly.
- `input_unique`: unique union of proof and raw-signature input claims.
- `baseline_unique`: unique claims in the actual input `baseline`, or zero when there is no baseline.
- `output_unique`: unique output claims.
- `added_unique`: size of output set minus baseline set, not merely output count minus baseline count if claims were removed.

A claim is `(validator_index, signing_root)`; distinct signing messages count distinct signing roots. Repeated votes from the same validator on different roots are different claims. Count only the requested/supported output statement, not all claims a child proof could theoretically establish. Populate optional counts from existing work; absence means unavailable.

Optional `credited` fields must include parent root, state root, definition, unit, baseline and output values together. Only compare values with identical definitions/units and parent state. Optional execution-start `concurrency` records identify their pool, count active jobs including this job, and queued jobs excluding it.

When existing counters expose it cheaply, add `submission_concurrency` to admission and repeat it unchanged on completion. It contains `sampled` (the actual capture time), `pool`, `active_jobs_excluding_self`, and `queued_jobs_excluding_self`. Sample immediately before admission; both counts exclude the newly submitted job. Active means work occupying an execution slot, including a backend call blocked internally; queued means admitted jobs awaiting an execution slot in that same named pool. The pool must represent the same scheduling layer at submission and execution start. Do not mix a client executor with an internal leanVM queue. Approximate concurrent counter reads are acceptable; do not introduce a lock or walk the queue solely to obtain a snapshot. Omit the snapshot when counters are unavailable and declare that limitation in the hook/deployment mapping. These are job counts, not thread counts. This adds no event per timestamp.

## 5. Duty events

`pq.duty_scheduled` records duty ID, kind, slot, revision and actual `known` time. Revision starts at zero. A changed reservation closes the old revision with `superseded`, then publishes an incremented revision; cancellation closes it with `cancelled`. Unknown duties are not invented after the fact to improve denominators.

Committee schedules include collection/broadcast UTC times, committee index, size and committees per slot; stagger position is optional. Proposal schedules include proposal UTC time. Record the client's applicable schedule, not a hardcoded offset assumed by the analysis.

`pq.duty_completed` closes a revision with actual terminal time, outcome, reason and `late` flag:

- Committee: `collection_closed` point; available and selected unique signer counts where already known; publication reference and publication time when published. Counts refer to the selected vote data. Selected cannot exceed available when both are present.
- Proposal: `selection_time`, `selected_operations` and `reused_messages` arrays; parent root whenever a selection occurred; attestation record count and claims grouped by vote slot where already available. Empty arrays indicate no referenced result, not unknown successfully selected data.

Outcomes: `published`, `suppressed`, `no_inputs`, `empty`, `unavailable`, `failed`, `cancelled`, `superseded`, `missed_deadline`. `suppressed` applies to committee broadcast; `empty`/`unavailable` apply to proposal selection. `published` requires `published_at`, meaning actual libp2p publish invocation with an accepted result; an earlier application enqueue is not publication. It can have `late=true`. Use `missed_deadline` for a duty abandoned because its cutoff passed, not for a later successful publication. Before publication, outcome remains unfinished unless an explicit terminal condition occurs.

`late` compares publication handoff to scheduled broadcast/proposal time; equality is on time. For an abandoned missed-deadline duty it is true. For suppressed/cancelled/nonpublication outcomes it is false unless the cutoff was explicitly missed. Suppression never erases proof work already performed.

Scheduled duties and admitted operations without terminal records remain unfinished/unknown. Restart, collection loss, and actual failure cannot be distinguished solely by absence.

All `reason` fields use: `none`, `invalid`, `duplicate`, `already_covered`, `missing_state`, `no_inputs`, `deadline`, `reorg`, `shutdown`, `backend_error`, `queue_full`, `decode_error`, `early_gate`, `dependency_timeout`, `pool_error`, `duplicate_suppressed`, `accepted_zero_recipients`, `other`. Successful normal outcomes use `none`; `other` is allowed without an unbounded error string.

## 6. Existing metrics and deployment mapping

No additional per-message traffic or hardware event is required. The deployment provides a versioned mapping from `node_id` and validity interval to existing metric selectors, units, sampling interval and reset semantics. This mapping must cover:

| Measurement | Comparable definition |
| --- | --- |
| Aggregate RX/TX | Cumulative payload bytes and copies, duplicates included and TX counted per recipient. Declare compression and hook. Incompatible counters remain separately labeled. |
| CPU | Core equivalents, where 1.0 means one fully occupied logical CPU; report effective allocation separately. |
| Memory | Bytes, with scope identified as process/container/host. |
| Network | RX/TX bytes with interface/container scope; do not add nested counters together. |
| Throttling/steal | Duration or ratio with exact metric definition and units, where available. |
| Clock | Sync status, offset defined as local minus reference UTC in seconds, error estimate in seconds, and sample time. Unavailable precision is explicit. |
| Coverage | Sync status, aggregate-topic subscription status, relevant subnet coverage and peer count over time. |
| Measurement loss | Generated/dropped logical records by event family, plus summary-state evictions; cumulative per process, with retries excluded from generated counts. |

Record counter gaps and unsupported mappings. Host CPU/clock data may come from existing exporters; clients need not duplicate it. Histograms are supplemental, with documented boundaries and units, and cannot substitute for per-operation records. Use only current-slot vote fields for slot normalization; receipt slot is not vote slot.

### Short aggregate-traffic buckets

Add `pq.aggregate_traffic` when the client can cheaply count aggregate-topic payload copies at existing networking hooks. Each record contains one topic and one second of observations: `window_start`, `bucket_ns="100000000"`, and exactly ten ordered `buckets`. Each bucket has `rx` and `tx`, each either `{payload_bytes, message_copies}` or `{missing: "not_exposed"|"not_observed"}`. No peer IDs or per-message traffic records are added.

Bucket i covers the half-open monotonic interval `[window_start.mono_ns + i × 100000000, window_start.mono_ns + (i+1) × 100000000)`. Choose the window origin once per process, retain it across batches, and advance windows by exactly one monotonic second. Capture a paired UTC/monotonic anchor `(U0, M0)` once when the traffic observer starts. For a nominal boundary at monotonic `M`, label its UTC as `U0 + (M - M0)`. `window_start` carries this mapped UTC and the nominal monotonic boundary; the envelope timestamp is the similarly mapped window close, not export time. These are derived boundary labels, not claims that a timer actually sampled the clocks at those exact instants. The offset encoded by these pairs must remain constant for that observer/process lifetime; never silently re-anchor after a wall-clock step. Document this mapping under the instrumentation revision. Use host clock synchronization/offset/error metadata to flag affected cross-node comparisons; without adequate clock coverage their precision is unknown. Callback timestamps assign buckets using monotonic time even when timers wake late. A restart starts a new process identity, anchor and window origin. This exception applies only to nominal traffic-window boundaries; other event boundaries retain actual captured times.

`rx_scope` and `tx_scope` each declare `code_location`, `payload_encoding` (`compressed`, `uncompressed`, or `unavailable`), and `copy_basis`. RX uses `all_received_copies`: count complete aggregate payloads delivered by the networking decoder, including duplicates before gossip deduplication. TX uses `per_recipient`: count each complete payload copy successfully handed to a peer's outbound queue, including forwarding and repeat sends. This is queue-handoff traffic, not confirmed delivery or NIC bytes. Do not count a failed enqueue. Count only payload bytes, excluding RPC/control framing and transport retransmissions. Use the compressed payload length if already exposed; otherwise label uncompressed counts and keep them separate in analysis. Do not recompress or hash payloads for telemetry.

RX includes each decoder-delivered publish entry with an identifiable topic and complete payload, even if envelope validation, graylisting, snappy decoding, SSZ decoding or application validation rejects it. Count a represented empty payload as one zero-byte copy. A truncated/malformed or oversized frame rejected before the decoder exposes topic/payload cannot be attributed to aggregate traffic and is outside this scope; do not add another parser or relax limits for measurement. Host/transport counters cover the broader traffic. Count each decoded entry once, including entries delivered through an invalid-message list.

TX remains counted after successful peer-queue acceptance even if the copy later expires, is removed by IDONTWANT, or is lost through disconnection/transport failure. Those later outcomes do not undo the handoff. A peer with multiple connections still counts once per successful peer-queue insertion. These counters measure compressed (or explicitly labeled uncompressed) pubsub payload copies, excluding protobuf/RPC/control framing, encryption overhead and retransmissions. They do not measure physical-link utilization or delivery acknowledgements.

If the required copy hook is absent, use `copy_basis=unavailable`, identify the unavailable hook and mark that direction `not_exposed`; do not substitute unique receipt counts or estimated recipients. A callback crossing a bucket boundary counts its entire payload in the bucket containing the callback timestamp. It does not describe byte-by-byte physical transmission.

An observed empty bucket has explicit zero counts. An incompletely observed bucket (startup, shutdown or local observation loss) is `not_observed`, not zero. Emit full observed windows even if every count is zero. Missing windows are unknown; export loss/evictions remain counted by existing measurement-health counters. Emit windows only after their nominal close. On shutdown, flush completed windows and leave the unfinished window unknown; do not stamp future bucket-close times. Never extrapolate partial counts to a full bucket.

Advance window assignment on payload callbacks as well as timer wakeups, so delayed polling cannot put a copy into the wrong bucket. Bound catch-up work and retained windows; evicted windows remain unknown with visible loss counts. If an observation is lost to contention or counter overflow, mark the affected direction/bucket `not_observed`; never report its surviving partial total as complete. Use fixed-size in-memory counters, a bounded ring of completed windows and the existing asynchronous exporter. Batch ten buckets once per second per aggregate topic, with no 100 ms network request or Prometheus label containing a time, slot, peer or message ID. Unsupported hooks are an explicit coverage limitation, not a reason to redesign networking for this minimum. Existing cumulative traffic counters remain useful for cross-checking totals.

## 7. Export mapping

All clients expose the same CLI option:

```text
--pq-measurement-otlp-endpoint <URL>
```

Omitting this option disables collection and export of these events. Supplying it enables these measurements only; no separate enable flag is required. It must not implicitly enable general tracing, ordinary-log export, extra subnet subscriptions, or observer proving experiments. Existing unrelated metrics are unaffected.

The common transport is **OTLP/gRPC**. The URL must have an explicit `http://` (plaintext) or `https://` (TLS) scheme, hostname and port, with no non-root path, query, fragment or embedded credentials. For example, `http://otel-collector:4317` refers to an operator-provided collector, not a prescribed public service. Empty or malformed URLs are startup configuration errors. A temporarily unavailable collector must not prevent node startup or block duties; use bounded buffering and report export loss as specified above.

The endpoint may be a local forwarding collector or the deployment collector. TLS trust and authentication follow deployment configuration; this contract does not prescribe a public endpoint or credentials. Teams document any required authentication configuration alongside their implementation. The flag and its behavior are normative requirements for implementation, not a claim that current releases already support it.

Export as structured OTLP logs independently of general traces. An equivalent direct Xatu producer must preserve the same contract. Collection uses bounded asynchronous queues and reports loss; it must never block a duty.

| Contract field | OTLP location |
| --- | --- |
| `event_name` | LogRecord EventName; also `pq.event_name` attribute for older SDKs. |
| `timestamp_unix_ns` | LogRecord Timestamp. ObservedTimestamp remains collector observation time. |
| `node_id`, `process_id` | Resource attributes `pq.node_id`, `pq.process_id`. |
| `schema_version`, `event_seq`, `context_id`, `mode` | LogRecord attributes with `pq.` prefix. |
| `data` | Structured map in LogRecord Body; preserve nested time objects and decimal-string nanoseconds. |

The router reconstructs the canonical record before validation, preserves IDs and source times, and retains context references. Xatu protobuf field numbering is a transport implementation detail; it must round-trip these fields without loss. Raw human-log parsing is not a conforming producer. No attributes are added to gossip messages.

## 8. Shared examples and acceptance

`examples.json` includes two nodes, a successfully published/received/validated aggregate, a rejected aggregate, a committee proof, an initial merge and an improving merge, and their duty outcomes. Values and revisions are illustrative, not benchmark observations or real gossip test vectors.

Expected calculations in `conformance-cases.json` include:

| Case | Expected result |
| --- | --- |
| Accepted aggregate | 300 ms publication-to-receipt; 45 ms receipt-to-usable; 15 ms validation queue; 20 ms validation execution. |
| Rejected aggregate | Rejection retained; no usable timestamp. |
| Committee proof | 50 ms queue, 500 ms backend, 50 ms output processing. |
| Improving merge | 50 ms queue, 2 s backend; 384 summed input claims, 320 unique input/output claims, 256 baseline claims, 64 added claims. |

Structural validation is necessary but insufficient. Clients/routers also implement the lifecycle, reference and arithmetic rules above. Check duplicate export, restart, incomplete operation, batched/deferred validation, native/caller/RPC timing, hybrid and zero-child proposal work, multi-call plans, malformed receipt, queue drops, deferred insertion failure, pre-ID publication failure, late publication, incompatible metric units and clock uncertainty. Do not require timestamp delivery order or subtract clocks from different processes.

Before declaring cross-client conformance, teams must compare their named code hooks and test a real signed aggregate across two clients: the same bytes/topic must produce the same existing gossip ID, and publication/receipt must join. Supply a shared captured message fixture with the expected ID for the chosen network version; illustrative IDs here do not test the gossip algorithm. Verify instrumentation overhead with matched collection-off/on runs, including an unavailable collector.

Version 0.1 incorporates completed source-hook feasibility reviews of Lighthouse, Lodestar, Prysm and Teku, plus submission snapshots and short traffic buckets. Implemented hooks still need conformance testing; no live cross-client/exporter compatibility test has been completed.
