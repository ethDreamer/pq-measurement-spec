# Native CL readiness stages

[`eth.cl.object_stage`](../schemas/cl.schema.json) reports source import, data availability and execution results under the [`cl` selector](cl.md#enablement-and-export). Its scope excludes attester selection, canonical head, proof work and packet transmission.

## Compatibility and enablement

Snapshot-only records remain valid within their scope. See [receiver rollout](../guides/ingestion.md#native-cl-stage-results) and [processing snapshots](cl.md#readiness-snapshot).

## Exact record shape

| Field | Meaning |
| --- | --- |
| `stage_id` | Fresh [`LocalRef`](cl.md#context-and-clocks) per actual result. Export retries preserve sequence and payload. |
| `object_kind`, `object`, `message` | Decoded [object identity](cl.md#object-and-message-identity) and available stack message ID. An unavailable gossip ID is allowed. |
| `related_receipt`, `related_attempt` | The owning work's carried first-observation and attempt refs. Use `not_exposed` for unavailable or ambiguous refs and `not_applicable` when no such owner exists, e.g. local producer work. A matching root alone cannot assign ownership. |
| `observed` | Paired point captured at the result. Use its UTC time for record occurrence. |
| `stage`, `outcome`, `reason` | Values below and exact conditions in [cl.schema.json](../schemas/cl.schema.json). |

Set `error.type` to the bounded reason for `invalid`, `error` and `cancelled`. Omit it for `success`, `valid`, `syncing` and `accepted`.

## Native boundaries and applicability

| Stage | Capture boundary | Outcomes |
| --- | --- | --- |
| `import` | Local import completion once required fork-choice/store changes are committed and visible to normal consumers, before notification/export. Capture real error or cancellation at its observed return. Include optimistic import. The milestone carries the client's ordinary durability guarantee and provides no EL or head verdict. | `success`, `error`, `cancelled` |
| `data_availability` | Actual resolver decision for the envelope and required verified custody/sampled blob data, including data-last completion. Byte receipt alone supplies no availability decision. A bad column is nonterminal when other sources can supply it. A no-blobs decision counts when the resolver runs. The decision covers local prerequisites, independent of EL validity and global recovery. | `success`, `error`, `cancelled` |
| `execution` | BN observation of the envelope's logical `newPayload` result before collapsing statuses into optimistic/verified. Include rejected and transient error paths. Report the result actually used by a multi-engine BN. Hidden endpoint retries, Engine API tracing and later `forkchoiceUpdated` verdict propagation are separate. | `valid`, `invalid`, `syncing`, `accepted`, `error`, `cancelled` |

| Outcome | Reason |
| --- | --- |
| `success`, `valid`, `syncing`, `accepted` | `none` |
| `invalid` | `invalid_object` or actual `invalid_block_hash` status |
| `error` | Applicable `storage_error\|rpc_error\|timeout\|other`. Timeout is the operation's actual timeout. |
| `cancelled` | `cancelled` |

Use only import on blocks in this split-envelope profile. Other fork/object models require a separate applicability agreement. Without EL, declare execution `not_applicable`. Local hash checks and import do not establish EL results. For a DA bypass, such as finalized sync where the resolver never runs, declare the path and emit no DA result.

Declare actual post-EL or post-import DA gates in `coverage.hooks.payload_available.description`. Capture the decision when it occurs. A gated hook can support total local readiness but leaves independent DA unmeasured. Preserve the declared boundary across networking changes.

## Async ownership, ordering and bounded state

```python
def on_actual_native_result(work, result):
    observed = capture_at_result()
    receipt, attempt = actual_unambiguous_refs_if_carried(work)
    try_emit(object_stage, fresh_local_ref(), work.decoded_identity,
             stage_context_at_observation(), receipt, attempt, result, observed)
```

Emit each actual result once. Distinct EL requests or real retries producing new results get fresh IDs. Preserve non-final `syncing` and `accepted` alongside any later actual `valid`/`invalid` results. Cached reads add no results or timing points. Cache replay after restart without original source timing is outside coverage. Later fork-choice verdicts require a separate labeled source. Avoid inferring definitive-validity time from a later cache read.

Carry cheap refs through existing work where practical. Shared work with ambiguous receipt ownership keeps missing refs and can join by qualified object identity in analysis. Correlation tracking shares the [4,096 pending budget](cl.md#bounded-state-loss-and-evidence). Evict only telemetry state, then keep later valid results with missing refs when necessary. Count correlation loss separately from record loss and apply the [exporter bounds](exporter-health.md#additive-cl-family-applicability). Avoid prolonging object lifetime for telemetry.

Gossip validation, DA, EL and import are independent. DA and EL may overlap or finish in either order. Stages can occur after summary closure and beyond its two-slot deadline. Timers and shutdown do not manufacture native outcomes. Abrupt shutdown or loss leaves outcomes unknown. Capture actual cancellation when observed. Internal steps without an applicable stage result need no additional event.

### Offline stage links

If context is present, the corresponding declared hook must be `available`. Use [`check_partial_identity`](../tools/reference/cl_lifecycle.py#L297) for known node, kind, network and object/message claims on carried refs. Repeated claims about one attempt must agree on its receipt even when the attempt is missing. A stage may omit its own message ID. Older compatible receipt/attempt contexts are allowed. When a target resolves, require `observed.mono_ns >= received.mono_ns` or `admitted.mono_ns` respectively. Apply these checks independently of row arrival order.

## CL readiness conformance

Complete coverage requires actual results on every declared applicable source path, including data-last DA, success, actual failures/cancellation and non-final EL outcomes. Declare unsupported ingress/outcome paths and report the exercised boundary cohorts. Expectations follow eligibility and protocol prerequisites. An invalid object can skip DA/import, and a healthy capable process can produce zero stages when none apply. Meet [health requirements](exporter-health.md#additive-cl-family-applicability) and report received-object, stage and unknown/censored counts.

## Analysis and collection acceptance

- Join using [collector](../guides/ingestion.md#native-cl-stage-results) and [identity rules](cl.md#object-and-message-identity). Correlation gaps, eviction and collection loss can leave valid stages unjoined.
- Use local monotonic time from the shared first observation to import/DA/EL, and source UTC with combined clock uncertainty for cross-node publication-to-stage. Avoid summing overlapping DA and EL intervals.
- Keep separate curves for receipt, import, availability and EL statuses. A derived all-prerequisites-satisfied time is the maximum of applicable successfully observed prerequisites for the same object and local policy version. Retain conflicting or later invalid results. Use separate source hooks for attestation or head times.
- Report `not_observed_by_cutoff` in analysis. Distinguish inapplicability, known invalid prerequisites, active work, unknown source state and telemetry loss where possible. Extend collection for delays and retain right-censored samples.
- Compare snapshot-only and native clients by unioning equivalent milestones, counting matching snapshot/stage points once. Preserve differences/conflicts and account for snapshot truncation in the tail.

Typical added volume is up to three results per imported envelope and one per imported block, with further results for real retries or failures. At 185 processes and 12-second slots with one block and envelope each, this is about 61.7 additional records/s (5.5 GB/day uncompressed at 1 KiB/record, before replication/compression). Measure actual sizes. No per-validator, per-peer or chunk expansion is required.

## Implementation feasibility and acceptance scenarios

Use the [native hook checklist](../guides/implementing-cl.md#native-readiness-hooks) and [client acceptance scenarios](../guides/implementing-cl.md#acceptance). [Readiness examples](../tests/fixtures/cl-readiness/examples.json) and [fixture checks](../guides/tooling.md#static-and-round-trip-checks) cover late and overlapping results, EL outcomes, missing refs and identity conflicts.
