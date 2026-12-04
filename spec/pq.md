# PQ measurement events

The `pq` family measures aggregate dissemination and verification, committee proving, recursive merging and duty outcomes. It covers actual network activity and duties. Collection must not change subscriptions or schedule additional proving work.

Apply the [shared event envelope and export rules](common.md) and the [PQ schema](../schemas/pq.schema.json) alongside this specification. See the [measurement requirements](pq-requirements.md) for research questions and expected analysis.

## PQ encoding and identity

PQ counts and indices are JSON integers between 0 and 2^53−1. Times and durations in nanoseconds are unsigned decimal strings. Preserve them exactly through serialization. IDs and hashes are lowercase `0x` hex with whole bytes. Roots are exactly 32 bytes. Nulls and extra undeclared fields are invalid. Omit optional fields when unavailable and keep absence distinct from zero.

Context and operation references must remain resolvable after reconnects. Every known aggregate `message` has one of these shapes. `topic` is the full native fork-qualified topic.

| Transport | Message reference | Value |
| --- | --- | --- |
| GossipSub | `{topic, transport:"gossipsub", gossip_message_id}` | The stack's native message ID, encoded as lowercase whole-byte hex. |
| Waggle | `{topic, transport:"waggle", woof_header_root}` | The WOOF object identifier, exactly the 32-byte SSZ `hash_tree_root(AggregateHeader)` under the context's pinned rule. Reuse the origin header root or the matching native receive tracker ID. |

The reviewed [EIP-8529 draft](https://github.com/kamilsa/EIPs/blob/562417d2886dd49c24baaf282775f8cdc0d768b1/EIPS/eip-8529.md#networking) uses the unsigned header root and commits to the proof chunks in that header. A signed-wrapper root, signature, individual piece ID and proof root are different identities. An unverified receive identifier remains a claim until the application checks the binding. Capture the native ID already available on the path.

Join by `(network, genesis_root, genesis_unix_ns, full topic, transport, identity_rule, native ID)` under resolved contexts. `identity_rule` is a stable versioned identifier shared by implementations of the exact same construction and encoding. Client and instrumentation versions and Waggle push/pull settings are outside this key. Slot and aggregator are useful corroboration when available. They do not uniquely resolve competing objects. A GossipSub ID and a WOOF header root cannot provide an exact cross-transport join. Compare matched network arms and slot/workload cohorts. A local publication, processing, receive-tracker or duty reference still uses its actual process-qualified operation ID.

## Context and hooks

`pq.context` carries chain identity, slot duration, client/prover/instrumentation revisions, proof parameters, effective prover threads where known, and references to hardware, metric-node mapping and the duty schedule. The schema lists required fields. A missing prover revision, parameters or effective thread count must be named in `unavailable`; an exposed thread count must be positive. Hardware metadata must describe CPU model, allocation/quota/affinity, memory limit and native/emulated execution, with unknown values explicit.

`aggregate_transports` maps every transport represented by aggregate references in this context to its identity rule and actual receipt, publication and incomplete-receive hooks. A prover-only context can use an empty map. The deployment maps each rule identifier to an exact protocol/schema revision, object or byte input, algorithm and encoding. Announce a new context when those rules or hooks change. Record effective dissemination configuration and fallback paths in the deployment. A process that observes multiple transports declares each one. Use separate contexts when the same transport has different rules or capture semantics.

For each transport, `receipt` locates the complete-delivery hook and declares decompression and deduplication relative to it. `before` means that operation happened before the receipt timestamp. For Waggle, document the native completion condition and the assembly and header/piece checks that precede this point. `incomplete_receive` names the native terminal hook and declares coverage `observed`, `not_exposed`, or `not_applicable` when the path has no relevant tracking. `publish` names the handoff, invocation and observed API result hooks, describes first origin dispatch coverage, and declares the acceptance boundary. See [publication](#aggregate-publication).

Each team supplies common `hooks` for validation start/finish, pool usability and backend start/finish. Document internal validation waits. Required `backend_scope`, `caller_scope`, and `proof_verify_scope` hook descriptions identify the API/version and whether conversion, serialization, worker queueing and internal lock waiting are included; unavailable scopes say so. If a hook is unavailable, its description says so and its timing is `not_exposed`. Different hook semantics must be identified before combining client results. Required `hooks.validation_batching` declares `individual`, `shared_batch`, `mixed`, `not_applicable` (this process does not validate aggregates), or `unknown`. Required `hooks.validation_batch` names the real batch API/code hook or explicitly explains why it is unavailable/not applicable. This lets ingestion distinguish no applicable batches from missing instrumentation.

Keep every named summary timing field and use the [shared capture and missing-point rules](common.md#source-clocks-and-missing-points). A missing required boundary excludes the record from that timing comparison.

## Aggregate events

| Event | Required identity and timing |
| --- | --- |
| `pq.aggregate_received` | First complete application delivery with typed `message`, first processing `attempt`, and `received` point. Envelope time equals receipt time. |
| `pq.aggregate_receive_incomplete` | Observed terminal native tracking before complete application delivery, with typed `message`, local `tracking` reference, `terminal` point, outcome and reason. Envelope time equals terminal time. |
| `pq.aggregate_processed` | One processing attempt with its original `receipt_attempt`, application decision, independent pool resolution and decoded metadata or gaps. |
| `pq.aggregate_publication` | One eligible publication attempt. See [publication](#aggregate-publication). |
| `pq.validation_batch` | One actual inseparable batch invocation with queue/start/finish, unique members/count and outcome. Occurrence is batch termination. |

Capture `received` at first delivery of a complete aggregate to full-object application processing. For GossipSub this is first delivery of the complete publish payload, before full SSZ decode and metadata enrichment, including malformed payloads with a known native ID. For Waggle this is the first point where the complete aggregate is available to the application with its signed header and successfully reconstructed proof, before full-proof verification or metadata enrichment. A first announcement, first valid piece, or complete set of pieces waiting for reconstruction is an earlier boundary. A worker that reconstructs the proof may stamp receipt inside its existing work immediately when the complete input becomes available. No separate queue or callback is required. Apply [shared submission and admission](common.md#summary-capture) to the actual processing attempt. A worker dispatched before complete receipt can perform decoding or assembly before full-object validation. Record the real submission and admission points even when they precede receipt. For inline processing there may be no queue. `started` begins the post-decode full-object application validation operation, including remaining state checks and cryptography. `finished` is its returned decision. The elapsed interval includes waits inside the declared operation, such as state fetches and internal lock acquisition. Early header or piece checks belong to dissemination before complete receipt. Where reconstruction and verification are fused and individual boundaries are unavailable, declare the corresponding timing coverage gap.

The processing `outcome` records the application decision and `decision_stage` its scope (`decode|precheck|queue|validation`). Give a refusal by the named admission queue its own disposition. When a downstream holding store retains or discards the object, attribute the decision to the phase that observed it and preserve earlier validation evidence. A real dependency timeout or cancellation is a source result. Unreached phases retain their missing timing markers.

Keep the application verdict when applicable asynchronous pool insertion resolves, then close the summary. `pool_outcome=inserted` establishes new production-pool availability at `usable` when timed. `already_available` supplies no new insertion. `not_inserted` and `error` are observed dispositions; use `pool_reason` when available. Distinguish a known insertion lacking timing from `unknown` insertion and known `pending` insertion. Production-pool work belongs to an eligible accepted or deferred attempt. Keep an independently observed pool result if its verdict was lost. Refused work has no such pool result. A dependency holding queue does not qualify. Keep existing tracking and loss behavior when observation ends.

A real reprocessing attempt receives its own ID and carries the original `receipt_attempt` when available. Retain one first complete receipt per message/process with bounded state and reported evictions. When only a real receipt reference survives, keep it even if its row is unresolved. When a real receipt ID is unavailable, use the specified missing marker. Trackers, individual deliveries of pieces, and failed assembly supply no complete-receipt reference.

When native tracking ends without complete application delivery, emit one `pq.aggregate_receive_incomplete` per observed terminal tracker lifetime with a known message identity. Use `failed` for a native definitive failure, `expired` for observed tracking expiry/eviction, or `cancelled` for observed cancellation. Examples include terminal reconstruction failure, tracking expiry with too few valid pieces and native cancellation. Discarding a bad piece while waiting for a later piece keeps the observation open. Retain a later real complete receipt if native tracking succeeds on a subsequent lifetime. A telemetry-state eviction is collection loss. For eligible receivers with no terminal or complete record, preserve unknown/right-censored coverage using eligibility, observation cutoff and health evidence. An absent delivery does not produce a receive event.

**Batch applicability:** emit `pq.validation_batch` only when the real application performs a validation batch whose relevant execution interval cannot be separated per member. Emit one record per actual such invocation, including an actual batch API invocation with one member. Do not manufacture batches from independent validations, shared queue drains, export batches or time windows. A client/path doing only individually timed validations emits no batch event and no batch references; this is conforming. Implementations must populate the context hook applicability fields and name the real hook/API; use `unknown` only for a declared coverage gap, not as evidence that no batches occur. If a real inseparable batch exists but the hook is missing, declare the gap; do not label per-member timing as measured. A reserved event name or schema fixture is not evidence of a production emitter.

In a batch, `members` lists unique attempt references and its length equals `member_count`. Message summaries reference the batch, set inseparable individual `started`/`finished` to `not_applicable`, and retain each message's validation result. Batch duration counts once. Optional `proof_verify_ns` requires `proof_verify_scope=backend|caller` and the corresponding context hook description. It measures nested aggregate-proof verification elapsed time, once per message or batch; never both for the same work, and never add it to its enclosing validation duration.

Parallel cryptographic intervals are not additive CPU costs. If a batch is actually a loop of individually timed verifier calls, record those calls individually; only genuinely inseparable timings use a shared batch.

### Decoded aggregate metadata and signer coverage

Every `aggregate_processed` and `aggregate_publication` summary has `metadata_status`:

| Status | Meaning and required fields |
| --- | --- |
| `decoded` | The complete aggregate was decoded, or a locally constructed aggregate is available. Both `vote` and `sizes` are required, with every field below present as a value or its permitted explicit missing reason. |
| `malformed` | Full SSZ decoding failed. No `vote` or `sizes`; do not salvage partial fields as trusted metadata. For a processing summary this ends at `decode` with `reason=decode_error` after complete delivery. A failed pre-delivery assembly follows the incomplete-receive rule. |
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

`sizes` always contains `ssz_bytes`, `compressed_payload_bytes`, and `proof_bytes`, each an exact nonnegative byte count or `{missing: "not_exposed"}`. `ssz_bytes` is the full uncompressed GossipSub SSZ object (`SignedAggregateAndProof`, including its outer fields/signature). `compressed_payload_bytes` is the actual compressed complete GossipSub payload length observed on this message/publication path. Waggle carries the header and proof pieces, so both GossipSub size fields are `{missing:"not_exposed"}` on that path. `proof_bytes` is the inner proof byte string only, reconstructed for Waggle. Obtain lengths from already exposed bytes or cheap encoded-length accessors. Never recompress, estimate from proof size, or silently substitute uncompressed bytes. A received and published copy can expose different compressed lengths; their uncompressed object/proof lengths must agree when both are known. Missing size fields make that byte comparison unavailable; they do not invalidate the timing sample.

The first-receipt record carries only identity/timing. Capture it at the declared complete-delivery point. Metadata enrichment leaves that source timestamp unchanged. A terminal processing summary repeats its own available decoded metadata, including on deferred reprocessing. It joins the original receipt through `receipt_attempt` plus `message`. Immutable decoded fields must agree for the same scoped typed message identity. Later attempts may expose previously unavailable fields. `committee` can change when reprocessing uses another state. Never resolve a metadata conflict by choosing an arbitrary row, and never count reprocessing or export retries as additional signers. If retained telemetry state is evicted, count the loss; do not regenerate a receipt or invent unknown metadata. A summary that cannot fit the configured record bound is dropped with loss accounting, never truncated.

#### Canonical aggregation bitlist

For up to **2,048 data bits**, encode `aggregation_bits` as `{bit_length: N, ssz: "0x..."}`. The string is lowercase, even-length hex of the original canonical SSZ `Bitlist` serialization **including its delimiter**. No base64, textual bit strings or proof bytes are included. It has exactly `floor(N / 8) + 1` bytes. Within byte `i`, the least-significant bit is position `8*i`. Data positions are `0` through `N-1`; position `N` is a required `1` delimiter, and every bit above `N` in the final byte is zero. When N is divisible by eight, the final byte is exactly `01`. For N=0, the encoding is `0x01` and signers=0; whether an empty aggregate is valid is a separate protocol check. For N=10 and signer positions 0, 3 and 9, the encoding is `0x0906`, signers=3. There is no fixed-width padding.

`bit_length` is the decoded list's logical length, not its popcount or an assumed committee size. Always check serialized length, delimiter/unused bits, and `signers=popcount(data bits)` when these fields are exposed. Never count the delimiter as a signer. If a decoded bitlist has more than 2,048 data bits, emit `{bit_length: N, missing: "limit_exceeded"}` and retain the other available metadata; do not export a prefix. This fixed telemetry bound keeps the normal maximum to 257 bytes (516 hex characters including `0x`), even for oversized-but-decodable invalid input. `{missing: "not_exposed"}` denotes a hook gap. Neither missing form permits reconstructing a signer set from its count. Valid workloads beyond this bound require a future contract change before claiming complete signer coverage.

`committee` is either `{members: N, state_root: "0x..."}`, the same object with `state_root: {missing: "not_exposed"}`, or `{missing: "not_checked"|"missing_state"|"not_exposed"}`. `members` is the length of the actual ordered validator committee used by this attempt, and `state_root` identifies that exact state, not an unrelated head or target root. Expose an already known root; do not compute an entire beacon-state tree hash solely for measurement. `not_checked` means this path did not consult a committee; `missing_state` means the required state was unavailable; `not_exposed` means instrumentation lacks the assignment. A known committee whose length differs from the decoded bitlist may legitimately occur on a rejected message; retain both values. Accepted/usable aggregates and successful local publications must agree with the committee length when it is exposed, and must not report `invalid_committee_bits`.

For a fixed, resolved committee assignment, union bit positions within `(chain, vote.slot, committee_index, attestation_data_root, assignment)` to obtain unique claimed signers. For **usable coverage**, include only attempts with an actual `usable` timestamp and deduplicate the union at that cutoff. An accepted verdict alone, a publication, or a holding queue is not usable. `already_available` adds no new usable time or signers without its earlier insertion record. A deferred-but-inserted result is pool available, not proof of current-block eligibility. These events describe historical pool availability; they do not track later eviction, reorg removal or final selection, so do not present the cumulative union as current packable coverage.

Bit position j maps to element j of the committee under the state used by that attempt. Across reorgs/clients/states, equal slot/index alone does not prove equal ordered assignments. Use known state identities plus an authoritative committee mapping/equality check; distinct state roots can still have identical committees. Without that check, partition or flag the ambiguous records rather than unioning them. Missing state identity means cross-state equality is unproven, not that the current canonical committee can be substituted. This permits per-node, per-assignment usable participation without requiring another sentry to observe the aggregate, while keeping absolute validator-index and canonical-inclusion claims conditional on a sound state mapping. The full data root prevents different payload votes being combined, but it does not replace committee identity or signature validation.

### Aggregate publication

Apply the [shared publication rules](common.md#publication-capture) at these aggregate-specific boundaries. A local publication ID describes one whole-aggregate origin attempt. Record individual sends, relays, pulls and retransmissions outside this attempt count.

| Point | Capture boundary |
| --- | --- |
| `handoff` | The origin hands the complete signed aggregate to its publication path, before transport encoding or dispatch queues. For Waggle the signed header and its bound complete proof are available. A caller that only exposes the later invocation declares invocation-only coverage. |
| `invoked` | Immediately before the actual native whole-aggregate dissemination operation. GossipSub uses its publish API. With Waggle this is the call/transition that presents the complete origin object to the configured dissemination mechanism, including a mechanism that starts by announcing it. A generic upstream enqueue or a per-piece send has a different boundary. |
| `result` | The actual native result or callback. Declare `publish.acceptance=peer_queue` if success establishes at least one accepted origin peer send, `origin_admission` if success establishes the native mechanism took dissemination ownership but can precede peer sends, `unknown` if the scope cannot be resolved, or `not_applicable` when this path has no origin publication. A tracker insert qualifies as origin admission only when it activates the configured dissemination policy. Keep refusal, no-peer, suppression, cancellation and unresolved outcomes according to actual evidence. |
| `origin_dispatch` | First accepted origin handoff of a complete GossipSub publish or the initial Waggle origin advertisement/proof-piece traffic for this attempt to a peer-facing outbound queue, where captured by closure. Capture the acceptance instant independently of the native result. Use `not_exposed` for missing hook evidence and `not_reached` when the instrumented boundary has yet to occur. API acceptance alone supplies no dispatch timestamp. |

A peer queue can accept work before or after the native result. A producer with bounded correlation may keep an accepted summary open until first dispatch is observed or the observation ends. Preserve the accepted result if dispatch remains unobserved at expiry or interruption. Close at the existing result or final-observation opportunity in all other cases. Preserve the API's reported `recipient_count`, including zero, only when it counts peers for the whole invocation. A count of piece actions is a different unit. Apply the [shared result eligibility rules](common.md#publication-capture) and declare any coverage gap where the API returns before a required identity is exposed. Mark a definitive failure or cancellation before identity creation as `message={topic, transport, missing:"not_created"}`. Keep known metadata and actual operation/duty references.

For dissemination analysis, prefer the matched whole-object handoff-to-complete-receipt and handoff-to-usable intervals. A separate invocation-to-endpoint comparison requires equivalent invocation hooks. Classify native acceptance by its declared boundary and require independent comparable origin evidence for precise attribution. Report early dispatch separately when observed. A peer queue observation measures initial dissemination, and successful assembly measures complete delivery. Usability still requires actual production-pool insertion.

The frozen WOOF integration must establish the actual root/encoding and topic binding, transport policy in each arm, handoff/invocation and admission semantics, and completion/tracking hooks. The reviewed draft's 64-piece requirement is revision-specific. A future reconstruction rule uses its actual native successful reconstruction condition. The Lighthouse execution-payload prototype does not establish the WOOF aggregate hooks.

## Proof operation events

`pq.operation_admitted` contains the operation reference, workload and `queued`, plus an owning duty reference/revision when one exists. `pq.operation_completed` repeats these unchanged, adding start/finish/readiness/terminal timing, outcome, and output fields. One operation ID describes one admitted request with at most one actual backend call. A proposal preparation plan may make several calls; it must not appear as a single backend sample.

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

## Duty events

`pq.duty_scheduled` records duty ID, kind, slot, revision and actual `known` time. Revision starts at zero. A changed reservation closes the old revision with `superseded`, then publishes an incremented revision; cancellation closes it with `cancelled`. Unknown duties are not invented after the fact to improve denominators.

Every schedule includes `scheduled_publish_unix_ns`: the nominal UTC publication target for that duty revision. For proposals this is normally slot start; for committees it is the applicable broadcast target, including staggering. It is not an abandonment cutoff or a promise that signing/publication finishes at that instant. Committee schedules separately include `collection_unix_ns`, committee index, size and committees per slot; stagger position is optional. Record the client's applicable schedule, not a hardcoded offset assumed by the analysis. Schedule discovery may happen before or after the target; `known` is always the actual discovery time.

`pq.duty_completed` closes a revision with actual terminal time, outcome and reason:

- Committee: `collection_closed` point; available and selected unique signer counts where already known; publication reference and publication time when published. Counts refer to the selected vote data. Selected cannot exceed available when both are present.
- Proposal: `selection_time`, `selected_operations` and `reused_messages` arrays; parent root whenever a selection occurred; attestation record count and claims grouped by vote slot where already available. Empty arrays indicate no referenced result, not unknown successfully selected data.

Outcomes: `published`, `suppressed`, `no_inputs`, `empty`, `unavailable`, `failed`, `cancelled`, `superseded`, `missed_deadline`. `suppressed` applies to committee broadcast; `empty`/`unavailable` apply to proposal selection. `published` requires `published_at`, meaning actual whole-object publication invocation with a native accepted result. A generic application enqueue supplies no such time. Committee duties reference the corresponding aggregate publication where exposed. Report duty success by documented native acceptance policy and distinguish origin admission from peer-queue acceptance in cross-arm comparisons. Successful publication after the nominal target remains `published`. Use `missed_deadline` only for a duty actually abandoned because its cutoff was reached, not for a later successful publication. Before publication, outcome remains unfinished unless an explicit terminal condition occurs.

For `published`, join the exact duty reference and revision, check kind/slot consistency, and compute the signed integer difference `published_at.unix_ns - scheduled_publish_unix_ns`. Equality gives zero; preserve negative values. This is offset from a target, not construction duration or proof of a missed deadline. Missing or conflicting schedules leave delay unknown. Publish the distribution. If owner and publisher are different processes/hosts, this UTC comparison inherits their clock uncertainty; never subtract their monotonic clocks. Any classification threshold is a documented common experiment-analysis policy, not a hidden client tolerance.

For `outcome=missed_deadline`, `reason` MUST be `deadline` and `deadline_unix_ns` MUST record the actual client cutoff that caused abandonment. The cutoff may equal or differ from the nominal target; never substitute the target, terminal time or an analysis tolerance for an unobserved cutoff. Capture it from the same policy used to abandon that duty. Document the cutoff policy in the deployment/hook mapping and distinguish unlike policies in analysis. If scheduling uses a monotonic deadline, retain its UTC mapping from the scheduling anchor, not a fresh export-time conversion. This field is forbidden for all other outcomes. A missed-deadline completion cannot carry `published_at` or `publication`; if publication may already have occurred, do not fabricate abandonment. Clients must instrument the applicable cutoff before claiming 0.6 conformance on this path. Suppression/cancellation remain their own outcomes and never erase proof work already performed.

Scheduled duties and admitted operations without terminal records remain unfinished/unknown. Restart, collection loss, and actual failure cannot be distinguished solely by absence.

All `reason` fields use: `none`, `invalid`, `duplicate`, `already_covered`, `missing_state`, `no_inputs`, `deadline`, `reorg`, `shutdown`, `backend_error`, `queue_full`, `decode_error`, `early_gate`, `dependency_timeout`, `pool_error`, `duplicate_suppressed`, `accepted_zero_recipients`, `other`. Successful normal outcomes use `none`; `other` is allowed without an unbounded error string.

## Existing metrics and deployment mapping

No additional per-message traffic or hardware event is required. The deployment provides a versioned mapping from `node_id` and validity interval to existing metric selectors, units, sampling interval and reset semantics. This mapping must cover:

| Measurement | Comparable definition |
| --- | --- |
| Aggregate RX/TX | GossipSub cumulative payload bytes and copies, duplicates included and TX counted per recipient. Declare compression and hook. Report unavailable paths explicitly. Waggle piece and metadata traffic belongs to the optional bandwidth profile. |
| CPU | Core equivalents, where 1.0 means one fully occupied logical CPU; report effective allocation separately. |
| Memory | Bytes, with scope identified as process/container/host. |
| Network | RX/TX bytes with interface/container scope; do not add nested counters together. |
| Throttling/steal | Duration or ratio with exact metric definition and units, where available. |
| Clock | Sync status, offset defined as local minus reference UTC in seconds, error estimate in seconds, and sample time. Unavailable precision is explicit. |
| Coverage | Sync status, aggregate-topic subscription status, relevant subnet coverage and peer count over time. |
| Measurement/exporter health | Generated and terminally dropped logical records by event, failed export calls, and applicable pre-record loss/summary-state evictions; cumulative per emitting process. See the mandatory [exporter-health contract](exporter-health.md). |

Record counter gaps and unsupported mappings. Host CPU/clock data may come from existing exporters; clients need not duplicate it. Histograms are supplemental, with documented boundaries and units, and cannot substitute for per-operation records. Use only current-slot vote fields for slot normalization; receipt slot is not vote slot.

### Short aggregate-traffic buckets

Add `pq.aggregate_traffic` when the client can cheaply count complete GossipSub aggregate-topic payload copies at existing networking hooks. The optional [bandwidth profile](bandwidth.md) is the extension point for Waggle piece and metadata counters, whose units are independent of whole-copy counts. Each record contains one topic and one second of observations: `window_start`, `bucket_ns="100000000"`, and exactly ten ordered `buckets`. Each bucket has `rx` and `tx`, each either `{payload_bytes, message_copies}` or `{missing: "not_exposed"|"not_observed"}`. No peer IDs or per-message traffic records are added.

Bucket i covers the half-open monotonic interval `[window_start.mono_ns + i × 100000000, window_start.mono_ns + (i+1) × 100000000)`. Choose the window origin once per process, retain it across batches, and advance windows by exactly one monotonic second. Capture a paired UTC/monotonic anchor `(U0, M0)` once when the traffic observer starts. For a nominal boundary at monotonic `M`, label its UTC as `U0 + (M - M0)`. `window_start` carries this mapped UTC and the nominal monotonic boundary; the envelope timestamp is the similarly mapped window close, not export time. These are derived boundary labels, not claims that a timer actually sampled the clocks at those exact instants. The offset encoded by these pairs must remain constant for that observer/process lifetime; never silently re-anchor after a wall-clock step. Document this mapping under the instrumentation revision. Use host clock synchronization/offset/error metadata to flag affected cross-node comparisons; without adequate clock coverage their precision is unknown. Callback timestamps assign buckets using monotonic time even when timers wake late. A restart starts a new process identity, anchor and window origin. This exception applies only to nominal traffic-window boundaries; other event boundaries retain actual captured times.

`rx_scope` and `tx_scope` each declare `code_location`, `payload_encoding` (`compressed`, `uncompressed`, or `unavailable`), and `copy_basis`. RX uses `all_received_copies`: count complete aggregate payloads delivered by the networking decoder, including duplicates before gossip deduplication. TX uses `per_recipient`: count each complete payload copy successfully handed to a peer's outbound queue, including forwarding and repeat sends. This is queue-handoff traffic, not confirmed delivery or NIC bytes. Do not count a failed enqueue. Count only payload bytes, excluding RPC/control framing and transport retransmissions. Use the compressed payload length if already exposed; otherwise label uncompressed counts and keep them separate in analysis. Do not recompress or hash payloads for telemetry.

RX includes each decoder-delivered publish entry with an identifiable topic and complete payload, even if envelope validation, graylisting, snappy decoding, SSZ decoding or application validation rejects it. Count a represented empty payload as one zero-byte copy. A truncated/malformed or oversized frame rejected before the decoder exposes topic/payload cannot be attributed to aggregate traffic and is outside this scope; do not add another parser or relax limits for measurement. Host/transport counters cover the broader traffic. Count each decoded entry once, including entries delivered through an invalid-message list.

TX remains counted after successful peer-queue acceptance even if the copy later expires, is removed by IDONTWANT, or is lost through disconnection/transport failure. Those later outcomes do not undo the handoff. A peer with multiple connections still counts once per successful peer-queue insertion. These counters measure compressed (or explicitly labeled uncompressed) pubsub payload copies, excluding protobuf/RPC/control framing, encryption overhead and retransmissions. They do not measure physical-link utilization or delivery acknowledgements.

If the required copy hook is absent, use `copy_basis=unavailable`, identify the unavailable hook and mark that direction `not_exposed`; do not substitute unique receipt counts or estimated recipients. A callback crossing a bucket boundary counts its entire payload in the bucket containing the callback timestamp. It does not describe byte-by-byte physical transmission.

An observed empty bucket has explicit zero counts. An incompletely observed bucket (startup, shutdown or local observation loss) is `not_observed`, not zero. Emit full observed windows even if every count is zero. Missing windows are unknown; export loss/evictions remain counted by existing measurement-health counters. Emit windows only after their nominal close. On shutdown, flush completed windows and leave the unfinished window unknown; do not stamp future bucket-close times. Never extrapolate partial counts to a full bucket.

Advance window assignment on payload callbacks as well as timer wakeups, so delayed polling cannot put a copy into the wrong bucket. Bound catch-up work and retained windows; evicted windows remain unknown with visible loss counts. If an observation is lost to contention or counter overflow, mark the affected direction/bucket `not_observed`; never report its surviving partial total as complete. Use fixed-size in-memory counters, a bounded ring of completed windows and the existing asynchronous exporter. Batch ten buckets once per second per aggregate topic, with no 100 ms network request or Prometheus label containing a time, slot, peer or message ID. Unsupported hooks are an explicit coverage limitation, not a reason to redesign networking for this minimum. Existing cumulative traffic counters remain useful for cross-checking totals.

## OTLP payload mapping

Apply the [shared typed attribute and failure mapping](common.md#wire-representation).

## Examples and acceptance

[Example records](../tests/fixtures/pq/examples.json) include two nodes, a successfully published/received/validated aggregate, a rejected aggregate, a committee proof, an initial merge and an improving merge, and their duty outcomes. Waggle examples cover native origin admission, independent peer dispatch, failed reconstruction, a later complete delivery and an actual retry. Values, topics and revisions are illustrative.

[Structural](../tests/fixtures/pq/conformance-shapes.json) and [metadata](../tests/fixtures/pq/conformance-metadata.json) fixtures include valid and invalid records. [Duty fixtures](../tests/fixtures/pq/conformance-duty.json) include structural/protobuf cases for both duty kinds, signed target offsets and actual abandonment cutoffs. Run `python tools/validate.py` for all current fixtures.

Expected calculations in the [conformance cases](../tests/fixtures/pq/conformance-cases.json) include:

| Case | Expected result |
| --- | --- |
| Accepted aggregate | 300 ms publication-to-receipt; 45 ms receipt-to-usable; 15 ms validation queue; 20 ms validation execution. |
| Rejected aggregate | Rejection retained; no usable timestamp. |
| Reconstructed Waggle aggregate | 200 ms handoff-to-complete-delivery; 33 ms complete-delivery-to-usable. A terminal failed tracker supplies no receipt, and the retry references the later real delivery. |
| Committee proof | 50 ms queue, 500 ms backend, 50 ms output processing. |
| Improving merge | 50 ms queue, 2 s backend; 384 summed input claims, 320 unique input/output claims, 256 baseline claims, 64 added claims. |

Structural validation is necessary but insufficient. Clients/routers also implement the lifecycle, reference and arithmetic rules above. Check duplicate export, restart, incomplete operation, batched/deferred validation, native/caller/RPC timing, hybrid and zero-child proposal work, multi-call plans, malformed receipt, queue drops, deferred insertion failure, pre-ID publication failure, late publication, incompatible metric units and clock uncertainty. Do not require timestamp delivery order or subtract clocks from different processes.

Before declaring cross-client conformance, teams must compare their named code hooks and join actual publication and delivery from two clients implementing the same identity rule. For GossipSub, supply complete encoded bytes, full topic and the expected stack message ID. For Waggle, supply the signed header, its proof pieces, full topic and expected native header root from the frozen protocol. Exercise native tracker expiry, terminal reconstruction failure and later complete delivery, along with dispatch observed on either side of native acceptance. Verify instrumentation overhead with matched collection-off/on runs, including an unavailable collector.
