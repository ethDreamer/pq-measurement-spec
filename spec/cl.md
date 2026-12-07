# Consensus-object timing family

The `cl` family measures signed beacon blocks and signed execution-payload envelopes. Its events are `eth.cl.context`, `eth.cl.object_publication`, `eth.cl.object_received`, `eth.cl.object_processed` and [`eth.cl.object_stage`](cl-stages.md).

[cl.schema.json](../schemas/cl.schema.json) defines exact record shape under `eth.telemetry/0.6`. The capture tables, linked reference functions and [native stage rules](cl-stages.md) specify source behavior using observations of existing client work. Clients choose their own data structures and scheduling. See the [implementation checklist](../guides/implementing-cl.md) and [wire migration guide](../guides/migrating-to-wire-0.6.md).

## Enablement and export

Select all five events with `--telemetry-events=cl`, or use `pq,cl` for both families. Apply the [shared selector and OTLP Logs rules](common.md#common-enable-switch). PQ-only clients reject `cl`. Older four-event clients can accept it with incomplete coverage. Verify the binary, hooks and [receiver-first support](../guides/ingestion.md#cl-object-ingestion).

The optional [PTC vote timing](cl-ptc.md) and [individual attestation](cl-attestation.md) profiles reuse context, publication and receipt. The attestation profile also defines its own subscription history event. The rules below specify block and envelope timing.

Use the [bounded asynchronous exporter](exporter-health.md#additive-cl-family-applicability) and preserve publication, validation, retransmission, duties, subscriptions and peer selection. CL measurement needs no packet capture or peer lists.

Apply the [shared typed attribute and failure mapping](common.md#wire-representation). Reject PQ payload attributes on CL records.

## Vote slot sampling

Use the same effective slot list for a given profile on every compared publisher and receiver. Pin both lists and the chain configuration in the deployment configuration. The flags configure their respective profiles independently, and the lists may overlap.

| Selector | Example option | Declaring context attribute |
| --- | --- | --- |
| `cl-attestation` | `--telemetry-attestation-slots=4,8,16,24` | `attestation_sampling` |
| `cl-ptc` | `--telemetry-ptc-slots=6,10,18,26` | `ptc_sampling` |

Each flag takes a comma-separated list of zero-based slot positions in the network's epoch. Use ASCII decimal digits without signs or whitespace. Leading zeros are allowed. Reject repeated occurrences of a flag, empty values or items, duplicate numeric positions, positions outside `0..slots_per_epoch-1`, or use of a flag without its selector as startup configuration errors. Omit the flag to capture every slot when the profile is enabled. The supported network epoch length is 1 through 64 slots.

Every current vote profile emitter declares its effective policy in its immutable context, including the default. The policy has `slots_per_epoch` and `slot_positions`, a nonempty list of distinct integers in increasing order. For example, `attestation_sampling={"slots_per_epoch":32,"slot_positions":[4,8,16,24]}`. Sort a configured list before use and emission. Compare effective lists and epoch lengths. A changed policy requires a new context. See the [migration guide](../guides/migrating-to-wire-0.6.md#registry-0160) for previously published context shapes.

For both publication and receipt, capture a signed object if `object.slot % slots_per_epoch` is in `slot_positions`. Decide at the first available vote slot before telemetry-only identity or receipt reservation work. If native decoding exposes the slot later, preserve the actual capture point according to the profile's hook rules while deferring the membership decision. Late deliveries use the object's vote slot even across epoch boundaries. An unreadable slot or a missing observation on a selected path is a coverage gap. Exclude votes outside the list from receipt denominators and misses. Attestation subscription history runs continuously, including on slots outside the list.

## Context and clocks

Use the [shared paired source clocks](common.md#source-clocks-and-missing-points). All CL points and `LocalRef` values name the emitter. Resolve context by family, process and context ID. Use distinct CL and PQ contexts and IDs with a shared process-wide `event_seq`. CL requires no PQ prover metadata or changes to `pq.context`. A forwarding sidecar must preserve the original resource, envelope, clocks and sequence to claim baseline coverage.

Publish immutable context before dependent emission. Reannounce the identical record on reconnection. A new publication of unchanged context data may use a new sequence. Changed context data requires a new ID. Retain the observation's context on compatible attempts. Changed semantics require a new context and a real delivery to begin another receipt lifecycle.

Context declares chain genesis root/time and slot duration, client and instrumentation revisions, `protocol`, `protocol_variant`, `gossip_id_rule`, `deployment_ref`, limits and clock origin/resolution. Use `gossipsub` for the initial control. Experimental protocols must expose the same complete-object boundaries. The variant identifies configuration and leaves object identity unchanged. Pin the ID algorithm/version/encoding or use `not_applicable` for non-gossip protocols. Operator metadata behind `deployment_ref` maps image/source, host and clock monitor, node class, region, link limits and configured producers. Keep credentials and full manifests off the hot path.

For each kind declare supported receive sources and publication roles. In `description`, name exact code locations, boundary semantics, paths and outcomes for handoff, network result, receipt, decode, application validation, import, payload availability and EL result. Use `available` for actual hooks, `not_exposed` for applicable gaps, and `not_applicable` for operations absent from the path. Event reservation and SSE subscription alone provide no coverage. Declare API/RPC/self/replay paths independently and whether decompression, deduplication and the networking validation queue precede receipt (`yes|no|unknown`). Exclude unsupported or unknown boundary cohorts from complete-baseline comparisons.

Set `clock.source_process_id` to the emitter and declare positive clock resolution at its actual precision. Capture actual wall time including wall steps, without floating-point conversion or reconstruction from an export-time anchor.

| Event | Source occurrence used for record Timestamp |
| --- | --- |
| `context` | Actual context publication |
| `object_received` | `received.unix_ns` |
| `object_publication`, `object_processed` | `closed.at.unix_ns` |
| `object_stage` | `observed.unix_ns` |

## Object and message identity

| Type | Meaning |
| --- | --- |
| `beacon_block` | Slot, proposer index and canonical **unsigned beacon message** root. |
| `execution_payload_envelope` | Slot, associated beacon message root, builder index, execution block hash and signed-envelope SSZ root when cheaply exposed. Keep the beacon, execution, unsigned-envelope and signed-envelope identities distinct. |
| Root and index encoding | Roots are lowercase `0x` plus 32 bytes. `builder_index` is a canonical uint64 decimal string, including `BUILDER_INDEX_SELF_BUILD = 18446744073709551615`. Preserve schema bounds and encoding for other indices/counts. |
| `message` | Stack-provided `{topic, gossip_id}` with full fork/topic and lowercase whole-byte hex ID, or an allowed missing marker. The ID distinguishes encoded messages, including competing envelope/signature copies. |

Treat decoded fields as claims until validated. Use `{missing:"not_exposed"}` for a root requiring telemetry-only computation. Reuse existing roots/IDs and avoid telemetry-only decoding or hashing, including large envelopes. A failed encode provides no invented message ID.

| Missing marker | Meaning where the schema allows it |
| --- | --- |
| `not_reached` | Point unreached by this summary's terminal. Later work may reach it. |
| `not_exposed` | Instrumentation gap, unavailable observation, or snapshot capture omitted. |
| `not_applicable` | No corresponding operation or identity for this path. Exclude that stage from comparisons. |
| `not_decoded` | Whole-object metadata when decoding did not complete successfully. Local signed publication already has an object. |

Use [`check_causal_identity`](../tools/reference/cl_lifecycle.py#L222) for exact message and missing-marker compatibility across a first receipt and its attempts. Later evidence can resolve an unexposed receipt identity while preserving the original record. Missing identity limits matching coverage.

When required observations are unavailable, omit the unsupported event/path and declare the gap. Preserve the other supported events and attempts for the same object. Use zero only for an observed zero.

For Gossipsub, verify compatible ID rules, match by genesis root/time, kind, full topic and gossip ID, then compare known decoded identities. For different protocols, match full block or signed-envelope root within chain, slot and kind. Without a signed-envelope root the tuple `(beacon_block_root, builder_index, execution_block_hash, slot)` yields only candidates. Retain competing publications and report ambiguity. Future adapters may expose existing content identity. Fragment and announcement IDs are outside this profile.

## Publication lifecycle

Use the [publication boundaries](common.md#publication-capture) for each complete signed-object handoff before protocol serialization. Pure library forwarding, an HTTP request alone and slot/socket events do not qualify. Direct calls may share handoff and invocation.

Close at the first actual opportunity with a known result, or the first opportunity at/after two slots from handoff. The reference takes definitive pre-call failure, suppression and real operation timeout as results. Pass observation timeout or an actual interruption separately. `handoff` timing can be unavailable when the actual handoff is known. Use the same monotonic horizon from the real locally tracked handoff.

<!-- BEGIN GENERATED CL PUBLICATION CLOSURE -->

Tested reference decision [`publication_at_opportunity`](../tools/reference/cl_lifecycle.py#L33).

```python
def publication_at_opportunity(
    handoff: Point,
    now: Point,
    slot_duration_ns: int,
    invoked: Boundary,
    result: PublicationResult | None = None,
    *,
    result_pending: bool = False,
    result_observation_timed_out: bool = False,
    observation_interrupted: bool = False,
    closed: ClosedPublication | None = None,
) -> ClosedPublication | None:
    if closed is not None:
        return closed
    if result is not None:
        local = result.stage == "local"
        require(local == (invoked == "not_reached"), "Result contradicts invocation")
        require(invoked != "not_applicable", "Publication result requires an applicable call path")
        require(not local or result.outcome != "accepted", "Acceptance requires a networking result")
    points = [p for p in (handoff, invoked, result.at if result else None, now) if isinstance(p, Point)]
    require(all(p.process_id == handoff.process_id for p in points), "Mixed publication clock origins")
    times = [int(p.mono_ns) for p in points]
    require(times == sorted(times), "Reversed monotonic publication points")
    if result is not None:
        return ClosedPublication(invoked, result, now, "resolved")
    expired = times[-1] - times[0] >= 2 * slot_duration_ns or result_observation_timed_out
    if expired or observation_interrupted:
        state = "pending" if result_pending else "unknown"
        return ClosedPublication(invoked, state, now, "expired" if expired else "interrupted")
    return None
```

<!-- END GENERATED CL PUBLICATION CLOSURE -->

| `role` | Origin evidence |
| --- | --- |
| `originator` | `local_duty` when this process constructs/signs or owns the actual proposer/builder duty, or `configured_producer` for an explicit VC/builder origin association. The opaque `reference` resolves to that duty or the fixed deployment association for this object/slot. |
| `api_submission`, `republication`, `unknown` | Unknown evidence. Use `api_submission` for an API caller of unknown provenance and `republication` for a known remotely obtained object. |

API arrival, valid signatures, first observed publication and propagation peers provide no origin proof. Preserve genuine application attempts from API replicas and apply the [shared result eligibility rules](common.md#publication-capture) to verified origin candidates. Use the `network_result` hook description for API-return semantics. No peer ID is required.

## Receipt and processing lifecycle

| Point | Capture boundary |
| --- | --- |
| `received` | First complete-object application delivery from the adapter. Ignore socket bytes, fragments, announcements and postvalidation SSE/log callbacks as receipt hooks. Prefer a boundary before application decode and validation queueing. |
| `submitted`, `admission` | Each attempt's [submission and queue disposition](common.md#summary-capture), including refusal. |
| `decode_started`, `decode_finished` | Actual decode boundaries, including failed return. Use `not_applicable` for predecoded, resumed or zero-copy paths without separate decode. |
| `validation_started`, `validation_finished` | Elapsed application acceptance operation from its first substantive check to its acceptance or other disposition. A known acceptance can survive missing timing. |

Use [`observe_delivery`](../tools/reference/cl_lifecycle.py) for actual deliveries. Retain the first observation's ref and attempt to enqueue the receipt **telemetry record** before application validation. The `source` is `gossip|rpc|api|self|replay`. Declare unkeyed per-delivery scope. A later ID cannot retroactively deduplicate earlier deliveries.

Use [`bind_attempt`](../tools/reference/cl_lifecycle.py) for later copies and real retries with a compatible first observation. Allocate a fresh attempt ID and preserve its own timings and disposition, even if the original ref is unavailable. Duplicates discarded before application processing add no attempt. Use [bandwidth](bandwidth.md) for their volume.

Decode can precede submission or run in the worker after queue admission. A preliminary gate checks whether to present the input for validation, for example extracting a routing slot or filtering a raw prefix. If the gate ends the path before decode or validation, those boundaries are `not_reached`. A substantive check applies an object acceptance rule, such as the envelope's transaction limit derived from the parent gas limit or bid. Count it inside validation even when it operates on serialized bytes. Validation can therefore end without decode or span a subsequent decode.

On the emitter's monotonic clock, the observed points in each chain must be nondecreasing, skipping missing points:

- `submitted` → `admission.at` → `validation_started` → `validation_finished`
- `decode_started` → `decode_finished` → `validation_finished`

Every observed point is at or before `closed.at` and, when the first receipt resolves, at or after `received`. In the validation hook description name the serialized checks, work on each side of the queue, and included waits such as slot eligibility, state fetches or internal lock acquisition. The interval measures elapsed time, including those waits. Finish when the application disposition is fixed, even if import continues in the same call. [Native stages](cl-stages.md) keep their own boundaries.

Close on the application decision, decode failure or refusal of this attempt's admission queue. That refusal records `admission.outcome=rejected` with decision and validation `not_reached`. Preserve prior decode and decoded identity. For a failed decode, retain the failed return when exposed and use `outcome=decode_error` and `object={missing:"not_decoded"}`. Validation stays `not_reached` for decode-first failure. If substantive validation had already started, retain its actual start and finish at the decode failure or its resulting application disposition. If an applicable queue's submission is unreached on an early exit, use `submitted={missing:"not_reached"}` and `admission={outcome:"not_reached"}`.

At the first observation opportunity at or after two slots, close unresolved work with expiry and the available result state. Measure the horizon from the attempt's actual submission once reached, including when its timestamp is unavailable on the wire. Before submission, or on a path with no queue, measure from the actual start of the current attempt, such as delivery for its initial decode or the start of work on a real retry. Apply [shared closure rules](common.md#summary-capture).

### Readiness evidence

Put actual import, DA and EL results in [native stages](cl-stages.md). Optional `readiness_gaps` records already known `not_reached`, `not_applicable` or `not_exposed` for `import`, `data_availability` or `execution` at processing closure. An absent key makes no per-attempt claim. Block DA/EL are inapplicable. Use existing observations without waiting or adding watches. A stage without carried refs can support qualified object-level analysis with weaker exact attempt linkage. Absence of a stage row cannot by itself distinguish pending, loss and unavailable or inapplicable work.

### Observation windows

The [reference window and key budget](../tools/reference/cl_lifecycle.py#L65-L66) are 64 receiver slots and 4,096 keys per process, including recovery markers. Supply nondecreasing slots from the receiver's timeline, independent of object claims. [`observation_key`](../tools/reference/cl_lifecycle.py#L113) defines the lookup key.

Scope covers chain genesis and slot duration, protocol, variant, ID rule, source, mode, receipt/decode/validation boundaries, preprocessing order and clock semantics. Use a distinct scope when equivalence across contexts is unknown. A compatible retry can carry the original reference past lookup expiry. Changed scope needs a new actual delivery to begin a first-observation window.

Apply [`observe_delivery`](../tools/reference/cl_lifecycle.py#L127) to live entries, expiry, misses and recovery markers. Resolve competing copies with nonblocking lookup and reservation. Retire entries at expiry and keep usable bindings. When evicting key evidence early, pass its expiry to [`observation_loss_until`](../tools/reference/cl_lifecycle.py#L122). Scopes on the same receiver timeline may share a horizon. More precise bounded evidence can establish absence sooner.

A recovery marker retains evidence for its key without carrying a receipt. A marker may still withhold a receipt for that key after general recovery. Report withheld coverage separately from tracking failure.

## Bounded state, loss and evidence

- Keep observation evidence and loss tracking within the [bounded observation budget](#observation-windows). Track at most 4,096 pending summaries per process, sharing that pending budget with optional [stage correlations](cl-stages.md#async-ownership-ordering-and-bounded-state). Publish telemetry limits independently of protocol limits.
- Apply [exporter health and shutdown rules](exporter-health.md#additive-cl-family-applicability). Account for pre-record loss (including contention or lost dedup/summary state), abandoned constructed records and correlation-detail loss at their respective boundaries. Equivalent metrics may be mapped. Flush captured summaries within the exporter shutdown deadline and count known losses.
- Report uptime, sequence gaps, health and unresolved context/receipt joins together. A sequence gap alone establishes no loss cause.

### Offline record validation

Apply shape and wire checks before joining. [`check`](../tools/cl.py#L27) covers recorded source identity, occurrence and monotonic ordering. Wall-time order is unrestricted. [`check_sequence`](../tools/cl.py#L78) covers retry identity, lifecycle IDs, context/coverage consistency and resolved receipt timing.

Use [`check_partial_identity`](../tools/reference/cl_lifecycle.py#L267) for known claims on carried causal refs and same-context message keys, even if the receipt or context rows are missing. Compare across contexts only with compatible network and message-ID evidence or an actual shared causal reference. Apply the [native stage link rules](cl-stages.md#offline-stage-links) to optional refs. Preserve unresolved IDs, missing markers and conflicts through [storage and queries](../guides/ingestion.md#cl-object-ingestion).

[Fixture validators](../guides/tooling.md#static-and-round-trip-checks) check selected invariants. Actual processing boundaries, real expiry opportunities, complete coverage and bounded nonblocking capture require [source and canary evidence](../guides/implementing-cl.md#acceptance).

### Timing analysis

| Quantity | Calculation and scope |
| --- | --- |
| Publication offset | `handoff.unix_ns - nominal_slot_start`. Includes scheduling/waiting and production. Construction, VC signing and builder/API transfer require separate correlated instrumentation. |
| Dissemination interval | `remote.received.unix_ns - origin.handoff.unix_ns`. Includes sender encoding/queueing and any receiver work before its declared boundary. This whole-object interval gives neither wire one-way latency nor relay causality. |
| Submission-to-work per attempt | Subtract `submitted.mono_ns` from the start of the first work that the named queue dispatches, when both points are exposed. Use the declared first worker boundary, decode start or validation start. The interval includes admission and dispatch. To isolate admission-to-work, use `admission.at.mono_ns` when the actual acceptance instant is exposed. |
| First observation to attempt completion | `closed.at.mono_ns - received.mono_ns` on the shared observation. For subsequent copies and retries this measures elapsed time since first observation. Per-copy delivery delay needs a separate capture. |
| Decode-to-validation interval | `validation_started.mono_ns - decode_finished.mono_ns` when decode precedes validation and both points exist. On decode-before-queue paths this includes handoff and queueing. Use each operation's own start and finish for its elapsed duration. Compare equivalent validation scopes and do not add overlapping decode and validation intervals. |

For network-only cohorts use gossip and, separately, identified RPC/repair. Exclude API/self/replay. Cross-node UTC comparisons require offset/error/sync evidence for both hosts. Report combined uncertainty and origin ambiguity, treat absent clock quality as unknown and exclude unsynchronized/ambiguous measurements from precise claims. Preserve negative intervals. A receiver can observe before the publisher's asynchronous return.
