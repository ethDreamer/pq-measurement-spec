# Implementing CL measurements

Use [CL.md](CL.md) for receipt, processing and publication rules, [CL_READINESS.md](CL_READINESS.md) for native stages, and [cl.schema.json](cl.schema.json) for field requirements.

## Before coding

- [ ] Map each object kind (block and envelope) and each supported ingress path (gossip, RPC, API, self or replay). Record source revision, file/function, owning process, trigger and branches for each hook in the context descriptions. Mark unsupported paths explicitly. Record whether receipt follows decompression, deduplication or a validation queue.
- [ ] Identify where each wall/monotonic pair is captured in the owning process. Follow the original message and receipt through async queues, deferred work and retries. Capture and try to enqueue the receipt before application validation starts. Give each real retry its own attempt and admission point.
- [ ] Trace a complete signed object through handoff, caller queues/encoding, actual library invocation and actual result. Check which outcomes can really be distinguished. Map import commit (including optimistic paths and partial mutation on error), the DA resolver (including data-last and any EL/import gate), and the logical EL response before statuses collapse. Identify hidden EL retries and the branches exposing success, error, cancellation and timeout.
- [ ] Identify the owners and bounds of correlation state, summaries and export queues. Keep exporter work off the protocol path. Map fixed-label health counters to pre-record loss, constructed-record drops and export calls. Verify acknowledgement, partial success and retry accounting using the existing [exporter tests](EXPORTER_HEALTH.md#compatibility-and-conformance).

## When a point or path is unavailable

Apply the marker only where the schema allows it.

| Case | Record or declare |
| --- | --- |
| A predecoded retry or zero-copy path has no separate decode operation | Use `not_applicable`. If decoding occurs elsewhere and its timing is unavailable, use `not_exposed`. |
| A boundary has yet to occur when the attempt closes | Use `not_reached` where allowed. An independent later native result can still be recorded. |
| A required boundary or outcome cannot be observed | Omit the unsupported event/path and describe the gap. Keep other supported events and attempts for the same object. For example, receipt needs a real paired source point and accepted processing needs real validation start/finish and decoded identity. Use zero only for an observed zero. A missing receipt row can leave an attempt linked to the genuine delivery token; the required receipt reference does not accept a placeholder. |
| A dependency parks work, or a publication result is pending | Use `deferred` for a known pending processing disposition. A publication result still unknown at telemetry timeout is `not_observed/timeout`. Record definite failure, ignore or cancellation only when observed. |
| DA makes a real no-blobs availability decision, or finalized sync bypasses DA | Emit the real resolver result when it runs. For a bypass, declare the path and emit no DA result. |
| A valid stage lacks a causal reference | Keep the stage. Use `not_exposed` for an unavailable reference and `not_applicable` when the work has no such owner. Count loss of tracked references separately from record drops. An intentionally unsupported hook is a coverage gap. |

Scope each hook status to the boundary described. A stage record needs the corresponding exposed hook. Describe initial-only or success-only coverage and the uninstrumented paths. Context has no structured per-retry flag. A gossip-only claim can leave RPC/replay unsupported, while missing gossip retries leave that processing lifecycle incomplete.

## Acceptance

Use controllable clocks, queues and task barriers around the production hooks. Assert the source clock pair and IDs immediately at capture, then check the emitted and persisted records. Exercise both object kinds and each claimed source path. Check the consensus behavior with collection on and off.

| Drive the client through | Check at the source and receiver |
| --- | --- |
| Unknown parent, real retry, invalid input, decoder return with error, and full validation queue | Hold validation start behind a barrier. Check receipt capture and the enqueue attempt before releasing it. Preserve the failed decode's finish and measured invalid validation interval. Queue rejection before validation records admission and unreached work. Retry retains receipt/context, uses a fresh attempt and admission, and an old task cannot close it. |
| Cancel actual work, then separately advance a still-running summary past retention | Actual cancellation/operation timeout is observable at its owner. Advance telemetry expiry without aborting the operation. Release late native work and verify a separate stage with the original causal refs if available, with no additional summary or fake retry. Delay DA past two slots, exercise both DA arrival orders, optimistic import and import failure, and drive each EL status with distinct requests. Include local and cached work. |
| Delay library return, saturate/disconnect export, then replay and reorder delivery | Queue success does not complete a publication. Capture keeps progressing with bounded state. Check receipt independent of abandonment, timestamps across retries, known observation/drop counters and bounded context resolution. Keep unresolved IDs visible until resolved or reported at cutoff. Restart the exporter, inject a conflicting retry and verify the clock pair across a wall step. Use the existing exporter scenarios for actual transport and acknowledgement checks. |

In a canary, match real originating blocks and envelopes from each claimed client to other receivers by root and gossip ID. Exercise API/self/RPC/republication where applicable, duplicate delivery, encode failure and no peers. Report clock uncertainty, missing coverage and collection-off/on overhead. A full 40-epoch rotation is a useful PQ control window; extend it until each client has real originating examples.

Run `python tools/validate.py` or `python tools/validate_cl_lifecycle.py` for the [connected fixture records](cl.lifecycle.json). They check record semantics, OTLP round trips and joins, including unknown references that later resolve. Source-hook completeness, nonblocking operation, clock placement and deployed storage need client-side evidence. Use actual persisted rows and the [collector acceptance checks](INGESTION.md#cl-object-family-addition) before claiming coverage.
