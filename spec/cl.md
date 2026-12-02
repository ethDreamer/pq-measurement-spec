# Consensus-object timing family

The `cl` family measures signed beacon blocks and signed execution-payload envelopes. Its events are `eth.cl.context`, `eth.cl.object_published`, `eth.cl.object_received`, `eth.cl.object_processed` and [`eth.cl.object_stage`](cl-stages.md).

[cl.schema.json](../schemas/cl.schema.json) defines exact record shape under `eth.telemetry/0.4`. The capture tables, linked reference functions and [native stage rules](cl-stages.md) specify source behavior using observations of existing client work. Clients choose their own data structures and scheduling. See the [implementation checklist](../guides/implementing-cl.md) and [wire migration guide](../guides/migrating-to-wire-0.4.md).

## Enablement and export

Select all five events with `--telemetry-events=cl`, or use `pq,cl` for both families. Apply the [shared selector and OTLP Logs rules](common.md#common-enable-switch). PQ-only clients reject `cl`. Older four-event clients can accept it with incomplete coverage. Verify the binary, hooks and [receiver-first support](../guides/ingestion.md#cl-object-ingestion).

Use the [bounded asynchronous exporter](exporter-health.md#additive-cl-family-applicability) and preserve publication, validation, retransmission, duties, subscriptions and peer selection. CL measurement needs no packet capture or peer lists.

Apply the [shared typed attribute and failure mapping](common.md#wire-representation). Reject PQ payload attributes on CL records.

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
| `object_published`, `object_processed` | `terminal.unix_ns`, when the telemetry summary closes |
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

Use [`check_causal_identity`](../tools/reference/cl_lifecycle.py#L252) for exact message and missing-marker compatibility across a first receipt and its attempts. Later evidence can resolve an unexposed receipt identity while preserving the original record. Missing identity limits matching coverage.

When required observations are unavailable, omit the unsupported event/path and declare the gap. Preserve the other supported events and attempts for the same object. Use zero only for an observed zero.

For Gossipsub, verify compatible ID rules, match by genesis root/time, kind, full topic and gossip ID, then compare known decoded identities. For different protocols, match full block or signed-envelope root within chain, slot and kind. Without a signed-envelope root the tuple `(beacon_block_root, builder_index, execution_block_hash, slot)` yields only candidates. Retain competing publications and report ambiguity. Future adapters may expose existing content identity. Fragment and announcement IDs are outside this profile.

## Publication lifecycle

Use the [publication boundaries](common.md#publication-capture) for one summary per `handoff` of a complete signed object, before protocol-specific serialization and queueing. Allocate a fresh `publication` reference. Pure library forwarding adds no handoff. An HTTP request, slot tick or socket event alone supplies no capture boundary. Capture the networking API call as `invoked` and its result as `returned`. On direct calls, `invoked` may equal `handoff`.

Evaluate closure at the actual source opportunity, including the first opportunity at or after expiry. Supply captured points and any definitive local or library result, including pre-call failure, duplicate suppression or actual operation timeout. Signal an observed telemetry timeout separately. Use `terminal` as occurrence. Leave protocol work running at telemetry expiry. Declare known success with missing required source timing unsupported. Library acceptance gives no origin evidence.

<!-- BEGIN GENERATED CL PUBLICATION CLOSURE -->

Tested reference decision [`publication_at_opportunity`](../tools/reference/cl_lifecycle.py#L37).

```python
def publication_at_opportunity(
    handoff: Point,
    now: Point,
    slot_duration_ns: int,
    invoked: Boundary,
    result: PublicationResult | None = None,
    *,
    result_observation_timed_out: bool = False,
    closed: PublicationDecision | None = None,
) -> PublicationDecision | None:
    """Close once from facts available at this actual source opportunity.

    All points use the handoff process clock. A confirmed non-invocation by
    this opportunity is 'not_reached'; absent knowledge is 'not_exposed'.
    A result is a definitive protocol disposition, including a pre-call
    failure or actual operation timeout. Absence alone is not a failure.
    None leaves observation pending. 'unsupported' means known success
    lacks required source points and its path must be declared incomplete.
    """
    if closed is not None:
        return closed

    observed = [handoff]
    if isinstance(invoked, Point):
        observed.append(invoked)
    if result is not None and result.returned is not None:
        observed.append(result.returned)
    observed.append(now)
    mono_points = [int(point.mono_ns) for point in observed]
    require(all(point.process_id == handoff.process_id for point in observed), "Mixed publication clock origins")
    require(mono_points == sorted(mono_points), "Reversed monotonic publication points")

    if result is None:
        expired = mono_points[-1] - mono_points[0] >= 2 * slot_duration_ns
        if expired or result_observation_timed_out:
            return ClosedPublication(invoked, "not_exposed", "not_observed", "timeout", now)
        return None

    returned = result.returned
    if invoked == "not_reached":
        require(
            result.kind == "failure" and returned is None,
            "A definitive pre-invocation result requires a local failure without a library return",
        )
    if invoked == "not_applicable":
        require(returned is None, "Library return cannot occur on an inapplicable path")
    if result.kind == "success":
        if not isinstance(invoked, Point) or returned is None:
            return "unsupported"
        outcome, reason = "accepted", "none"
    elif result.kind == "duplicate":
        outcome, reason = "duplicate_suppressed", "duplicate"
    else:
        outcome, reason = "failed", result.failure_reason or "other"
    if returned is None:
        returned = invoked if invoked in ("not_reached", "not_applicable") else "not_exposed"
    return ClosedPublication(invoked, returned, outcome, reason, now)
```

<!-- END GENERATED CL PUBLICATION CLOSURE -->

| `role` | Origin evidence |
| --- | --- |
| `originator` | `local_duty` when this process constructs/signs or owns the actual proposer/builder duty, or `configured_producer` for an explicit VC/builder origin association. The opaque `reference` resolves to that duty or the fixed deployment association for this object/slot. |
| `api_submission`, `republication`, `unknown` | Unknown evidence. Use `api_submission` for an API caller of unknown provenance and `republication` for a known remotely obtained object. |

API arrival, valid signatures, first observed publication and propagation peers provide no origin proof. Preserve genuine application attempts from API replicas and report ambiguous attribution. No peer ID is required.

## Receipt and processing lifecycle

| Point | Capture boundary |
| --- | --- |
| `received` | First complete-object application delivery from the adapter. Ignore socket bytes, fragments, announcements and postvalidation SSE/log callbacks as receipt hooks. Prefer a boundary before application decode and validation queueing. |
| `admitted` | Each real attempt's application queue submission or immediate start. Capture separately from receipt, including submission followed by queue rejection. |
| `decode_started`, `decode_finished` | Active decode boundaries, including the actual failed return. Use `not_applicable` for predecoded RPC/API, resumed or zero-copy paths without a distinct decode. |
| `validation_started`, `validation_finished` | Active application acceptance-check boundaries. Prior executor queueing is outside decode and validation. |

The receipt ID names the first observed delivery of a distinct message in a compatible [observation window](#observation-windows). Use [`observe_delivery`](../tools/reference/cl_lifecycle.py#L158) to decide whether an actual delivery emits a receipt. Retain its reference before export enqueue, and attempt the enqueue before application validation starts. Failed export can leave the retained reference unresolved. Set `source` to the actual path (`gossip|rpc|api|self|replay`). Declare per-delivery coverage for unkeyed observations. An ID first exposed on an attempt cannot retroactively deduplicate earlier receipts.

Use [`bind_attempt`](../tools/reference/cl_lifecycle.py#L214) for each real processing attempt, whether on a later copy or a genuine retry. Allocate a fresh attempt ID and capture that attempt's own admission, decode and validation. Duplicates discarded before application processing add no attempt. If the binding is unavailable, omit the unsupported processing summary, account for the gap and preserve independent supported observations. Use the [bandwidth profile](bandwidth.md) to measure duplicate volume.

| Disposition | Processing outcome |
| --- | --- |
| Application acceptance checks pass | `accepted/none` with real validation start/finish and decoded identity. Individual roots can remain unavailable. EL, DA and import are independent observations. |
| Pending dependency or other deferred work | `deferred`. Close with that disposition and track only genuine later work as a new attempt. |
| Already known or ordinary no-work decision | `ignored` |
| Decoder returned failure | `decode_error` with `not_decoded` metadata and no validation execution. Preserve the decode finish. |
| Actual rejection, error, drop, cancellation or telemetry expiry | `rejected\|error\|dropped\|cancelled\|expired` as observed. Preserve earlier points and decoded identity if present. |

Use schema-bounded reasons and a non-`none` reason for failure. No exception text or payload is required.

### Processing summary closure

Close after the observed disposition and selected readiness observations, by two slots from this attempt's admission or at the first scheduler opportunity after expiry. A still-running attempt at expiry closes as `expired/timeout`. Capture actual terminal. Close once, without cancelling or rescheduling protocol work. Later native results leave the summary unchanged and do not create a processing attempt.

### Readiness snapshot

Snapshot fields are required and measurement is optional.

| Field | Optional observation |
| --- | --- |
| `imported` | Actual insertion in the local fork-choice/store import scope, as declared. |
| `payload_available` | Envelope and required verified custody/sampled blob data passed local CL/data checks and are usable for payload attestation. Declare any EL/import gate and keep such measurements apart from independent pre-EL DA. |
| `execution_validated`, `execution_status` | Source EL response and one of `valid\|invalid\|syncing\|accepted`; use `not_observed` status without an envelope response. |
| Block DA/EL fields | Use `not_applicable`, including `execution_status`. |

An uncaptured snapshot point can be `not_exposed` even when the context declares the corresponding native hook. An applicable point pending at terminal is `not_reached` when observed as such. A native result can emit independently without snapshot duplication. Readiness is optional for handoff-to-receipt comparisons and required for end-to-end validation or availability claims. A segmented adapter must identify complete reassembly and decode readiness at the whole-object boundary. No chunk or per-peer schema is needed.

### Observation windows

The [reference window and key budget](../tools/reference/cl_lifecycle.py#L96-L97) are 64 receiver slots and 4,096 keys per process, including recovery markers. Supply nondecreasing slots from the receiver's timeline, independent of object claims. [`observation_key`](../tools/reference/cl_lifecycle.py#L144) defines the lookup key.

Scope covers chain genesis and slot duration, protocol, variant, ID rule, source, mode, receipt/decode/validation boundaries, preprocessing order and clock semantics. Use a distinct scope when equivalence across contexts is unknown. A compatible retry can carry the original reference past lookup expiry. Changed scope needs a new actual delivery to begin a first-observation window.

Apply [`observe_delivery`](../tools/reference/cl_lifecycle.py#L158) to live entries, expiry, misses and recovery markers. Resolve competing copies with nonblocking lookup and reservation. Retire entries at expiry and keep usable bindings. When evicting key evidence early, pass its expiry to [`observation_loss_until`](../tools/reference/cl_lifecycle.py#L153). Scopes on the same receiver timeline may share a horizon. More precise bounded evidence can establish absence sooner.

A recovery marker retains evidence for its key without carrying a receipt. A marker may still withhold a receipt for that key after general recovery. Report withheld coverage separately from tracking failure.

## Bounded state, loss and evidence

- Keep observation evidence and loss tracking within the [bounded observation budget](#observation-windows). Track at most 4,096 pending summaries per process, sharing that pending budget with optional [stage correlations](cl-stages.md#async-ownership-ordering-and-bounded-state). Publish telemetry limits independently of protocol limits.
- Apply [exporter health and shutdown rules](exporter-health.md#additive-cl-family-applicability). Account for pre-record loss (including contention or lost dedup/summary state), abandoned constructed records and correlation-detail loss at their respective boundaries. Equivalent metrics may be mapped. Flush captured summaries within the exporter shutdown deadline and count known losses.
- Report uptime, sequence gaps, health and unresolved context/receipt joins together. A sequence gap alone establishes no loss cause.

### Offline record validation

Apply shape and wire checks before joining. [`check`](../tools/cl.py#L18) covers recorded source identity, occurrence and monotonic ordering. Wall-time order is unrestricted. [`check_sequence`](../tools/cl.py#L70) covers retry identity, lifecycle IDs, context/coverage consistency and resolved receipt timing.

Use [`check_partial_identity`](../tools/reference/cl_lifecycle.py#L297) for known claims on carried causal refs and same-context message keys, even if the receipt or context rows are missing. Compare across contexts only with compatible network and message-ID evidence or an actual shared causal reference. Apply the [native stage link rules](cl-stages.md#offline-stage-links) to optional refs. Preserve unresolved IDs, missing markers and conflicts through [storage and queries](../guides/ingestion.md#cl-object-ingestion).

[Fixture validators](../guides/tooling.md#static-and-round-trip-checks) check selected invariants. Receipt enqueue ordering, real expiry opportunities, complete coverage and bounded nonblocking capture require [source and canary evidence](../guides/implementing-cl.md#acceptance).

### Timing analysis

| Quantity | Calculation and scope |
| --- | --- |
| Publication offset | `handoff.unix_ns - nominal_slot_start`. Includes scheduling/waiting and production. Construction, VC signing and builder/API transfer require separate correlated instrumentation. |
| Dissemination interval | `remote.received.unix_ns - origin.handoff.unix_ns`. Includes sender encoding/queueing and any receiver work before its declared boundary. This whole-object interval gives neither wire one-way latency nor relay causality. |
| Queue wait per attempt | `decode_started.mono_ns - admitted.mono_ns` for an attempt that decodes, otherwise validation start minus that attempt's admission for predecoded/resumed work. |
| First observation to attempt completion | `terminal.mono_ns - received.mono_ns` on the shared observation. For subsequent copies and retries this measures elapsed time since first observation. Per-copy delivery delay needs a separate capture. |
| Subsequent queue/handoff | `validation_started.mono_ns - decode_finished.mono_ns` when both points exist. Active decode and validation durations use their own start/finish. |

For network-only cohorts use gossip and, separately, identified RPC/repair. Exclude API/self/replay. Cross-node UTC comparisons require offset/error/sync evidence for both hosts. Report combined uncertainty and origin ambiguity, treat absent clock quality as unknown and exclude unsynchronized/ambiguous measurements from precise claims. Preserve negative intervals. A receiver can observe before the publisher's asynchronous return.
