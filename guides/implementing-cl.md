# Implementing CL measurements

Apply [lifecycle capture rules](../spec/cl.md), [native stage rules](../spec/cl-stages.md) and the [record schema](../schemas/cl.schema.json) together.

## Before coding

- [ ] Map each kind and ingress (gossip, RPC, API, self, replay). In context document the revision, file/function, process owner, trigger, branches and unsupported paths. Identify preprocessing before receipt, source clock, first-observation ownership and deferral/retry coverage.
- [ ] Trace signed publication across handoff, caller queues/encoding, invocation and result, including ambiguous API returns. Map import commit including optimistic/partial mutations, both DA arrival orders and any gate, and the logical EL response before statuses collapse. Identify hidden EL retries and actual outcomes.
- [ ] Identify state/queue owners and bounds. Map fixed-label health to pre-record loss, correlation loss, constructed drops and export calls. Exercise [exporter acknowledgements, partial success and retries](../spec/exporter-health.md#compatibility-and-conformance).

## When a point or path is unavailable

Apply the [missing observation rules](../spec/cl.md#object-and-message-identity). Scope hook coverage to the real path. Describe initial-only or success-only capture and any omitted retries in the description, since context has no structured per-retry flag. A gossip-only claim can leave RPC/replay unsupported. Missing gossip retries still leave gossip lifecycle coverage incomplete.

## Native readiness hooks

- Capture the envelope's logical `newPayload` result before the client normalizes statuses or propagates errors. Bind it to the actual envelope/hash. A later timestamp cache read cannot supply the source result.
- Cover envelope-first and data-first DA resolution, including verified data acquired through RPC/engine paths where applicable. Trace prerequisite gates and declare the actual decision if EL or import already had to complete.
- Verify fork-choice/store commit and visibility on optimistic and partially failing imports. Capture a small timing value at the actual transition and keep exporter work outside the critical lock.
- Carry optional causal references in existing work across deferral. Preserve the separate gossip disposition, independent native outcomes and coverage gaps. SSE head and payload callbacks have their own boundaries and cannot substitute for native import or availability.

Use the [CL native stages specification](../spec/cl-stages.md#native-boundaries-and-applicability) and its [collector requirements](ingestion.md#native-cl-stage-results).

## Acceptance

Use controlled clocks, queues and barriers around production hooks. Assert paired source clocks and IDs at capture and in persisted records. Cover both kinds and each claimed path. Compare consensus behavior and overhead with collection off/on, including collector outage.

| Drive | Verify |
| --- | --- |
| Unknown parent then real retry, malformed input, invalid validation, full queue | Verify receipt capture, actual queue submission and refusal, and the [processing order](../spec/cl.md#receipt-and-processing-lifecycle) on each path. Exercise preflight rejection, serialized acceptance checks, failed decode and validation before dependency-store retention or discard. Real retries and processed duplicates share the first observation's token and context and keep their own queue evidence. A discarded duplicate adds no attempt. Exercise expiry, recovery under steady arrivals and repeated loss at capacity. |
| Actual cancellation/operation timeout, telemetry expiry, late stages | Advance expiry without aborting work. Release late work and verify original causal refs if known, one independent stage and no extra summary. Exercise data-last and envelope-last DA, DA beyond two slots, optimistic import, import/DA invalid input and operational errors, each EL status on distinct requests, local work and cache replay. |
| Slow library result, full/disconnected export, retries, reordering, restart and clock step | Queue success leaves publication open. Distinguish definite early failure from queued-at-expiry and keep late completion separate. Capture stays bounded despite export pressure. Verify independent receipt, original timestamps/IDs, counters, conflicting retry detection, bounded context resolution and unresolved IDs through cutoff. Check actual transport and acknowledgements with the exporter tests. |

In a canary, match real originating blocks and envelopes across clients by compatible ID and root. Exercise API/self/RPC/republication as applicable, duplicate delivery, encode failure and no peers. Check whether a normal return can hide suppression. Report clock uncertainty, missing coverage and overhead. A full 40-epoch rotation is a useful PQ control window. Extend it until each client has real originating examples.

Run [fixture checks](tooling.md#static-and-round-trip-checks) for record semantics, OTLP round trips and joins. Use [persisted collector checks](ingestion.md#cl-object-ingestion) and runtime evidence for hook coverage, timing placement, bounded nonblocking capture and deployed storage.

For the separate [PTC timing profile](../spec/cl-ptc.md), drive one signed vote from a configured VC through the beacon node's actual network handoff and remote complete-vote delivery. Verify the declared decode/zero-copy and queue placement: a worker-side receipt includes preceding queue wait, and an earlier carried timestamp must come from a real delivery hook. Check an unknown-provenance API submission, library duplicate refusal, an alternate signature or vote content, and repeated copies across the dedup horizon. Compare both signed root and native message ID at the hooks, exercise root-only matching and alternate native topics across protocol contexts, and test a full receipt pool and exporter with baseline CL also enabled.

For both [vote slot options](../spec/cl.md#vote-slot-sampling), exercise omitted flags, matching lists in different orders, distinct and overlapping lists, and startup errors. Verify publication and receipt on selected vote slots only, including late delivery in an unselected receiver slot after an epoch boundary. Confirm that emitters declare the same effective lists and epoch length on compared paths. Test against a receiver upgraded for the explicit-list contexts.

## Individual attestation canary

For [`cl-attestation`](../spec/cl-attestation.md), verify a sampled duty from the actual beacon-node handoff through the earliest complete remote delivery before any aggregator-only filter. Confirm exact native route and identity, distinct transport and signed keys, late arrival in an unsampled receiver slot, and receipt with the same signed object on two routes. Inspect real effective membership at the transport owner. Exercise failed and repeated subscription requests, initial and epoch snapshots, a dropped change followed by recovery, restart and simultaneous old/new fork topics. Confirm that missing coverage stays unknown, and size the separate receipt pool and exporter using measured peak sampled-slot rates.
