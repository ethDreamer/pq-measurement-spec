# Native CL readiness stages

`eth.cl.object_stage` reports actual import, data-availability and execution-layer results under the [`cl` selector](CL.md#enablement-and-export). Attester selection, canonical head changes, proof work and packet transmission are outside this event. Historical snapshot-only records remain valid within their declared scope.

## Compatibility and enablement

See [receiver rollout](INGESTION.md#native-cl-stage-results) and [processing snapshots](CL.md#receipt-and-processing-lifecycle).

## Exact record shape

[cl.schema.json](cl.schema.json) is authoritative. Besides the shared envelope, data contains:

| Field | Meaning |
| --- | --- |
| `stage_id` | Process-qualified unique identifier for this actual stage result. Export retries retain the original event sequence and payload. |
| `object_kind`, `object`, `message` | Decoded identity and available network message identity follow the [CL identity rules](CL.md#object-and-message-identity). A native stage can lack a gossip ID. |
| `related_receipt`, `related_attempt` | Original local references when actually carried by the owning work. Otherwise `{missing:"not_exposed"}`; use `not_applicable` when no network receipt/validation attempt owns the work (for example a local producer). Never attach a convenient first receipt merely because roots match. |
| `stage` | `import`, `data_availability`, or `execution`. |
| `observed` | Existing paired `{process_id,unix_ns,mono_ns}` captured at the native result/transition. Record Timestamp equals this UTC value, not export time. |
| `outcome`, `reason` | Stage-specific result below; bounded reasons, no exception text. |

`error.type` is required for stage outcomes `invalid`, `error` and `cancelled`, using their bounded non-`none` reason. It is absent for `success`, `valid`, `syncing` and `accepted`.

Each record covers one actual stage result. A distinct EL request or real retry that produces another result gets a fresh stage ID and may use the same object and receipt. Re-observing a cached result adds no record or timing point. In a multi-engine client, report the logical result used by the BN at the declared boundary. Hidden endpoint retries and detailed Engine API tracing are outside this scope.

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

A restarted process uses a new process ID. Cache replay without original source timing is outside native-stage coverage. A telemetry timer or shutdown cannot synthesize a result. Record actual cancellation if observed. Abrupt shutdown or telemetry loss leaves the result unknown.

## CL readiness conformance

A client claiming complete current `cl` coverage must:

1. Capture the [native stages](#native-boundaries-and-applicability) on every declared supported source path, including data-last availability. Declare unsupported ingress paths explicitly.
2. Apply the [context hook declarations](CL.md#context-and-clocks). For an applicable stage/path, `not_exposed` is an ingestible coverage gap. Reserve `not_applicable` for a real configuration or protocol reason.
3. Preserve actual success, error, cancellation and non-final EL outcomes. Report the paths and boundary cohorts exercised in deployment. A combined post-EL hook leaves independent DA unmeasured.
4. Meet [sender and collector health requirements](EXPORTER_HEALTH.md#additive-cl-family-applicability). Make received-object, stage and unknown/censored outcome counts available to analysis.

CL readiness requires **native results**, not mandatory success on every input. An invalid envelope may never reach DA/import. A healthy stage-capable process can have no stage records when no operation applies. Eligibility and protocol prerequisites, not an unconditional three-results-per-receipt rule, define expected outcomes.

## Analysis and collection acceptance

- Follow [collector join rules](INGESTION.md#native-cl-stage-results) and [CL identity rules](CL.md#object-and-message-identity). Unavailable correlations, eviction and collection loss can each leave a stage unjoined.
- Use same-process monotonic differences for receipt-to-import/availability/EL response. Cross-node publication-to-stage uses source UTC plus both clocks' uncertainty. Do not sum overlapping DA and execution intervals.
- Keep separate curves for complete receipt, native import, actual data availability and EL statuses. A derived "all prerequisites satisfied" time is the maximum of the **applicable, successfully observed** prerequisites for the same object and version of the local policy, with conflicting/later invalid verdicts retained. It is not a directly measured attestation/head time.
- Report missing result by cutoff as `not_observed_by_cutoff` in analysis. Distinguish inapplicable stage, known invalid prerequisite, active work, unknown source state and telemetry loss where evidence permits; absence alone is not failure. Extend collection windows to see delayed work, retaining right-censored samples.
- When comparing old snapshot-only clients with stage emitters, use a qualified union of equivalent milestones, never add their counts. A matching snapshot and stage point is one observation; differences/conflicts are retained. Snapshot truncation must not become an apparent faster tail.

The new event normally adds up to three result records per imported envelope and one per imported block, plus real execution/processing retries or failures. At 185 observing processes and 12-second slots that is approximately **61.7 extra records/s** network-wide when every node handles one block and envelope per slot. At an illustrative 1 KiB/record, about **5.5 GB/day uncompressed**, before replication/compression; measure real sizes. This excludes existing lifecycle events and is not a fixed upper bound under retries. No per-validator, per-peer or chunk-level expansion is required.

## Implementation feasibility and acceptance scenarios

Use the [client acceptance checklist](CL_IMPLEMENTATION.md#acceptance) and dated [source-hook mapping](CL_READINESS_HOOKS.md). Run the [readiness examples](readiness.examples.json) with [`tools/validate_readiness.py`](tools/validate_readiness.py) for late and overlapping stages, EL outcomes, unavailable references and identity conflicts.
