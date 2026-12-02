# Readiness hook implementation notes

These notes explain feasibility; the portable contract is [CL_READINESS.md](../spec/cl-readiness.md). Source review is not a claim that any listed client already emits the new event. Exact branch revisions and runtime deployments must be recorded by implementers.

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

Earlier source reviews found different availability SSE boundaries across clients, from the start of import to an adjacent notification, and some paths with no equivalent SSE. Use the [implementation checklist](implementing-cl.md) to map native source paths and outcomes for the revision under review.

## Receiver/storage changes

See the [native-stage collector contract](ingestion.md#native-cl-stage-results).
