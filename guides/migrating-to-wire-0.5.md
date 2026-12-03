# Migrating to wire 0.5

Use exact event name and schema version for dispatch. The [0.4 contract and earlier history](https://github.com/ethDreamer/pq-measurement-spec/blob/2e1e2be6d7f1afe32c5259a969d5e5c791d57f9f/guides/migrating-to-wire-0.4.md) remain pinned. Keep original version, source occurrence and raw evidence. The current reference mapper accepts 0.5.

| 0.4 evidence | 0.5 binding and mixed-version analysis |
| --- | --- |
| CL processing `admitted`, PQ aggregate `queued` | CL names its submission point `submitted`. Interpret PQ's old point from its hook declaration. A before-send stamp is a submission proxy even if it was retained only for admission. Record known queue disposition in `admission`; do not manufacture an acceptance time. |
| PQ `validation_outcome`, `terminal_stage`, shared `reason` | Use `outcome` and `decision_stage` for application processing, `pool_outcome` and `pool_reason` for downstream resolution. Old ambiguity remains unknown. Keep genuine receipt refs even if unresolved, separate from the new unavailable identity marker. |
| CL `object_published`, PQ `aggregate_published` | Rename to `object_publication` and `aggregate_publication`. PQ `requested` becomes `invoked`. `result` separates local and network dispositions from `closed`. Old PQ unknown outcomes do not establish expiry, and its invocation cohort excludes pre-call failures. |
| CL `terminal`, `expired/timeout` or `not_observed/timeout` | Preserve actual closure and label it observation expiry where supported by the old contract. New summary occurrence is `closed.at`, which can differ from old PQ publication return occurrence. Query by the measured source points with a closure buffer. |
| CL processing readiness snapshots | Native results carry their own timing and optional refs. Compare historical snapshot points only to equivalent milestones once. Preserve DA gates, sparse known gaps and unresolved exact links. |
| Duties, proofs, validation batches, traffic context | Payload shapes remain the same. The wire version changes. Log health dashboards must account for [failure projection](../spec/common.md#failure-attribute) changes. Bandwidth metrics keep their names, units and temporality. |

Deploy receivers with both version-specific validators, event routes, typed storage and query projections before upgrading producers. Test exact ns, unresolved/unavailable refs, loss counters and real persisted rows. Upgrade emitters consistently across selected families, restart with a new process UUID and announce contexts. Keep old readers through the retry/backlog period. Observation bounds and protocol scheduling stay with their existing paths.
