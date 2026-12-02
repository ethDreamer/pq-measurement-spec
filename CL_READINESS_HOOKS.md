# Readiness hook implementation notes

These notes explain feasibility; the portable contract is [CL_READINESS.md](CL_READINESS.md). Source review is not a claim that any listed client already emits the new event. Exact branch revisions and runtime deployments must be recorded by implementers.

## Lighthouse reference mapping

Reviewed local CL implementation `054d78c53a87723d33c6b671dae1685ded22fa7d`, based on `sigp/lighthouse:pq-devnet-1` at `b261e788979b63fad925b7e3bea42021945dd999`. Paths below refer to that tree. The stage extension is not implemented there.

| Required observation | Candidate native boundary | Implementation consequence |
| --- | --- | --- |
| Raw EL result | `beacon_node/beacon_chain/src/execution_payload.rs::notify_new_payload`, immediately after the logical execution-layer response, before `PayloadStatus` is collapsed into `PayloadVerificationStatus` | SYNCING and ACCEPTED currently become Optimistic; invalid becomes an error. Capturing only the outer success return loses distinctions. Associate the result with the actual envelope/hash, not an arbitrary block sharing a parent. |
| PQ async execution | `payload_envelope_verification/pq.rs::execute_pq_envelope` | A timestamp cache is populated after the execution helper returns. Use a fresh paired source-clock capture at the actual result instead of reading the cache later. Preserve errors before the `?` return. |
| DA resolver decision | `beacon_chain.rs::process_payload_envelope_availability`, branch `PayloadAvailability::Available`, and the pending cache's prerequisite decisions | This function runs after envelope insertion **and** verified data-column arrival, including RPC/engine-fetched columns. Cover both orderings. Current cache consumes an executed envelope, so its decision can be EL-gated: label that actual boundary. Independent pre-EL DA timing would need a distinct existing prerequisite hook, not backdating this result. |
| Envelope import | `payload_envelope_verification/import.rs::import_execution_payload_envelope`, after fork-choice/store commit and release of the critical import lock | The function explicitly declares import after the DB and fork choice know the envelope. A fork-choice update before a failed DB write is not successful import. Capture a small timing value at the transition; exporter work must occur outside locks. |
| Beacon block import | Native successful block fork-choice/store import return, verified against the block import implementation | Do not use the SSE head callback or payload import to infer block import. Check optimistic paths, partial failures and repeated imports before claiming exact coverage. |
| Deferred/late work | Existing pending payload/data handles and actual tasks | Gossip summaries can already be terminal. Carry cheap optional receipt/attempt references; emit a stage result directly without keeping the old processing attempt open or inventing a retry. |

At this revision `common/pq_measurement/src/cl.rs::readiness` emits missing placeholders. `network_beacon_processor/gossip_methods.rs::cl_envelope_result` records gossip validation separately. The stage implementation should preserve that separation. Existing import/availability SSE emissions are adjacent in `import_envelope_update_metrics_and_events`, with a source comment noting incomplete DA-resolution SSE coverage; those callback timestamps cannot supply independent native readiness.

## Cross-client review checklist

The earlier source audit identified different availability definitions: Lodestar emits availability near the start of payload import; Ethlambda emits it next to import; Nimbus PQ paths have omitted SSE emissions; Silver has no equivalent availability SSE. Those observations motivate native hooks rather than prescribing equivalent SSE names.

Each implementer should supply a short mapping for both object kinds and each supported ingress source:

- Where is the import transaction considered committed/visible? Is optimistic import permitted? Which failure paths return after partial state mutation?
- Where are envelope CL checks and required local data checks actually satisfied? Can columns arriving later trigger the result? Is this decision gated by EL, import or another queue?
- Where is the actual logical newPayload response visible before status collapsing? Are repeated requests or multiple configured EL endpoints hidden behind the wrapper?
- Which task/cache owns the source object and original receipt reference? If shared work has multiple causes, how is ambiguity retained without guessing?
- Does a stage finish after the old gossip attempt closes or after two slots? Can the source result be emitted directly without a new long-lived telemetry map?
- Which paths are uninstrumented, inapplicable, or already complete from cache? Are their unknowns visible rather than reported as immediate success?

A combined post-EL availability hook is a useful declared total-readiness observation. It does not certify independent DA time. Actual attester selection and canonical head changes remain separate outcomes; the new events do not prove either occurred.

## Receiver/storage changes

Xatu PR #1004 supports the original four CL events and their snapshot fields. It does **not** automatically support `eth.cl.object_stage`. Add exact converter/validator dispatch, protobuf/routing, storage/query fields and allowlist coverage before enabling the revised `cl` selector. Reuse existing stage clocks, UInt64-safe object identity and canonical-record preservation; no legacy timestamp migration or PQ schema change is required by this addition.

Query and reconciliation must allow a stage after processing terminal, unresolved optional references and context arrival after the stage. Preserve separate actual EL results. Do not apply the processing two-slot deadline to this event or reject it as a duplicate receipt. Existing processing readiness fields stay backward compatible.
