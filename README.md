# Ethereum telemetry events — PQ, CL objects and bandwidth

**Wire envelope 0.4 · Registry 0.9.0 · 2 December 2026**

This repository defines a reusable OpenTelemetry event envelope, the `pq.*` measurement family and the independently enabled [`eth.cl.*` consensus-object timing family](CL.md). The optional [bandwidth profile](BANDWIDTH.md) separately adds bounded gossip payload-copy measurements. All event families use the `eth.telemetry/0.4` envelope, identity and OTLP Logs configuration. Registry **0.9.0** introduces the duty-timing correction described in [the 0.4 migration guide](SCHEMA_0_4.md). Bandwidth counters remain OTel Metrics, without a log envelope. CL has its own context, schema and `cl` selector. Other families, including `eth.el.*`, are not defined or enabled. This is an experimental community registry, not an upstream OpenTelemetry standard.

The PQ family defines comparable measurements of aggregate dissemination, verification, committee proving, merging, and duty outcomes. It covers actual network activity and duties. Collection must not change subscriptions or schedule additional proving work.

The [Weaver registry/tooling guide](REGISTRY.md) describes registry checks, generated documentation and live OTLP tests.

The accompanying [schema.json](schema.json) defines exact field names, types, required fields, and permitted enum values. [examples.json](examples.json) contains complete illustrative records. [conformance-cases.json](conformance-cases.json) defines expected calculations and additional interoperability cases. [conformance-shapes.json](conformance-shapes.json) provides independent valid/invalid structural test records, and [conformance-metadata.json](conformance-metadata.json) tests bitlist arithmetic and metadata joins. This contract defines implementation requirements; publication does not establish deployment or cross-client conformance.

For a plain-language overview, see [measurement requirements](requirements.md). Collector/Xatu implementers should also read the [ingestion guide](INGESTION.md). Implementers should use this contract and schema together; structural schema validation does not replace the lifecycle and timing rules below.

## 1. Encoding and identity

The following is the **normalized JSON representation** used for fixtures, schema checks and storage. It is not a JSON blob to put in the OTLP body: section 7 defines its lossless OTLP mapping. [envelope.schema.json](envelope.schema.json) defines the shared envelope; [schema.json](schema.json) additionally validates the current PQ family. A valid envelope alone does not establish that an unknown event family is supported.

Every record has these required fields:

| Field | Type and meaning |
| --- | --- |
| `schema_version` | Literal `eth.telemetry/0.4`. |
| `event_name` | Registered event name; the PQ schema defines the ten `pq.*` events below; [CL.md](CL.md) defines the CL family, including the native stage event specified in [CL_READINESS.md](CL_READINESS.md). |
| `node_id` | Stable, operator-assigned logical node/group identity. For PQ, shared by an associated BN and VC/prover. |
| `service_name` | Nonempty service identity, mapped to standard `service.name`; identify the client and role, for example `lighthouse-bn`. |
| `process_id` | UUID generated on each emitting process start. |
| `event_seq` | Nonnegative integer, increasing within that process; assigned before export enqueue. |
| `context_id` | Nonempty string identifying an immutable context within that process. |
| `timestamp_unix_ns` | Source event time, decimal string of UTC nanoseconds since Unix epoch. |
| `mode` | `production` for live gossip and actual duties. `experiment` and `replay` identify records from separate tooling and are excluded from actual-duty reports. |
| `data` | Event-specific object in normalized JSON. Each top-level PQ field becomes a `pq.<field>` log attribute; nested values retain their structure. This object is **never** the OTLP Body. |

PQ counts and indices are JSON integers between 0 and 2^53−1. Times and durations in nanoseconds are unsigned decimal strings; they must remain exact through serialization. IDs/hashes are lowercase `0x` hex with whole bytes. Roots are exactly 32 bytes. Null and extra undeclared fields are invalid. Optional fields are omitted when unavailable; absence never means zero.

`process_id` is a process-lifetime UUID, **not** an OS PID. It maps to standard `service.instance.id`. References and clock points keep their `process_id` spelling in normalized/nested objects and refer to the same UUID.

`(process_id, event_seq)` deduplicates export retries. Repeating the key with a different payload is a data conflict, not a replacement. Delivery may be out of order. Context and operation references must remain resolvable after reconnects. A reference is `{process_id, id}`; local IDs are never reused within a process.

A message reference is `{topic, gossip_id}`. Reuse the networking stack's existing gossip ID. Match messages by **network, genesis root/time, full topic, and gossip ID**, after checking gossip-ID algorithm compatibility. Instrumentation settings and client versions are not part of this join key.

## 2. Context and time

`pq.context` carries chain identity, slot duration, client/prover/instrumentation revisions, proof parameters, effective prover threads where known, and references to hardware, metric-node mapping and the duty schedule. The schema lists required fields. A missing prover revision, parameters or effective thread count must be named in `unavailable`; an exposed thread count must be positive. Hardware metadata must describe CPU model, allocation/quota/affinity, memory limit and native/emulated execution, with unknown values explicit.

Each team supplies `hooks`: actual code locations for receipt, validation start/finish, pool usability, publication and backend start/finish. Receipt declares whether decompression and deduplication occur before or after the timestamp (`before` means the processing happened before receipt was stamped). Required `backend_scope`, `caller_scope`, and `proof_verify_scope` hook descriptions identify the API/version and whether conversion, serialization, worker queueing and internal lock waiting are included; unavailable scopes say so. If a hook is unavailable, its description says so and its timing is `not_exposed`. Different hook semantics must be identified before combining client results. Required `hooks.validation_batching` declares `individual`, `shared_batch`, `mixed`, `not_applicable` (this process does not validate aggregates), or `unknown`. Required `hooks.validation_batch` names the real batch API/code hook or explicitly explains why it is unavailable/not applicable. This lets ingestion distinguish no applicable batches from missing instrumentation.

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
| `pq.aggregate_processed` | `message`, processing `attempt`, original `receipt_attempt`, `queued`, `started`, `finished`, `usable`, `validation_outcome`, `pool_outcome`, `terminal_stage`, `reason`, and `metadata_status` (with decoded `vote`/`sizes` or explicit gaps). Envelope time is when this processing attempt ends. |
| `pq.aggregate_published` | `message`, unique `publication` reference, `requested`, `returned`, `outcome`, `reason`, and `metadata_status` (with decoded `vote`/`sizes` or explicit gaps). Envelope time is the API result time, or final observation time if outcome is unknown. |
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

**Batch applicability:** emit `pq.validation_batch` only when the real application performs a validation batch whose relevant execution interval cannot be separated per member. Emit one record per actual such invocation, including an actual batch API invocation with one member. Do not manufacture batches from independent validations, shared queue drains, export batches or time windows. A client/path doing only individually timed validations emits no batch event and no batch references; this is conforming. Implementations must populate the context hook applicability fields and name the real hook/API; use `unknown` only for a declared coverage gap, not as evidence that no batches occur. If a real inseparable batch exists but the hook is missing, declare the gap; do not label per-member timing as measured. A reserved event name or schema fixture is not evidence of a production emitter.

In a batch, `members` lists unique attempt references and its length equals `member_count`. Message summaries reference the batch, set inseparable individual `started`/`finished` to `not_applicable`, and retain each message's validation result. Batch duration counts once. Optional `proof_verify_ns` requires `proof_verify_scope=backend|caller` and the corresponding context hook description. It measures nested aggregate-proof verification elapsed time, once per message or batch; never both for the same work, and never add it to its enclosing validation duration.

Parallel cryptographic intervals are not additive CPU costs. If a batch is actually a loop of individually timed verifier calls, record those calls individually; only genuinely inseparable timings use a shared batch.

### Decoded aggregate metadata and signer coverage

Every `aggregate_processed` and `aggregate_published` summary has `metadata_status`:

| Status | Meaning and required fields |
| --- | --- |
| `decoded` | The complete aggregate was decoded, or a locally constructed aggregate is available. Both `vote` and `sizes` are required, with every field below present as a value or its permitted explicit missing reason. |
| `malformed` | Full SSZ decoding failed. No `vote` or `sizes`; do not salvage partial fields as trusted metadata. For a processing summary this ends at `decode` with `reason=decode_error`. |
| `not_decoded` | The path ended before full decoding/object construction. No `vote` or `sizes`. Do not decode solely for telemetry. |
| `not_exposed` | Instrumentation cannot determine whether a decoded object exists. No `vote` or `sizes`; this is a declared coverage gap, not malformed input. |

Accepted validation, an inserted/already-available production-pool result, and accepted publication require `metadata_status=decoded`. These paths have an aggregate object; missing instrumentation must be reported on individual fields, not by pretending decoding was skipped. Decode success remains `decoded` if subsequent checks reject, ignore, defer or drop the message. A full decoded object with a bad proof, invalid committee bits or a wrong committee length is still decoded. **Decoded metadata describes the message's claims; it does not authenticate them.**

`vote` contains:

| Field | Meaning |
| --- | --- |
| `slot` | The aggregate's original `AttestationData.slot`. |
| `committee_index` | The single committee selected by the original aggregate's committee bits for forks using committee bits, or the fork's actual committee-index field. Never substitute a repurposed payload-vote/index field. Zero or multiple selected committees use `{missing: "invalid_committee_bits"}`. |
| `attestation_data_root` | `hash_tree_root` of the **complete original fork-specific AttestationData**, including all fields such as payload vote/index. It is neither a signing root nor a root reconstructed after replacing its index with the committee index. Reuse a cached root or compute only this small container's root; never hash the whole proof for telemetry. |
| `signers` | Popcount of the aggregate's aggregation bits, excluding the SSZ delimiter. Counts claimed positions, including on subsequently invalid input. |
| `aggregation_bits` | The canonical compact SSZ bitlist described below. |
| `committee` | The committee assignment actually consulted for this attempt, or an explicit unavailable reason as described below. |

The four scalar fields permit `{missing: "not_exposed"}` only when the hook genuinely cannot expose that value. Populate every value available from the decoded object; this is not a sampling switch. Document unavailable fields and their actual hook limitation in the context hook mapping. Such records retain useful timing but cannot support analyses needing the missing field. Do not replace unknown values with zero, infer them from another message, or discard available metadata merely because validation failed.

`sizes` always contains `ssz_bytes`, `compressed_payload_bytes`, and `proof_bytes`, each an exact nonnegative byte count or `{missing: "not_exposed"}`. `ssz_bytes` is the full uncompressed SSZ gossip object (`SignedAggregateAndProof`, including its outer fields/signature); `proof_bytes` is the inner aggregate proof byte string only. Obtain lengths from already exposed bytes or cheap encoded-length accessors; do not serialize/copy the proof solely for telemetry. Compressed size is only the actual compressed gossip payload length observed on this message/publication path. Never recompress, estimate from proof size, or silently substitute uncompressed bytes. A received and published copy can expose different compressed lengths; their uncompressed object/proof lengths must agree when both are known. Missing size fields make that byte comparison unavailable; they do not invalidate the timing sample.

The first-receipt record carries only identity/timing. Capture and emit it before SSZ decoding; metadata enrichment never moves that timestamp or requires the early receipt hook to wait. A terminal processing summary repeats its own available decoded metadata, including on deferred reprocessing. It joins the original receipt through `receipt_attempt` plus `message`. Immutable decoded fields must agree for the same chain/topic/gossip ID; later attempts may expose previously unavailable fields. `committee` can change when reprocessing uses another state. Never resolve a metadata conflict by choosing an arbitrary row, and never count reprocessing or export retries as additional signers. If retained telemetry state is evicted, count the loss; do not regenerate a receipt or invent unknown metadata. A summary that cannot fit the configured record bound is dropped with loss accounting, never truncated.

#### Canonical aggregation bitlist

For up to **2,048 data bits**, encode `aggregation_bits` as `{bit_length: N, ssz: "0x..."}`. The string is lowercase, even-length hex of the original canonical SSZ `Bitlist` serialization **including its delimiter**. No base64, textual bit strings or proof bytes are included. It has exactly `floor(N / 8) + 1` bytes. Within byte `i`, the least-significant bit is position `8*i`. Data positions are `0` through `N-1`; position `N` is a required `1` delimiter, and every bit above `N` in the final byte is zero. When N is divisible by eight, the final byte is exactly `01`. For N=0, the encoding is `0x01` and signers=0; whether an empty aggregate is valid is a separate protocol check. For N=10 and signer positions 0, 3 and 9, the encoding is `0x0906`, signers=3. There is no fixed-width padding.

`bit_length` is the decoded list's logical length, not its popcount or an assumed committee size. Always check serialized length, delimiter/unused bits, and `signers=popcount(data bits)` when these fields are exposed. Never count the delimiter as a signer. If a decoded bitlist has more than 2,048 data bits, emit `{bit_length: N, missing: "limit_exceeded"}` and retain the other available metadata; do not export a prefix. This fixed telemetry bound keeps the normal maximum to 257 bytes (516 hex characters including `0x`), even for oversized-but-decodable invalid input. `{missing: "not_exposed"}` denotes a hook gap. Neither missing form permits reconstructing a signer set from its count. Valid workloads beyond this bound require a future contract change before claiming complete signer coverage.

`committee` is either `{members: N, state_root: "0x..."}`, the same object with `state_root: {missing: "not_exposed"}`, or `{missing: "not_checked"|"missing_state"|"not_exposed"}`. `members` is the length of the actual ordered validator committee used by this attempt, and `state_root` identifies that exact state, not an unrelated head or target root. Expose an already known root; do not compute an entire beacon-state tree hash solely for measurement. `not_checked` means this path did not consult a committee; `missing_state` means the required state was unavailable; `not_exposed` means instrumentation lacks the assignment. A known committee whose length differs from the decoded bitlist may legitimately occur on a rejected message; retain both values. Accepted/usable aggregates and successful local publications must agree with the committee length when it is exposed, and must not report `invalid_committee_bits`.

For a fixed, resolved committee assignment, union bit positions within `(chain, vote.slot, committee_index, attestation_data_root, assignment)` to obtain unique claimed signers. For **usable coverage**, include only attempts with an actual `usable` timestamp and deduplicate the union at that cutoff. An accepted verdict alone, a publication, or a holding queue is not usable. `already_available` adds no new usable time or signers without its earlier insertion record. A deferred-but-inserted result is pool available, not proof of current-block eligibility. These events describe historical pool availability; they do not track later eviction, reorg removal or final selection, so do not present the cumulative union as current packable coverage.

Bit position j maps to element j of the committee under the state used by that attempt. Across reorgs/clients/states, equal slot/index alone does not prove equal ordered assignments. Use known state identities plus an authoritative committee mapping/equality check; distinct state roots can still have identical committees. Without that check, partition or flag the ambiguous records rather than unioning them. Missing state identity means cross-state equality is unproven, not that the current canonical committee can be substituted. This permits per-node, per-assignment usable participation without requiring another sentry to observe the aggregate, while keeping absolute validator-index and canonical-inclusion claims conditional on a sound state mapping. The full data root prevents different payload votes being combined, but it does not replace committee identity or signature validation.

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

Every schedule includes `scheduled_publish_unix_ns`: the nominal UTC publication target for that duty revision. For proposals this is normally slot start; for committees it is the applicable broadcast target, including staggering. It is not an abandonment cutoff or a promise that signing/publication finishes at that instant. Committee schedules separately include `collection_unix_ns`, committee index, size and committees per slot; stagger position is optional. Record the client's applicable schedule, not a hardcoded offset assumed by the analysis. Schedule discovery may happen before or after the target; `known` is always the actual discovery time.

`pq.duty_completed` closes a revision with actual terminal time, outcome and reason:

- Committee: `collection_closed` point; available and selected unique signer counts where already known; publication reference and publication time when published. Counts refer to the selected vote data. Selected cannot exceed available when both are present.
- Proposal: `selection_time`, `selected_operations` and `reused_messages` arrays; parent root whenever a selection occurred; attestation record count and claims grouped by vote slot where already available. Empty arrays indicate no referenced result, not unknown successfully selected data.

Outcomes: `published`, `suppressed`, `no_inputs`, `empty`, `unavailable`, `failed`, `cancelled`, `superseded`, `missed_deadline`. `suppressed` applies to committee broadcast; `empty`/`unavailable` apply to proposal selection. `published` requires `published_at`, meaning actual libp2p publish invocation with an accepted result; an earlier application enqueue is not publication. Successful publication after the nominal target remains `published`. Use `missed_deadline` only for a duty actually abandoned because its cutoff was reached, not for a later successful publication. Before publication, outcome remains unfinished unless an explicit terminal condition occurs.

There is no `late` flag in 0.4. For `published`, analysis joins the exact duty reference and revision and computes the signed integer difference `published_at.unix_ns - scheduled_publish_unix_ns`. Equality gives zero; preserve negative values. This is offset from a target, not construction duration or proof of a missed deadline. Missing schedules leave delay unknown. If owner and publisher are different processes/hosts, this UTC comparison inherits their clock uncertainty; never subtract their monotonic clocks. Any classification threshold is a documented common experiment-analysis policy, not a hidden client tolerance.

For `outcome=missed_deadline`, `reason` MUST be `deadline` and `deadline_unix_ns` MUST record the actual client cutoff that caused abandonment. The cutoff is allowed to equal or differ from the nominal target; never substitute the target, terminal time or an analysis tolerance for an unobserved cutoff. Capture it from the same policy used to abandon that duty. If scheduling uses a monotonic deadline, retain its UTC mapping from the scheduling anchor, not a fresh export-time conversion. This field is forbidden for all other outcomes. A missed-deadline completion cannot carry `published_at` or `publication`; if publication may already have occurred, do not fabricate abandonment. Clients must instrument the applicable cutoff before claiming 0.4 conformance on this path. Suppression/cancellation remain their own outcomes and never erase proof work already performed.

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
| Measurement/exporter health | Generated and terminally dropped logical records by event, failed export calls, and applicable pre-record loss/summary-state evictions; cumulative per emitting process. See the mandatory [exporter-health contract](EXPORTER_HEALTH.md). |

Record counter gaps and unsupported mappings. Host CPU/clock data may come from existing exporters; clients need not duplicate it. Histograms are supplemental, with documented boundaries and units, and cannot substitute for per-operation records. Use only current-slot vote fields for slot normalization; receipt slot is not vote slot.

### Exporter health for every emitting process

Clients and deployments **MUST** implement the [operational Prometheus requirements](EXPORTER_HEALTH.md), including separate VC processes. The minimum covers generated records, terminally dropped records and failed export calls, with bounded labels and visible zeros. The exporter must decode structured acknowledgements on each supported OTLP Logs transport. Existing metric names can be mapped when their semantics agree. Collect these metrics from each process's existing private endpoint. The [operational revision](EXPORTER_HEALTH.md#revision-history) is unchanged by the 0.4 duty correction.

### Short aggregate-traffic buckets

Add `pq.aggregate_traffic` when the client can cheaply count aggregate-topic payload copies at existing networking hooks. Each record contains one topic and one second of observations: `window_start`, `bucket_ns="100000000"`, and exactly ten ordered `buckets`. Each bucket has `rx` and `tx`, each either `{payload_bytes, message_copies}` or `{missing: "not_exposed"|"not_observed"}`. No peer IDs or per-message traffic records are added.

Bucket i covers the half-open monotonic interval `[window_start.mono_ns + i × 100000000, window_start.mono_ns + (i+1) × 100000000)`. Choose the window origin once per process, retain it across batches, and advance windows by exactly one monotonic second. Capture a paired UTC/monotonic anchor `(U0, M0)` once when the traffic observer starts. For a nominal boundary at monotonic `M`, label its UTC as `U0 + (M - M0)`. `window_start` carries this mapped UTC and the nominal monotonic boundary; the envelope timestamp is the similarly mapped window close, not export time. These are derived boundary labels, not claims that a timer actually sampled the clocks at those exact instants. The offset encoded by these pairs must remain constant for that observer/process lifetime; never silently re-anchor after a wall-clock step. Document this mapping under the instrumentation revision. Use host clock synchronization/offset/error metadata to flag affected cross-node comparisons; without adequate clock coverage their precision is unknown. Callback timestamps assign buckets using monotonic time even when timers wake late. A restart starts a new process identity, anchor and window origin. This exception applies only to nominal traffic-window boundaries; other event boundaries retain actual captured times.

`rx_scope` and `tx_scope` each declare `code_location`, `payload_encoding` (`compressed`, `uncompressed`, or `unavailable`), and `copy_basis`. RX uses `all_received_copies`: count complete aggregate payloads delivered by the networking decoder, including duplicates before gossip deduplication. TX uses `per_recipient`: count each complete payload copy successfully handed to a peer's outbound queue, including forwarding and repeat sends. This is queue-handoff traffic, not confirmed delivery or NIC bytes. Do not count a failed enqueue. Count only payload bytes, excluding RPC/control framing and transport retransmissions. Use the compressed payload length if already exposed; otherwise label uncompressed counts and keep them separate in analysis. Do not recompress or hash payloads for telemetry.

RX includes each decoder-delivered publish entry with an identifiable topic and complete payload, even if envelope validation, graylisting, snappy decoding, SSZ decoding or application validation rejects it. Count a represented empty payload as one zero-byte copy. A truncated/malformed or oversized frame rejected before the decoder exposes topic/payload cannot be attributed to aggregate traffic and is outside this scope; do not add another parser or relax limits for measurement. Host/transport counters cover the broader traffic. Count each decoded entry once, including entries delivered through an invalid-message list.

TX remains counted after successful peer-queue acceptance even if the copy later expires, is removed by IDONTWANT, or is lost through disconnection/transport failure. Those later outcomes do not undo the handoff. A peer with multiple connections still counts once per successful peer-queue insertion. These counters measure compressed (or explicitly labeled uncompressed) pubsub payload copies, excluding protobuf/RPC/control framing, encryption overhead and retransmissions. They do not measure physical-link utilization or delivery acknowledgements.

If the required copy hook is absent, use `copy_basis=unavailable`, identify the unavailable hook and mark that direction `not_exposed`; do not substitute unique receipt counts or estimated recipients. A callback crossing a bucket boundary counts its entire payload in the bucket containing the callback timestamp. It does not describe byte-by-byte physical transmission.

An observed empty bucket has explicit zero counts. An incompletely observed bucket (startup, shutdown or local observation loss) is `not_observed`, not zero. Emit full observed windows even if every count is zero. Missing windows are unknown; export loss/evictions remain counted by existing measurement-health counters. Emit windows only after their nominal close. On shutdown, flush completed windows and leave the unfinished window unknown; do not stamp future bucket-close times. Never extrapolate partial counts to a full bucket.

Advance window assignment on payload callbacks as well as timer wakeups, so delayed polling cannot put a copy into the wrong bucket. Bound catch-up work and retained windows; evicted windows remain unknown with visible loss counts. If an observation is lost to contention or counter overflow, mark the affected direction/bucket `not_observed`; never report its surviving partial total as complete. Use fixed-size in-memory counters, a bounded ring of completed windows and the existing asynchronous exporter. Batch ten buckets once per second per aggregate topic, with no 100 ms network request or Prometheus label containing a time, slot, peer or message ID. Unsupported hooks are an explicit coverage limitation, not a reason to redesign networking for this minimum. Existing cumulative traffic counters remain useful for cross-checking totals.

## 7. Enablement and OpenTelemetry mapping

### Common enable switch

All clients expose:

```text
--telemetry-events=pq
```

The value is a comma-separated list of registered event-family selectors, with no whitespace; selectors are case-sensitive. The registered selectors are `pq`, selecting all applicable `pq.*` events; `cl`, selecting all five [CL object events](CL.md), including the [native stage-result event](CL_READINESS.md); and `bandwidth`, selecting the [traffic context event and gossip metrics](BANDWIDTH.md). Use `pq,cl,bandwidth` for all three profiles; `pq` alone is unchanged. Native readiness has no separate selector. The option may occur once; duplicate option occurrences are a configuration error. Omission disables these event hooks and export. Empty values/items, unknown selectors and wildcards are startup configuration errors; repeated selectors within the list are idempotent. This version does not enable future families implicitly. Clients may support more registered families in later versions without changing the envelope.

This switch enables **measurement events only**. It must not implicitly enable general tracing, ordinary-log export, extra subnet subscriptions or observer proving experiments. Existing metrics are unaffected. `OTEL_*` variables configure transport/resources but do not, by themselves, enable these event hooks. Traces and ordinary application logs have their own switches. Trace sampling must not sample or suppress measurement events; queue/size/export losses remain explicitly counted.

### Standard exporter configuration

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

### Wire representation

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
| each `data.<field>` in a `pq.*` event | Log attribute `pq.<field>` with the same typed value. Flat scalars remain scalars; structured references, timing points, workload objects, missing values and ordered arrays remain OTLP AnyValue maps/arrays. |

For example, `data.reason="queue_full"` becomes `pq.reason="queue_full"`; `data.started={"missing":"not_reached"}` becomes one structured `pq.started` attribute. Do not wrap the whole payload in `pq.data`, JSON-stringify nested values, flatten reference/time objects inconsistently, or put payload fields in Body. There are no literal dots introduced inside the nested object keys. Count/enum/nanosecond-string types and exact nested schema are unchanged.

`error.type` is an additional bounded log attribute on failure outcomes: use the recorded non-`none` reason when one exists, otherwise the bounded outcome value. Failure outcomes here are aggregate validation `rejected|error|dropped|expired|cancelled`; publication `failed`; batch `failed|cancelled`; proof operation `failed|expired|cancelled|discarded_late`; duty `failed|unavailable|missed_deadline`. Do not attach `error.type` to ordinary duplicate suppression, successful publication, or an admitted operation. Its value is derived from the normalized record; it is not another free-form error string. Tools validate this mapping. An aggregate with `pool_outcome=error` also carries `error.type`, using its reason or `pool_error` when no reason is known, even when validation itself succeeded. The exact outcome sets in the schema remain authoritative.

Use a documented instrumentation scope name/version for each emitter. No generic envelope field depends on PQ. The CL family defines its own `eth.cl.*` payload namespace, schema, context and `cl` selector while reusing the `eth.telemetry.*` metadata and resource identity. Other families must be registered before enablement; this release defines no `eth.el.*` payloads.

### Bounded collection and delivery

Reuse SDK batching rather than writing a second bespoke transport when practical, but verify behavior in the pinned SDK. SDK defaults do not establish conformance. Admission and summary state must be bounded, record size/depth bounded, and queue exhaustion must drop/count records instead of waiting for export. Constructing attributes and accessing internal locks still has a cost on the calling thread; test it. Configure attribute count/value limits so required fields are not silently truncated. If a complete record cannot be admitted without truncation, drop it and count the loss.

Apply the [exporter-health accounting boundaries](EXPORTER_HEALTH.md#minimum-counters-and-boundaries) for generated and dropped records, pre-record losses, summary evictions and failed calls. Use the [structured OTLP result](EXPORTER_HEALTH.md#partial-rejection-and-unconfirmed-delivery) from the SDK or a thin adapter to retain the exact aggregate partial-success count. Close requests with populated valid partial acknowledgements without retrying them. Declare an opaque SDK a conformance gap. A timeout can follow remote admission, so keep deduplication IDs across retries. On shutdown, stop producers, preserve completed traffic windows/results, then drain within a bounded deadline before runtime teardown.

The router reconstructs the normalized record before JSON Schema and lifecycle validation. It preserves IDs, exact timestamps and context references. Additional OTel transport/resource metadata and display Body are stored separately, not inserted into the strict event payload. Xatu protobuf field numbering is a transport detail; round-trip the normalized record without loss. No attributes are added to gossip messages.

### Registry and compatibility

[registry/](registry/) is a Weaver semantic-convention registry for the shared metadata/resources, all ten PQ events, five CL object events, the bandwidth context event and the `eth.cl.gossip.*` metrics. [REGISTRY.md](REGISTRY.md) gives pinned commands for checking it, generating documentation and live-checking real OTLP. Scalar types and event attribute requirements are registered. Structurally meaningful maps/arrays use `any` in Weaver 0.28; **the JSON Schema remains required for their nested structure, conditional fields, ranges and lifecycle checks**. Weaver does not prove cross-client gossip-ID compatibility or correct measurement hooks.

Earlier version **0.3** made decoded metadata explicit and requires bounded signer bitlists (or explicit field gaps) on aggregate summaries. It removes optional metadata from first-receipt records, keeping that hook before decoding. This strengthens the strict **0.2** schema incompatibly, so the wire version and registry version advance to `eth.telemetry/0.3` and `0.3.0`. The envelope layout, OTLP mapping, enable flag, event names and transport settings stay the same. The prior [0.2 contract is preserved at commit 54e255b](https://github.com/ethDreamer/pq-measurement-spec/tree/54e255b742ef6046262ffca48193682fc80f7452). Do not relabel 0.2 records or infer missing bitlists from counts; route by the declared version. Mixed-version timing comparisons may use genuinely equivalent fields, but report metadata/signer coverage separately.

Version 0.2 previously changed the wire format from `pq.measurement/0.1`, including attribute mapping and enable/configuration controls. Those records likewise need their own versioned intake. No dual-format exporter or automatic migration is required. Publishing this contract does not update clients or ingestion; coordinate and test the rollout before claiming the new coverage.

## 8. Shared examples and acceptance

`examples.json` includes two nodes, a successfully published/received/validated aggregate, a rejected aggregate, a committee proof, an initial merge and an improving merge, and their duty outcomes. Values and revisions are illustrative, not benchmark observations or real gossip test vectors.

`conformance-duty.json` adds structural/protobuf cases for both duty kinds, signed target offsets and actual abandonment cutoffs. Run `python tools/validate.py` for all current fixtures.

Expected calculations in `conformance-cases.json` include:

| Case | Expected result |
| --- | --- |
| Accepted aggregate | 300 ms publication-to-receipt; 45 ms receipt-to-usable; 15 ms validation queue; 20 ms validation execution. |
| Rejected aggregate | Rejection retained; no usable timestamp. |
| Committee proof | 50 ms queue, 500 ms backend, 50 ms output processing. |
| Improving merge | 50 ms queue, 2 s backend; 384 summed input claims, 320 unique input/output claims, 256 baseline claims, 64 added claims. |

Structural validation is necessary but insufficient. Clients/routers also implement the lifecycle, reference and arithmetic rules above. Check duplicate export, restart, incomplete operation, batched/deferred validation, native/caller/RPC timing, hybrid and zero-child proposal work, multi-call plans, malformed receipt, queue drops, deferred insertion failure, pre-ID publication failure, late publication, incompatible metric units and clock uncertainty. Do not require timestamp delivery order or subtract clocks from different processes.

Before declaring cross-client conformance, teams must compare their named code hooks and test a real signed aggregate across two clients: the same bytes/topic must produce the same existing gossip ID, and publication/receipt must join. Supply a shared captured message fixture with the expected ID for the chosen network version; illustrative IDs here do not test the gossip algorithm. Verify instrumentation overhead with matched collection-off/on runs, including an unavailable collector.

The measurement boundaries incorporate source-hook feasibility reviews of Lighthouse, Lodestar, Prysm and Teku. Version 0.3 added metadata and bitlist requirements; 0.4 corrects duty timing. Neither certifies any client implementation. The registry/fixture checks recorded in validation.json are local tooling checks, not a live client/Xatu pilot or cross-client gossip test.

### Additive CL registry release

Registry package **0.4.0** adds the independently dispatched [CL object family](CL.md) under shared wire envelope `eth.telemetry/0.3`. `schema.json`, PQ fixtures and PQ required-field semantics remain unchanged. `cl.schema.json` is separate; `pq.context` never resolves CL context references. Deploy receiver/schema/storage support before selecting `cl`; older receivers may acknowledge and discard unsupported names. Changing shared envelope fields or existing PQ/context semantics would require a separate compatibility decision, which this addition does not make.


### CL selector consolidation

Registry **0.6.0** consolidates native import, data-availability and EL results into `cl`. This is a selector and conformance change: `cl` now selects all five events, including `eth.cl.object_stage`, with the applicable native-hook requirements in [CL_READINESS.md](CL_READINESS.md). A registry minor-version bump identifies this changed configuration contract; the wire remains `eth.telemetry/0.3` because event payload shapes, field meanings and optional snapshot semantics are unchanged. Older four-event clients do not provide complete current CL coverage merely because they accept `cl`. Verify supporting client revisions and native hooks, then receiver storage support, before rollout; retain historical records with their declared coverage. See [the compatibility and rollout requirements](CL_READINESS.md#compatibility-and-enablement).

### Additive bandwidth profile

Registry **0.7.0** adds `bandwidth`, `eth.cl.traffic_context` and `eth.cl.traffic` with a separately dispatched [schema](bandwidth.schema.json) and `eth.cl.traffic.*` payload attributes. Registry **0.8.0** replaces `eth.cl.traffic` with the `eth.cl.gossip.io` and `eth.cl.gossip.messages` cumulative counters and drops the context's clock, window and legacy-aggregate fields. Existing PQ/CL shapes, wire envelope 0.3 and the five-event `cl` selector remain unchanged. [BANDWIDTH.md](BANDWIDTH.md) defines category/byte boundaries, missingness, canonical-source selection for existing aggregate mirrors and receiver-first rollout. [BANDWIDTH_HOOKS.md](BANDWIDTH_HOOKS.md) records source-inspected implementation gaps, not runtime certification.

### Duty timing correction — wire 0.4 / registry 0.9.0

The current normative contract is `eth.telemetry/0.4`. Earlier revision descriptions above describe their releases, not the current wire version. See [SCHEMA_0_4.md](SCHEMA_0_4.md) for the breaking duty-field changes, preserved 0.3 source and receiver-first migration. All current event-family fixtures use 0.4; CL and traffic-context payload meanings are otherwise unchanged. Metrics retain their existing OTel contract.
