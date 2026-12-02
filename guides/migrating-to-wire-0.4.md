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

Apply the [PQ duty rules](../spec/pq.md#duty-events) for source boundaries, cutoff capture and target-offset analysis. Keep committee `collection_unix_ns` separate and retain exact decimal nanosecond values. This migration changes the recorded fields and preserves protocol schedules, gossip deadlines and client duty behavior.

## Versioning and rollout

The complete last 0.3 contract is preserved at [2649567d3817d7887bf25b40ce65560127e75856](https://github.com/ethDreamer/pq-measurement-spec/tree/2649567d3817d7887bf25b40ce65560127e75856). The current schemas/reference mapper validate 0.4 only. A production receiver supporting both versions must dispatch by **event name and declared schema version** to their respective validators; accepting either version against the same strict schema is insufficient.

1. Deploy receiver, storage and query support for both 0.3 and 0.4 before upgrading producers. Retain old fields for history; new fields in a shared table must be nullable for old records. Unsupported-event ACKs do not prove successful storage.
2. Upgrade clients to emit 0.4 and the new duty fields. Use 0.4 consistently for the process's PQ, CL and traffic-context events and reannounce each selected family's context. Upgrade/restart with a new process UUID rather than switching versions midway through a duty revision; a restart does not manufacture terminal events for old unfinished duties.
3. Verify real schedule/completion joins, exact signed offsets and abandoned-duty cutoffs through storage. Keep absent deadlines absent or NULL, and report coverage by wire version and implementation.
4. Retain 0.3 ingestion until the deployment has no old producers and the agreed retry/backlog period has elapsed. Historical 0.3 records keep their declared version permanently.

Do not relabel 0.3 data as 0.4. Analysis can normalize the two old schedule fields into the new concept because the target values mean the same thing. Historical `late` remains only the old comparison result; it is not evidence of abandonment. A historical missed-deadline outcome without an exposed cutoff has an unknown cutoff, not a reconstructed one.

The shared event wire bump applies to `schemas/pq.schema.json`, `schemas/envelope.schema.json`, `schemas/cl.schema.json` and `schemas/bandwidth.schema.json`. CL and traffic-context payload meanings are otherwise unchanged. OTel bandwidth **metrics** remain unchanged: they use their existing resource identities, metric names/attributes, units, cumulative temporality and start/end timestamps. They do not acquire log-only event sequence, context ID or schema-version attributes. External infrastructure profiles are not defined by this repository; their collectors/receivers must coordinate any shared-envelope upgrade separately rather than assuming their payload schema changed.

## Older retained data

Use a version-specific validator/mapping for any older wire version a deployment still retains or accepts. The [0.2 source](https://github.com/ethDreamer/pq-measurement-spec/tree/54e255b742ef6046262ffca48193682fc80f7452) predates the 0.3 decoded-metadata and signer-bitlist requirements. Keep original versions, preserve metadata/signer coverage separately in mixed-version timing comparisons, and keep fields unmeasured when older records did not expose them. A signer count cannot recover a bitlist. Earlier `pq.measurement/0.1` records use a separate structured-Body mapping. Dual-format exporters and automatic migration are optional.

Run the [schema, OTLP, conformance and Weaver checks](tooling.md#static-and-round-trip-checks) and verify the real rollout through storage.
