# Migrating to wire 0.6

Deploy receiver support before producer rollout. Dispatch by exact event name and wire version. Validate 0.5 with the [pinned 0.5 contract](https://github.com/ethDreamer/pq-measurement-spec/tree/d1dad191fcf5c50bc1eddf3e9942eafc94163f1f) and 0.6 with these schemas. The current reference mapper targets 0.6. Keep raw source evidence, process identity, original version and source occurrence across normalization and retry deduplication.

| Wire 0.5 evidence | Wire 0.6 binding and mixed-version analysis |
| --- | --- |
| PQ `{topic, gossip_id}` | Project it for queries as `{topic, transport:"gossipsub", gossip_message_id}`. Resolve the old context's `gossip_id_algorithm` to the same exact rule before joining versions. Old pre-creation absence stays missing. |
| PQ `gossip_id_algorithm` and receipt/publication hooks | Use `aggregate_transports` with per-transport identity rule, receipt, incomplete-receive and publication declarations. A legacy API result supplies only the semantics documented for that exact hook. |
| PQ origin result and timing | Keep native invocation and API result. Wire 0.6 independently captures `origin_dispatch` when observed. A legacy accepted return cannot supply a peer-queue timestamp. |
| PQ receipt and processing | Preserve the native complete-application boundary and original receipt/attempt IDs. Wire 0.6 adds a Waggle readiness point on complete and terminal-incomplete outcomes and optional sampled indexed progress. A legacy absent receipt still leaves incomplete versus unknown unresolved. |
| CL and optional bandwidth events | CL payload shapes and existing bandwidth fields/metrics carry forward. The optional Waggle context capability and Sum names are added in 0.6. Event envelopes identify the producing version. |

Verify both wire versions through receiver routes and storage. Store the typed aggregate identity, per-transport context and incomplete receive record with full evidence. Exercise a same-rule mixed-version GossipSub join, a distinct Waggle join, an incompatible-rule rejection, and out-of-order receipt context and retry references. Upgrade emitters across their selected families, announce contexts, and retain both receiver versions through backlog and retry intervals.

Registry 0.13.0 adds optional selected-protocol metrics, a `protocol_io` context field and `eth.cl.traffic_object_bytes` under wire 0.6. A new receiver still accepts earlier 0.6 messages. Strict readers of the earlier registry can reject the extended context or discard the new event and metric names. Upgrade exact-name routing, validation, storage and query support before enabling the new fields or signals.

Registry 0.14.0 adds the opt-in [PTC vote kind](../spec/cl-ptc.md) to existing CL context, publication and receipt event names. Existing selectors retain their records. Upgrade strict nested-schema validators, converters and storage for the new kind before activating `cl-ptc`.

For the earlier transition, see the [wire 0.5 migration guide](migrating-to-wire-0.5.md).

Registry 0.15.0 adds optional [individual attestation timing and effective subnet history](../spec/cl-attestation.md) under wire 0.6. Update converters and strict validators for the new object kind, attestation context fields and `eth.cl.attestation_subscription` before enabling `cl-attestation`. Existing selectors preserve their previous scope.

## Registry 0.16.0

Registry 0.16.0 defines [explicit vote slot lists](../spec/cl.md#vote-slot-sampling) within wire 0.6. Deploy support for both current context fields before upgrading emitters. Keep the original policy and context ID on disk. Store the instrumentation revision and map it through deployment metadata to the applicable registry before interpreting a policy. Exact event names and the envelope version remain the same across these registry revisions.

| Resolved context | Interpretation |
| --- | --- |
| PTC with `ptc_sampling` | Use the declared epoch length and slot list. |
| PTC from 0.14.0 or 0.15.0 without `ptc_sampling` | Every vote slot was in scope. Resolve the epoch length from the pinned chain configuration if needed. The current ingestion schema accepts this historical shape. A current emitter's context must include `ptc_sampling` even with the default. |
| Attestation with `attestation_sampling.slot_positions` | Use the declared epoch length and slot list. |
| Attestation from 0.15.0 with `attestation_sampling.slots_sampled` and `seed` | Use the original rotating policy with the [pinned 0.15.0 specification and validator](https://github.com/ethDreamer/pq-measurement-spec/tree/307f025eecadb1a89dd9e0cfb0ba2efb0242b904). Preserve the structured policy and its selection semantics in historical analysis. The current CL schema accepts only the explicit-list attestation context. |

The release pin distinguishes a legacy all-slot PTC context from a current emitter missing its required declaration. If the pin or context cannot be resolved, leave sampling coverage unknown where it cannot be established. Strict 0.15.0 readers can reject the new PTC attribute or the changed attestation policy shape. Verify both shapes for each profile through the receiver, storage and analysis before producer rollout. Deploy matching per-profile lists to every compared endpoint and confirm the effective context declarations before interpreting receipt fractions. Use the appropriate policy per endpoint during mixed-revision collection.

## Registry 0.17.0

[WAP diagnostics](../spec/wap.md) are opt-in within wire 0.6. Existing `pq` configurations emit the original records. Before adding `wap`, upgrade receivers for the new optional PQ attributes (including suppression readiness on processing summaries) and `pq.wap_service`. Registry 0.16.0 receivers can reject extended records.

## Registry 0.18.0

[Covering-proof acceleration](../spec/wap.md#covering-proof-acceleration) adds optional `pq.wap.acceleration` context capability and `pq.wap_acceleration` on both Waggle receive outcomes under wire 0.6. Upgrade strict schema validators, converters and storage before producers enable capture. Earlier 0.6 records remain valid. An earlier context establishes no acceleration coverage. Baseline controls that observe eligibility declare the capability and carry the attachment when eligible.


## Registry 0.19.0

The [Orbit profile](../spec/orbit.md) adds five independently selectable events under wire 0.6. Existing profile event schemas and selector behavior are preserved. Older exact-name receivers do not recognize Orbit names. Deploy the new [ingestion routes](ingestion.md#orbit-proposer-and-verifier-profile) and verify a persisted duty and verification sequence before enabling `orbit` or `cl,orbit`. Clients can leave the new selector disabled during a mixed-revision rollout.
