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
