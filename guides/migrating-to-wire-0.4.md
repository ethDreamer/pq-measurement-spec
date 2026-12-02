# Wire 0.4: duty targets and abandonment cutoffs

**Event wire `eth.telemetry/0.4` · registry package 0.9.0**

The former `late` flag compared publication with a nominal target using zero tolerance. A proposer starting at slot start, or an aggregator starting publication at its scheduled time, normally publishes after that instant. The flag therefore conflated normal overhead with missing a useful deadline.

## Exact changes

| Record | 0.3 | 0.4 |
| --- | --- | --- |
| `pq.duty_scheduled`, committee | `broadcast_unix_ns` | Required `scheduled_publish_unix_ns`, with the same nominal target value. |
| `pq.duty_scheduled`, proposal | `proposal_unix_ns` | Required `scheduled_publish_unix_ns`, with the same nominal target value. |
| `pq.duty_completed` | Required boolean `late` | Removed and rejected. |
| `pq.duty_completed`, `missed_deadline` | No explicit cutoff required | Required `deadline_unix_ns`, the actual cutoff that caused abandonment, and `reason=deadline`. No `published_at` or `publication`. |
| Other completion outcomes | No explicit cutoff | `deadline_unix_ns` is forbidden. |

All UTC scalar times remain exact decimal nanosecond strings. Committee `collection_unix_ns` remains separate. `known`, duty identity/revision, `terminal` and successful `published_at` retain their existing definitions. Publication remains the actual libp2p invocation for a call with an accepted result, not an application enqueue or a scheduled timestamp. This does not change protocol schedules, gossip deadlines or client duty behavior.

Use `missed_deadline` only when the client actually abandons work because its cutoff is reached. Do not infer it from successful publication after a target. Capture the policy's cutoff at the abandonment hook; do not invent one from the nominal target, terminal time or a tolerance. For a monotonic scheduler, retain the UTC mapping from its scheduling anchor. A cutoff is not a universal protocol validity deadline. Client-specific cutoff policies must be documented with the deployment/hook mapping so unlike policies are not pooled as equivalent failures.

## Analysis

For a successfully published duty, join its schedule on `(duty.process_id, duty.id, revision)` and check kind/slot consistency. Compute using signed integer arithmetic:

```text
publication_delay_ns = published_at.unix_ns - scheduled_publish_unix_ns
```

A publication exactly at the target has offset zero. Keep negative offsets, including those attributable to early publication or clock differences. An absent/conflicting schedule leaves the offset unknown. This is target-relative delay, not construction duration. Different owner/publisher hosts require clock-quality information; do not subtract monotonic clocks across processes. Publish the distribution and apply any “too late” thresholds as a common, explicit analysis policy. There is no hidden per-client tolerance or new derived field on the wire.

## Versioning and rollout

The complete last 0.3 contract is preserved at [2649567d3817d7887bf25b40ce65560127e75856](https://github.com/ethDreamer/pq-measurement-spec/tree/2649567d3817d7887bf25b40ce65560127e75856). The current schemas/reference mapper validate 0.4 only. A production receiver supporting both versions must dispatch by **event name and declared schema version** to their respective validators; accepting either version against the same strict schema is insufficient.

1. Deploy receiver, storage and query support for both 0.3 and 0.4 before upgrading producers. Retain old fields for history; new fields in a shared table must be nullable for old records. Unsupported-event ACKs do not prove successful storage.
2. Upgrade clients to emit 0.4 and the new duty fields. Use 0.4 consistently for the process's PQ, CL and traffic-context events and reannounce each selected family's context. Upgrade/restart with a new process UUID rather than switching versions midway through a duty revision; a restart does not manufacture terminal events for old unfinished duties.
3. Verify real schedule/completion joins, exact signed offsets and abandoned-duty cutoffs through storage. Keep unknowns and separate version/implementation coverage in analysis.
4. Retain 0.3 ingestion until the deployment has no old producers and the agreed retry/backlog period has elapsed. Historical 0.3 records keep their declared version permanently.

Do not relabel 0.3 data as 0.4. Analysis can normalize the two old schedule fields into the new concept because the target values mean the same thing. Historical `late` remains only the old comparison result; it is not evidence of abandonment. A historical missed-deadline outcome without an exposed cutoff has an unknown cutoff, not a reconstructed one.

The shared event wire bump applies to `schemas/pq.schema.json`, `schemas/envelope.schema.json`, `schemas/cl.schema.json` and `schemas/bandwidth.schema.json`. CL and traffic-context payload meanings are otherwise unchanged. OTel bandwidth **metrics** remain unchanged: they use their existing resource identities, metric names/attributes, units, cumulative temporality and start/end timestamps. They do not acquire log-only event sequence, context ID or schema-version attributes. External infrastructure profiles are not defined by this repository; their collectors/receivers must coordinate any shared-envelope upgrade separately rather than assuming their payload schema changed.

## Implementer checklist

- Remove `pq.late`; rename the two duty scheduling attributes to `pq.scheduled_publish_unix_ns`.
- Expose `pq.deadline_unix_ns` only for real abandoned duties with `outcome=missed_deadline` and `reason=deadline`.
- Preserve actual publication and collection hooks; do not move timestamps or add arbitrary tolerance to make delays look smaller.
- Update exact-version routing, fixtures and generated registry mappings. Receivers must retain missing versus zero and nanosecond precision.
- Run the current schema/OTLP/conformance/Weaver checks. Passing fixture checks does not certify live hook placement, clock accuracy or ingestion deployment.
