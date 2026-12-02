# Ethereum telemetry measurements

The specification defines OpenTelemetry measurements for PQ Gasper, consensus-object timing and optional gossip bandwidth accounting. Event records use wire version `eth.telemetry/0.4`. The [community registry](registry/) is version 0.9.0.

| Specification | Exact record shape |
| --- | --- |
| [Shared event envelope, identity and export](spec/pq.md#1-encoding-and-identity) | [Envelope schema](schemas/envelope.schema.json) |
| [PQ measurements](spec/pq.md) and [analysis requirements](spec/pq-requirements.md) | [PQ schema](schemas/pq.schema.json) |
| [CL object lifecycle](spec/cl.md) and [native readiness stages](spec/cl-readiness.md) | [CL schema](schemas/cl.schema.json) |
| [Optional gossip bandwidth profile](spec/bandwidth.md) | [Traffic-context schema](schemas/bandwidth.schema.json) and [metric definitions](registry/bandwidth_metrics.yaml) |
| [Exporter health](spec/exporter-health.md) | [Acceptance scenarios](tests/fixtures/pq/conformance-cases.json) |

- [Implementation checklists](guides/implementing-cl.md) cover CL object timing, [native readiness](guides/implementing-cl-readiness.md) and [gossip bandwidth](guides/implementing-bandwidth.md).
- [Collector ingestion](guides/ingestion.md) and [wire 0.4 migration](guides/migrating-to-wire-0.4.md) cover receiver routing, storage and rollout.
- [Tooling and conformance](guides/tooling.md) documents validation, [fixture data](tests/fixtures/) and the [generated event attribute reference](docs/generated/events.md).
