# Consensus-object timing family

The `cl` family measures signed beacon blocks and signed execution-payload envelopes. Its events are `eth.cl.context`, `eth.cl.object_published`, `eth.cl.object_received`, `eth.cl.object_processed` and [`eth.cl.object_stage`](CL_READINESS.md).

[cl.schema.json](cl.schema.json) defines exact record shape under `eth.telemetry/0.4`. The capture tables, linked reference functions and [native stage rules](CL_READINESS.md) specify source behavior using observations of existing client work. Clients choose their own data structures and scheduling. See the [implementation checklist](CL_IMPLEMENTATION.md) and [wire migration guide](SCHEMA_0_4.md).

## Enablement and export

Select all five events with `--telemetry-events=cl`, or use `pq,cl` for both families. Apply the [selector](README.md#common-enable-switch) and [OTLP Logs](README.md#standard-exporter-configuration) rules. PQ-only clients reject `cl`. Older four-event clients can accept it with incomplete coverage. Verify the binary, hooks and [receiver-first support](INGESTION.md#cl-object-family-addition).

Use the [bounded asynchronous exporter](EXPORTER_HEALTH.md#additive-cl-family-applicability). Keep networking and validator work nonblocking and preserve protocol behavior, including publication, validation, retransmission, duties, subscriptions and peer selection. CL requires no tracing, ordinary-log forwarding, packet capture or peer lists.

| OTLP item | Mapping |
| --- | --- |
| Payload | One `eth.cl.<field>` attribute per top-level `data.<field>`. Preserve nested maps/arrays, decimal nanoseconds, integer indices and missing markers. Disallow `eth.cl.data`, undeclared CL fields, PQ payload attributes and duplicate attribute/map keys. Retain unrelated metadata separately if needed. |
| Envelope | Use existing resource and `eth.telemetry.*` mappings. LogRecord Timestamp holds source occurrence. Body is absent or a display-only string. TraceId/SpanId are optional. Keep collector callback/ObservedTimestamp separate and avoid deriving events from human logs. |
| `error.type` | Use the non-`none` reason (otherwise the outcome) on publication `failed\|not_observed` and processing `rejected\|decode_error\|error\|dropped\|expired\|cancelled`. Omit it from other lifecycle outcomes and context. See [stage errors](CL_READINESS.md#exact-record-shape). |

## Context and clocks

| Type | Meaning |
| --- | --- |
| `Point` | `{process_id, unix_ns, mono_ns}` captured together at the source boundary. Both times are exact decimal nanoseconds. `mono_ns` uses a fixed process origin. A coarse clock remains coarse. |
| `LocalRef` | `{process_id, id}`. All CL points and local references name the emitter. A restart uses a fresh process UUID and starts its own local IDs and monotonic origin. |
| Context key | `(CL family, process_id, context_id)`. Use distinct CL and PQ contexts and IDs with a shared process-wide `event_seq`. CL requires no PQ prover metadata or changes to `pq.context`. |
| Export identity | `(process_id, event_seq)`. Retried records keep their sequence and payload. A forwarding sidecar preserves the original resource, envelope, clocks and sequence. An adapter without that source identity cannot claim the baseline. |

Publish immutable context before dependent emission. Reannounce the identical record on reconnection. A new publication of unchanged context data may use a new sequence. Changed context data requires a new ID. A processing lifecycle retains its original receipt context even across configuration changes. A changed implementation boundary starts a new lifecycle under the new context.

Context declares chain genesis root/time and slot duration, client and instrumentation revisions, `protocol`, `protocol_variant`, `gossip_id_rule`, `deployment_ref`, limits and clock origin/resolution. Use `gossipsub` for the initial control. Experimental protocols must expose the same complete-object boundaries. The variant identifies configuration and leaves object identity unchanged. Pin the ID algorithm/version/encoding or use `not_applicable` for non-gossip protocols. Operator metadata behind `deployment_ref` maps image/source, host and clock monitor, node class, region, link limits and configured producers. Keep credentials and full manifests off the hot path.

For each kind declare supported receive sources and publication roles. In `description`, name exact code locations, boundary semantics, paths and outcomes for handoff, network result, receipt, decode, application validation, import, payload availability and EL result. Use `available` for actual hooks, `not_exposed` for applicable gaps, and `not_applicable` for operations absent from the path. Event reservation and SSE subscription alone provide no coverage. Declare API/RPC/self/replay paths independently and whether decompression, deduplication and the networking validation queue precede receipt (`yes|no|unknown`). Exclude unsupported or unknown boundary cohorts from complete-baseline comparisons.

Set `clock.source_process_id` to the emitter and declare positive clock resolution. Capture actual wall time and keep wall steps. Preserve precision by avoiding floating point or reconstruction from an export-time anchor. Subtract monotonic times only within one process origin.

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

Keep a known receipt message unchanged on all its attempts. A receipt with message `not_exposed` may resolve to the stack ID on an attempt without changing the receipt row. An inapplicable receipt stays inapplicable. Different concrete IDs for one delivery conflict. Attempt-level `not_exposed` supplies no new identity and can coexist with a concrete attempt ID if the original receipt ID was unexposed or its row is absent. Attempt-level `not_applicable` requires the same marker across that delivery's attempts. Missing identity reduces matching coverage.

When required observations are unavailable, omit the unsupported event/path and declare the gap. Preserve the other supported events and attempts for the same object. Use zero only for an observed zero.

For Gossipsub, verify compatible ID rules, match by genesis root/time, kind, full topic and gossip ID, then compare known decoded identities. For different protocols, match full block or signed-envelope root within chain, slot and kind. Without a signed-envelope root the tuple `(beacon_block_root, builder_index, execution_block_hash, slot)` yields only candidates. Retain competing publications and report ambiguity. Future adapters may expose existing content identity. Fragment and announcement IDs are outside this profile.

## Publication lifecycle

Capture one summary per application handoff of a complete signed object, including early failure, suppression and timeout. Allocate a fresh `publication: LocalRef`. Pure library forwarding adds no application handoff.

| Point | Capture boundary |
| --- | --- |
| `handoff` | Submission to dissemination after object production/signing and before protocol-specific encoding/serialization and queueing. An HTTP request, slot tick or socket event is insufficient. |
| `invoked` | Immediately before the actual networking-library call, after caller encoding/queues. May equal handoff on a direct call. Library-internal encoding/queues follow invocation. |
| `returned` | Actual synchronous return or asynchronous result callback. A channel enqueue or its success cannot stand in for the result. |

| Observation | Outcome and reason |
| --- | --- |
| Actual library success with both invocation and result points | `accepted/none`. This is library acceptance only. Bytes on wire, peer receipt and causal attribution need separate evidence. |
| Actual library duplicate suppression | `duplicate_suppressed/duplicate` |
| Definitive failure | `failed` with `no_peers\|queue_full\|encode_error\|invalid\|cancelled\|timeout\|other`. Use `failed/timeout` for an actual operation timeout with a definitive failure. |
| Observation expires with no known result | `not_observed/timeout` and `returned = {missing:"not_exposed"}`, including while queued or encoding. |

Use [`publication_at_opportunity`](tools/cl_lifecycle.py#L37) for closure. A result already known at the actual close opportunity takes precedence, including when the first opportunity follows the deadline. Without a known result, close on an explicitly observed result-observation timeout, or at the first opportunity at or after two slots from handoff. Capture terminal at closure. Telemetry closure leaves protocol work running and later results cannot change the summary.

A confirmed pre-invocation failure has both points `not_reached`. If still pending at closure, mark invocation `not_reached` only when known unreached, and use `not_exposed` when invocation or its timing is unobservable. Use `not_applicable` if the library-stage distinction does not exist. The observation-timeout result always uses `returned=not_exposed`. A known success without both source points is an unsupported path.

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

Use [`observe_delivery`](tools/cl_lifecycle.py#L105) and [`bind_attempt`](tools/cl_lifecycle.py#L125). Each actual complete delivery gets a fresh stable receipt token and its context. Deduplicate first-receipt rows by `(object_kind, full topic, gossip_id)` within [retention](#bounded-state-loss-and-evidence). Distinct keys stay distinct even with equal slot/root. Without a stable message key, emit per actual delivery and declare the dedup gap. Suppress a duplicate when actual evidence identifies it, including after tracking loss.

Capture and try to enqueue an observable first receipt before application validation starts. Allocate the token before the enqueue attempt. Use source `gossip|rpc|api|self|replay`; mark replay deliveries as replay.

Every representable processing attempt carries its actual delivery's token and context, including when deduplication suppresses that delivery's receipt row or export loses it. Preserve such unresolved references without inferring their cause. A retry of the same delivery keeps its token and original context, adds its own admission and fresh attempt ID, and adds no receipt. Keep disjoint intervals separate. The required receipt reference has no missing marker or placeholder.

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

## Bounded state, loss and evidence

- Track at most 4,096 receipt keys and 4,096 pending summaries per process. Optional [stage correlations](CL_READINESS.md#async-ownership-ordering-and-bounded-state) share the pending budget. Publish telemetry limits independently of protocol limits.
- Retire receipt keys after 64 observed slots. A receipt after normal expiry is first in its new window. Count early eviction as coverage loss and keep known duplicates out of first-receipt counts.
- Apply [exporter health and shutdown rules](EXPORTER_HEALTH.md#additive-cl-family-applicability). Account for pre-record loss (including contention or lost dedup/summary state), abandoned constructed records and correlation-detail loss at their respective boundaries. Equivalent metrics may be mapped. Flush captured summaries within the exporter shutdown deadline and count known losses.
- Report uptime, sequence gaps, health and unresolved context/receipt joins together. A sequence gap alone establishes no loss cause.

### Offline record validation

Apply shape and wire checks before joining. These invariants concern recorded facts, regardless of arrival order.

1. Require source process identity on all captured points and local refs. Check occurrence against its source point. Require nondecreasing monotonic order across observed publication points and across admission, decode, validation and terminal for an attempt. All snapshot points are at or before terminal. Wall-time order is unrestricted.
2. Deduplicate identical exports by process/sequence and flag conflicting records. Require distinct lifecycle IDs in each process and event type and unchanged data for each context key. With context present, check kind and the declared receipt source or publication role where applicable.
3. Use [`check_partial_identity`](tools/cl_lifecycle.py#L208) to compare known claims on shared causal refs and same-process/context message keys even without their receipt or context rows. Across different contexts, qualify by compatible network and message-ID evidence or an actual shared causal reference. Unknown fields supply no conflicting claim.
4. With a resolved receipt, check mono ordering to observed processing boundaries. Apply the [native stage link rules](CL_READINESS.md#offline-stage-links) for optional refs, retaining unresolved IDs and missing markers. Preserve conflicts through [storage and queries](INGESTION.md#cl-object-family-addition).

[Fixture validators](REGISTRY.md#static-and-round-trip-checks) check selected invariants. Receipt enqueue ordering, real expiry opportunities, complete coverage and bounded nonblocking capture require [source and canary evidence](CL_IMPLEMENTATION.md#acceptance).

### Timing analysis

| Quantity | Calculation and scope |
| --- | --- |
| Publication offset | `handoff.unix_ns - nominal_slot_start`. Includes scheduling/waiting and production. Construction, VC signing and builder/API transfer require separate correlated instrumentation. |
| Dissemination interval | `remote.received.unix_ns - origin.handoff.unix_ns`. Includes sender encoding/queueing and any receiver work before its declared boundary. This whole-object interval gives neither wire one-way latency nor relay causality. |
| Initial attempt queue wait | `decode_started.mono_ns - admitted.mono_ns` for an attempt that decodes, otherwise validation start minus that attempt's admission for predecoded/resumed work. |
| Subsequent queue/handoff | `validation_started.mono_ns - decode_finished.mono_ns` when both points exist. Active decode and validation durations use their own start/finish. |

For network-only cohorts use gossip and, separately, identified RPC/repair. Exclude API/self/replay. Cross-node UTC comparisons require offset/error/sync evidence for both hosts. Report combined uncertainty and origin ambiguity, treat absent clock quality as unknown and exclude unsynchronized/ambiguous measurements from precise claims. Preserve negative intervals. A receiver can observe before the publisher's asynchronous return.
