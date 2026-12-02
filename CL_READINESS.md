# Native CL readiness stages (registry 0.6.0)

The CL family includes **one** native stage-result event, `eth.cl.object_stage`, for actual import, data-availability and execution-layer results. It closes the gap between receiving/validating an object and making it useful locally. It does not measure head selection, attester vote selection, proof work or packet transmission.

## Why a stage event

| Approach | Benefit | Limitation |
| --- | --- | --- |
| Populate existing `object_processed.readiness` only | No new event/storage route; suitable for milestones completed before that attempt closes | Cannot amend a closed summary. Async DA/EL/import may finish after two slots or on another task without a new validation attempt. Holding attempts open biases or truncates slow paths. |
| Independent `object_stage` results (**recommended**) | Captures actual native results even after validation closes; works for column-triggered DA and EL updates; no telemetry-only waiting | One small schema/route and up to three usual result records per object; results still need identity and coverage validation. |

Keep the existing readiness snapshot fields and old records valid. Producers need not duplicate a milestone into a processing summary. Leave a snapshot `not_reached` if it had not occurred when that summary closed, or `not_exposed` when that snapshot path does not capture it. These are snapshot-local meanings, not an assertion that the new stage hook is absent. Import/DA/EL context hook declarations describe the actual stage instrumentation.

## Compatibility and enablement

**`--telemetry-events=cl` selects all five CL events**, including `eth.cl.object_stage`. Use `--telemetry-events=pq,cl` for PQ and CL measurements together. There is no separate readiness selector. No tracing, extra duties, subscriptions or consensus behavior is enabled.

Historically, registry package **0.6.0** changed selector and conformance requirements, with a minor-version bump. It preserved shared envelope **`eth.telemetry/0.3`** and every existing PQ/CL record shape and meaning; no wire-version bump was needed for that enablement-only change. Older four-event CL clients may accept `cl` but do not satisfy complete current CL readiness coverage. Their historical records remain valid for their declared hooks. Before enabling this revision, verify supporting client revisions and native hook declarations, and canary actual stage results through storage. Flag acceptance alone does not establish coverage.

The new event uses the existing `eth.cl.*` attribute namespace, CL context, resource identity, source clocks, process-wide event sequence and exporter health controls. Receivers must add event/schema/protobuf/storage/query routing before producers are enabled. Existing strict receivers do not recognize this event; an OTLP ACK is not storage evidence. No change to legacy SSE timestamps is implied.

## Exact record shape

[cl.schema.json](cl.schema.json) is authoritative. Besides the shared envelope, data contains:

| Field | Meaning |
| --- | --- |
| `stage_id` | Process-qualified unique identifier for this actual stage result. Export retries retain the original event sequence and payload. |
| `object_kind`, `object` | Decoded block/envelope identity using existing rules; uint64 builder index stays a decimal string. Never compute an expensive root solely for telemetry. Explicit unavailable roots reduce exact-join coverage. |
| `message` | Existing gossip identity, or explicit unavailable/not-applicable marker. A native stage may lack a gossip ID; it is not a new network receipt. |
| `related_receipt`, `related_attempt` | Original local references when actually carried by the owning work. Otherwise `{missing:"not_exposed"}`; use `not_applicable` when no network receipt/validation attempt owns the work (for example a local producer). Never attach a convenient first receipt merely because roots match. |
| `stage` | `import`, `data_availability`, or `execution`. |
| `observed` | Existing paired `{process_id,unix_ns,mono_ns}` captured at the native result/transition. Record Timestamp equals this UTC value, not export time. |
| `outcome`, `reason` | Stage-specific result below; bounded reasons, no exception text. |

`error.type` is required for stage outcomes `invalid`, `error` and `cancelled`, using their bounded non-`none` reason. It is absent for `success`, `valid`, `syncing` and `accepted`.

One record describes one actual result, not a whole object's final fate. `stage_id` is unique across these stage records in a process. Re-observing a cached result does not create a new result/time. A distinct EL request or a real retry producing another result gets a fresh stage ID; it may reference the same object and original receipt. Multi-engine implementations report the logical result used by the BN at the declared boundary, not one event per hidden endpoint retry. Detailed Engine API RPC tracing remains separate.

## Native boundaries and applicability

| Stage | Required capture boundary | Outcomes | What it does not mean |
| --- | --- | --- | --- |
| `import` (blocks and envelopes) | Successful completion of the local import operation, after the fork-choice/store changes required by that client's import contract are committed and visible to normal consumers. Capture before later notification/export work. A real import error/cancellation is observed where returned. | `success`, `error`, `cancelled` | Canonical head selection, durable disk fsync beyond the client's normal guarantee, or complete EL validity. Optimistic import remains import. |
| `data_availability` (envelopes) | The client's actual availability decision that the envelope and required verified custody/sampled blob data satisfy its CL/data prerequisites. Capture at the resolver transition, including when later data arrival unblocks an already received envelope. | `success`, `error`, `cancelled` | All global data recovered, whole-envelope byte receipt alone, or EL VALID. A bad individual column is not a terminal failure of the envelope's availability attempt if other sources can still supply it. |
| `execution` (envelopes) | The BN's observation of the logical `newPayload` result for this envelope, **before** mapping statuses into an optimistic/verified enum. Include rejected and transient error paths. | `valid`, `invalid`, `syncing`, `accepted`, `error`, `cancelled` | An execution result on the beacon block, EL completion inferred from import, or VALID inferred from a non-error response. |

Successful/ordinary statuses have `reason=none`. `invalid` uses `invalid_object` (or `invalid_block_hash` where the protocol exposes that status). Errors use `storage_error`, `rpc_error`, `timeout` or `other` as applicable. Cancellation uses `cancelled`. A timeout here is an **actual operation timeout**, not expiration of telemetry retention. A stage that never ran emits no result; it is not an error or zero-duration operation. No-EL configurations must declare execution `not_applicable` and must not synthesize VALID from a local hash check.

For envelopes, `syncing` and `accepted` are explicitly non-final execution results. Preserve a subsequent actual VALID/INVALID result as a separate result. Do not overwrite history, relabel the earlier result, or infer the time of definitive validity from a later fork-choice cache. Later forkchoiceUpdated verdict propagation is outside this `newPayload` result scope and must remain a separate, explicitly labeled data source.

`data_availability` reports the **actual decision time**, not a counterfactual earliest time at which the required bytes happened to exist. Some implementations admit/check DA only after EL completes. They must declare that post-EL gate in `coverage.hooks.payload_available.description`; do not fabricate an earlier independent DA timestamp. Such data supports total local readiness comparisons but cannot isolate independent DA service time. If independent DA is the experiment's question, that missing native hook remains a coverage gap. Networking changes must not silently move this boundary.

Block EL/DA are not applicable in this split-envelope profile. Supporting a different fork/object model needs a separate applicability agreement rather than silently populating envelope fields on blocks.

## Async ownership, ordering and bounded state

Gossip validation completion, data readiness, EL response and import are separate facts. Their observation order is not globally fixed; DA and EL can overlap. A stage can occur after its related processing summary's terminal time and after its two-slot limit. This is valid and **does not reopen that summary**, create a fake validation retry, or alter its outcome. No extra stage event is required for every internal implementation step.

Carry cheap source references through existing work/cache handles when practical. When shared work merges receipts, retain the known causal reference only if unambiguous; otherwise leave it `not_exposed` and join by qualified object identity in analysis. Event context describes the native stage hook/configuration at observation time; a related older receipt can use a different immutable context, provided network/source identity remains compatible. Same-process related admission/receipt may not occur after the stage result; source clocks from other processes cannot be copied into these local references.

Do not introduce an unbounded telemetry pending map or prolong an object solely to await these events. Capture the result directly from actual work/transition. If optional correlation tracking is needed, it shares the existing 4,096-entry pending budget; eviction removes only references/telemetry state, never consensus work. A later actual result can still emit decoded identity with missing references. Count correlation detail loss separately from loss of an entire generated record. Existing exporter bounds and loss-before-generation rules apply.

On process restart, use a new process ID. Do not claim an old cached imported object became ready at startup. Persisted/cache-replayed readiness without the original source time is outside native-stage timing coverage. No synthetic result is emitted on a telemetry timer or shutdown; actual cancelled tasks may emit cancellation if the result is observed. Abrupt shutdown or lost telemetry leaves an unknown result, exposed by coverage/health, not a fabricated failed stage.

## CL readiness conformance

A client claiming complete current `cl` coverage must:

1. Capture block and envelope import, envelope availability resolver transitions and envelope EL results for every **declared supported source path**, including the path where data arrives after the envelope. Declare unsupported ingress paths explicitly; the initial Lighthouse gossip-only scope does not establish RPC coverage.
2. Declare exact code locations and timing prerequisites in existing context hooks. `available` means the result hooks are installed; a present event name or optional field is not enough. `not_exposed` remains ingestible but fails the native readiness requirements for that applicable stage/path. `not_applicable` requires a real configuration/protocol reason.
3. Retain success, error, cancellation and non-final EL outcomes where the stage actually runs. Do not report only successes or equate processing-summary expiry with operation expiry.
4. Avoid claiming source-path-complete or independent-DA coverage from a combined post-EL hook. Deployment acceptance records which source paths and boundary cohorts were exercised.
5. Meet existing sender/collector health and loss requirements. Counts of received objects, stage observations and unknown/censored outcomes must be available to analysis.

CL readiness requires **native results**, not mandatory success on every input. An invalid envelope may never reach DA/import. A healthy stage-capable process can have no stage records when no operation applies. Eligibility and protocol prerequisites, not an unconditional three-results-per-receipt rule, define expected outcomes.

## Analysis and collection acceptance

- Resolve stage context independently of arrival order. Retain events with missing receipt/attempt rows; missing references can be legitimate, eviction or collection loss. Never reject otherwise valid stage events just because a context or receipt has not arrived yet.
- Match the exact object/network and source process. A shared block root alone is not a unique envelope identity. If signed-envelope root or message ID is unavailable, retain ambiguity rather than choosing a convenient origin or receipt.
- Use same-process monotonic differences for receipt-to-import/availability/EL response. Cross-node publication-to-stage uses source UTC plus both clocks' uncertainty. Do not sum overlapping DA and execution intervals.
- Keep separate curves for complete receipt, native import, actual data availability and EL statuses. A derived "all prerequisites satisfied" time is the maximum of the **applicable, successfully observed** prerequisites for the same object and version of the local policy, with conflicting/later invalid verdicts retained. It is not a directly measured attestation/head time.
- Report missing result by cutoff as `not_observed_by_cutoff` in analysis. Distinguish inapplicable stage, known invalid prerequisite, active work, unknown source state and telemetry loss where evidence permits; absence alone is not failure. Extend collection windows to see delayed work, retaining right-censored samples.
- When comparing old snapshot-only clients with stage emitters, use a qualified union of equivalent milestones, never add their counts. A matching snapshot and stage point is one observation; differences/conflicts are retained. Snapshot truncation must not become an apparent faster tail.

The new event normally adds up to three result records per imported envelope and one per imported block, plus real execution/processing retries or failures. At 185 observing processes and 12-second slots that is approximately **61.7 extra records/s** network-wide when every node handles one block and envelope per slot. At an illustrative 1 KiB/record, about **5.5 GB/day uncompressed**, before replication/compression; measure real sizes. This excludes existing lifecycle events and is not a fixed upper bound under retries. No per-validator, per-peer or chunk-level expansion is required.

## Implementation feasibility and acceptance scenarios

[CL_READINESS_HOOKS.md](CL_READINESS_HOOKS.md) maps representative source hooks and required review questions. [readiness.examples.json](readiness.examples.json) and `tools/validate_readiness.py` exercise late stages, overlapping DA/EL, non-final EL then VALID, missing references, errors, incorrect cross-process references and conflicting identities through the unchanged OTLP envelope. They are fixture checks, not evidence that clients implement these native hooks.

Required real-client tests: delay DA beyond two slots without another gossip validation; resolve via both envelope-last and data-last paths; delay/return each EL status including error; exercise optimistic import, import failure, duplicate delivery and local/cache paths; restart or disconnect the exporter; reorder stage and context delivery. Verify exact native timestamps survive into storage, no consensus work is changed, and no success-only filtering or unbounded telemetry retention is introduced.

Current registry **0.9.0** uses event envelope `eth.telemetry/0.4`; native-stage payloads and hooks remain unchanged. See [the wire migration guide](SCHEMA_0_4.md).
