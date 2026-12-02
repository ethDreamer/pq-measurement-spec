# Implementing CL measurements

Apply [lifecycle capture rules](../spec/cl.md), [native stage rules](../spec/cl-readiness.md) and the [record schema](../schemas/cl.schema.json) together.

## Before coding

- [ ] Map each kind and ingress (gossip, RPC, API, self, replay). In context document the revision, file/function, process owner, trigger, branches and unsupported paths. Identify preprocessing before receipt, source clock, first-observation ownership and deferral/retry coverage.
- [ ] Trace signed publication across handoff, caller queues/encoding, invocation and result. Map import commit including optimistic/partial mutations, both DA arrival orders and any gate, and the logical EL response before statuses collapse. Identify hidden EL retries and actual outcomes.
- [ ] Identify state/queue owners and bounds. Map fixed-label health to pre-record loss, correlation loss, constructed drops and export calls. Exercise [exporter acknowledgements, partial success and retries](../spec/exporter-health.md#compatibility-and-conformance).

## When a point or path is unavailable

Apply the [missing observation rules](../spec/cl.md#object-and-message-identity). Scope hook coverage to the real path. Describe initial-only or success-only capture and any omitted retries in the description, since context has no structured per-retry flag. A gossip-only claim can leave RPC/replay unsupported. Missing gossip retries still leave gossip lifecycle coverage incomplete.

## Acceptance

Use controlled clocks, queues and barriers around production hooks. Assert paired source clocks and IDs at capture and in persisted records. Cover both kinds and each claimed path. Compare consensus behavior and overhead with collection off/on, including collector outage.

| Drive | Verify |
| --- | --- |
| Unknown parent then real retry, malformed input, invalid validation, full queue | Hold validation start and verify receipt capture and enqueue attempt first. Keep failed decode finish and invalid validation duration. Queue rejection preserves admission and unreached work. A retry and a processed duplicate share the first observation's token and context. Each attempt has its own admission. A discarded duplicate adds no attempt. Exercise expiry, recovery under steady arrivals and repeated loss at capacity. |
| Actual cancellation/operation timeout, telemetry expiry, late stages | Advance expiry without aborting work. Release late work and verify original causal refs if known, one independent stage and no extra summary. Exercise data-last and envelope-last DA, DA beyond two slots, optimistic/failed import, each EL status on distinct requests, local work and cache replay. |
| Slow library result, full/disconnected export, retries, reordering, restart and clock step | Queue success leaves publication open. Distinguish definite early failure from queued-at-expiry and keep late completion separate. Capture stays bounded despite export pressure. Verify independent receipt, original timestamps/IDs, counters, conflicting retry detection, bounded context resolution and unresolved IDs through cutoff. Check actual transport and acknowledgements with the exporter tests. |

In a canary, match real originating blocks and envelopes across clients by compatible ID and root. Exercise API/self/RPC/republication as applicable, duplicate delivery, encode failure and no peers. Report clock uncertainty, missing coverage and overhead. A full 40-epoch rotation is a useful PQ control window. Extend it until each client has real originating examples.

Run [fixture checks](tooling.md#static-and-round-trip-checks) for record semantics, OTLP round trips and joins. Use [persisted collector checks](ingestion.md#cl-object-family-addition) and runtime evidence for hook coverage, timing placement, bounded nonblocking capture and deployed storage.
