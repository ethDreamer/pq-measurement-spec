# Ethereum telemetry measurements

The specification defines OpenTelemetry measurements for PQ Gasper, Orbit, consensus-object timing and optional gossip and P2P bandwidth accounting. Event records use wire version `eth.telemetry/0.6`. The [community registry](registry/) is version 0.19.0.

| Specification | Schemas and checks |
| --- | --- |
| [Shared event envelope, identity and export](spec/common.md) | [Envelope schema](schemas/envelope.schema.json) |
| [PQ measurements](spec/pq.md) and [analysis requirements](spec/pq-requirements.md) | [PQ schema](schemas/pq.schema.json) |
| [Orbit proposer packing and block verification](spec/orbit.md) | [Orbit schema](schemas/orbit.schema.json) and [fixtures](tests/fixtures/orbit/) |
| [Optional WAP requests, acceleration and suppression timing](spec/wap.md) | [PQ schema](schemas/pq.schema.json) and [WAP examples and checks](tools/validate_wap.py) |
| [CL object lifecycle](spec/cl.md) and [native stages](spec/cl-stages.md) | [CL schema](schemas/cl.schema.json) |
| [Optional PTC vote timing](spec/cl-ptc.md) | [CL schema](schemas/cl.schema.json) and [PTC fixtures](tests/fixtures/cl-ptc/examples.json) |
| [Optional individual attestation timing and subnet history](spec/cl-attestation.md) | [CL schema](schemas/cl.schema.json) and [attestation fixtures](tests/fixtures/cl-attestation/examples.json) |
| [Optional bandwidth profile](spec/bandwidth.md) | [Traffic event schema](schemas/bandwidth.schema.json) and [metric definitions](registry/bandwidth_metrics.yaml) |
| [Exporter health](spec/exporter-health.md) | [Acceptance scenarios](spec/exporter-health.md#compatibility-and-conformance) |

- [Implementation checklists](guides/implementing-cl.md) cover CL object timing, [native readiness](guides/implementing-cl.md#native-readiness-hooks) and [bandwidth hooks](guides/implementing-bandwidth.md).
- [Collector ingestion](guides/ingestion.md) and [wire 0.6 migration](guides/migrating-to-wire-0.6.md) cover receiver routing, storage and rollout.
- [Tooling and conformance](guides/tooling.md) documents validation, [fixture data](tests/fixtures/), the [CL executable reference](tools/reference/cl_lifecycle.py) and the [generated event attribute reference](docs/generated/events.md).
