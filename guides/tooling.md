# Registry and conformance tooling

The [Weaver registry](../registry/) declares shared attributes, event names, resource identity and bandwidth metrics. The [event attribute reference](../docs/generated/events.md) is generated from it.

This is an experimental community registry. Standard `service.name`, `service.instance.id` and `error.type` semantics are reused; their local definitions make these checks self-contained/offline. The registry manifest URL identifies this source registry, not a hosted OpenTelemetry schema-migration document. Do not emit it as OTLP `SchemaUrl` or claim automatic schema translation.

## Tool versions and setup

The commands below were tested with **Weaver 0.28.0** and Python 3.13. Install the official binary for your native platform from [the pinned release](https://github.com/open-telemetry/weaver/releases/tag/v0.28.0), verifying the published checksum. Do not use an unpinned `latest` image in a reproducible conformance run.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r tools/requirements.txt
weaver --version
```

`tools/requirements.txt` pins the direct fixture-test dependencies. They are development tools, not client/runtime dependencies. No Rust/Lighthouse build is required.

## Static and round-trip checks

Run from the repository root:

```sh
python tools/validate.py
python tools/build_registry.py --check
python tools/build_cl_registry.py --check
python tools/validate_readiness.py
python tools/validate_cl_lifecycle.py
python tools/validate_cl_ptc.py
python tools/validate_cl_attestation.py
python tools/validate_duties.py
python tools/validate_orbit.py
python tools/build_orbit_registry.py --check
python tools/build_bandwidth_registry.py --check
python tools/validate_bandwidth.py
weaver registry check -r registry --future
weaver registry generate markdown docs/generated -r registry
```

`validate.py` checks the five JSON Schemas, all complete examples, saved valid/invalid shapes, selected timing/reference calculations, version/identity negatives, and real protobuf encode/serialize/decode round-trips. It also checks [PQ metadata fixtures](../tests/fixtures/pq/conformance-metadata.json) using `tools/metadata.py`: canonical SSZ bitlist lengths/delimiters/unused bits, popcounts, applicable committee-length and size arithmetic, required/unavailable metadata, and observed receipt/reprocessing/typed transport joins and native incomplete-receive tracking. Both absent and display-string Body are exercised. Structured Body, duplicate attribute/nested-map keys, wrong versions, missing EventName and JSON-stringified structured attributes are rejected. `tools/event_selection.py` additionally checks that `cl` selects all five events, Orbit and PQ remain independent, the bandwidth selector permits its two registered events, and invalid/duplicate options are rejected. These are reference contract tests, not tests of client CLI implementations. The tools are test helpers, not a production router or a full implementation of every prose conformance case.

[WAP examples](../tools/validate_wap.py) extend the PQ fixtures in both `validate.py` and the live check. They cover admission, disabled and observed stream writes, incomplete trackers, provider responses, suppression visibility, duty decisions and context conflicts. [Acceleration examples](../tools/validate_wap_acceleration.py) add baseline controls, treatment with and without activation, partially exposed observations and exact duty-revision joins across processes.

The [Orbit fixtures](../tests/fixtures/orbit/) exercise independent selection, actual duty lifecycle and deadlines, cross-process construction/publication correlation, early and retried block verification, counter coverage, timing gaps and exact protobuf round trips.

The CL suite includes [baseline examples](../tests/fixtures/cl/examples.json), [lifecycle shape and reference vectors](../tests/fixtures/cl/conformance.json), [native readiness examples](../tests/fixtures/cl-readiness/examples.json) and [connected lifecycle fixtures](../tests/fixtures/cl/lifecycle.json). Use the [CL implementation checklist](implementing-cl.md#acceptance) to test source hooks and deployment behavior.

The [PTC examples](../tests/fixtures/cl-ptc/examples.json) and [checks](../tools/validate_cl_ptc.py) exercise native-ID and signed-root receipt, alternate transport topics, unresolved contexts, decode/queue/zero-copy declarations, selector isolation, four-slot deduplication and typed OTLP transport. They also verify vote slot sampling and historical PTC context acceptance. The check reports serialized single-record request sizes for collection estimates. Verify declared hook placement in the client source and canary.

The [attestation fixtures](../tests/fixtures/cl-attestation/examples.json) exercise selector isolation, vote slot sampling, native and signed-root identities, effective subscription order and gaps, scoped deduplication and protobuf sizes. The selector checks also cover both [slot-list flags](../spec/cl.md#vote-slot-sampling), canonical ordering, overlapping and disjoint lists, omitted flags and invalid values.

The build scripts listed below support `--check` to reject projection drift. Run `python tools/build_spec_excerpts.py` to refresh the executable excerpts checked by fixture validation. Clients can supply language-specific Weaver templates against the same registry.

## Live OTLP fixture check

```sh
python tools/live_check.py --weaver weaver
python tools/live_check.py --weaver weaver --negative --output out/live-check-negative.json
python tools/live_check.py --weaver weaver --negative --negative-target cl-receipt --output out/live-check-cl-negative.json
```

This starts a temporary loopback Weaver receiver, sends the example and valid-shape records through actual OTLP/gRPC protobuf requests, reads its report, and shuts it down. It does **not** start a client, prove messages, or contact Pandaops/Xatu. The positive check must return no violations. A negative check removes a required attribute and must detect a violation. Supported negative targets are `pq` (default), `pq-incomplete-receive`, `duty-schedule`, `orbit-verification`, `cl-receipt`, `cl-stage`, `attestation-subscription`, `bandwidth`, `object-bytes`, `gossip-metric`, `rpc-metric`, `waggle-metric` and `protocol-metric`. Reports and logs go in ignored `out/`.

All conventions newly introduced here are marked `development`; expected `not_stable` improvement advisories are not format violations. Standard reused service/error attributes retain their stable status. Missing optional attributes and conditional `error.type` on non-failures produce informational advisories; the reference mapping checks the actual error condition. Check the report's event coverage; a process exit alone is not proof that any samples arrived.

## Checking a real client

Start the receiver:

```sh
weaver registry live-check -r registry \
  --otlp-grpc-address 127.0.0.1 --otlp-grpc-port 4317 \
  --admin-port 4320 --inactivity-timeout 60 \
  --format json --output out/client-live-check.json
```

Run a client **implementing version 0.6** with `--telemetry-events=pq`, `OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=grpc`, `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT=http://127.0.0.1:4317`, and an `eth.node.id` resource setting. Use an appropriate reachable host if the client is containerized. Do not enable tracing for this test. Let it exercise the relevant duties/gossip paths, then stop the receiver through its admin API or inactivity timeout. This test target is separate from production collection; do not overwrite a running collector's port or route live production data without deployment approval.

## What Weaver does and does not validate

Weaver checks registered event/attribute names, projected scalar types and unconditional required event attributes. The reference mapper/JSON Schema also checks required resource identity; do not assume an unmatched resource entity has been validated for required-field presence by Weaver. Version 0.28 supports nested OTLP values, but its registry projection represents these structured fields as `any`: timing points, references, workload objects, missing-value unions and traffic coverage declarations. Their nested keys/types/ranges and conditional requirements **must still be validated with the dispatched [PQ](../schemas/pq.schema.json), [Orbit](../schemas/orbit.schema.json), [CL](../schemas/cl.schema.json) or [bandwidth](../schemas/bandwidth.schema.json) schema after lossless reconstruction**. Strings containing JSON are not substitutes for nested AnyValues.

Some attributes marked `opt_in` in the projection become required under conditions in the JSON Schema (for example owning-duty or caller timing fields). `error.type` is conditional on a failure; the reference mapping checks its exact derivation. A passing Weaver check alone does not establish these properties.

The metadata semantic helper must run after JSON Schema validation. A passing Weaver check does not establish canonical bitlist encoding, a true committee assignment/state root, or any signature validity. The helper checks exposed-field consistency, preserves explicit gaps and counts unresolved observed references; it does not obtain a committee from another node or certify cumulative signer unions as current packable votes.

Neither Weaver nor JSON Schema proves that timestamps came from the stated code boundary, that backend and caller durations were not double counted, that an absent event reflects loss versus no applicable work, that real clients derive the same typed aggregate identity, or that collection overhead is acceptable. Keep the lifecycle scenarios in [conformance-cases.json](../tests/fixtures/pq/conformance-cases.json), compare actual hook mappings, and run a collection-off/on client pilot. `pq.validation_batch` is only applicable to a real inseparable validation batch; its absence on an individual-only path is correct.

For operational Prometheus conformance, run the [exporter-health acceptance scenarios](../spec/exporter-health.md#compatibility-and-conformance) in `tests/fixtures/pq/conformance-cases.json` against the actual client exporter and a controlled receiver for each supported transport. Record the wire responses, request counts and counter deltas, including the no-retry check for populated valid partial success. The static/protobuf fixture tools cover event records. The transport scenarios require a client-specific test harness and leave the registry and event-schema version unchanged.

## Reference sources

- [OTel event conventions](https://opentelemetry.io/docs/specs/semconv/general/events/) — EventName, attributes, source timestamps, severity and display-only Body.
- [OTel service resources](https://opentelemetry.io/docs/specs/semconv/resource/service/) — `service.name` and `service.instance.id`.
- [OTLP exporter configuration](https://opentelemetry.io/docs/specs/otel/protocol/exporter/) — standard logs-specific settings and endpoint precedence/path rules.
- [Weaver 0.28.0 documentation](https://github.com/open-telemetry/weaver/tree/v0.28.0) — pinned registry/generation/live-check behavior used here.

## Registry source and generated files

| Source | Projection or generated output |
| --- | --- |
| [PQ schema](../schemas/pq.schema.json) and `tools/build_registry.py` | [registry/events.yaml](../registry/events.yaml) |
| [Orbit schema](../schemas/orbit.schema.json) and `tools/build_orbit_registry.py` | [registry/orbit.yaml](../registry/orbit.yaml) |
| [CL schema](../schemas/cl.schema.json) and `tools/build_cl_registry.py` | [registry/cl.yaml](../registry/cl.yaml) |
| [Traffic event schema](../schemas/bandwidth.schema.json) and `tools/build_bandwidth_registry.py` | [registry/bandwidth.yaml](../registry/bandwidth.yaml) |
| Event projections and [Markdown template](../templates/markdown/events.md.j2) | [Generated event attribute reference](../docs/generated/events.md) |

The [bandwidth metric definitions](../registry/bandwidth_metrics.yaml) are authored registry sources for names, units and attributes.

After editing a schema or projection description, run its build script without `--check`. Regenerate the event attribute reference with `weaver registry generate markdown docs/generated -r registry`. The aggregate validator checks all four event projections. Use `python tools/validate.py --write-result` to regenerate the [fixture validation report](../tests/validation.json).

The live fixture check sends PQ, Orbit, CL lifecycle, CL native stage and bandwidth logs plus cumulative GossipSub, Waggle and P2P points. The bandwidth validator checks nested coverage, strict series, exact integer protobuf round trips, and the [protocol prefix and object-window fixtures](../tests/fixtures/bandwidth/protocol.json). To check a bandwidth client, point both `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` and `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` at the Weaver receiver. Verify the actual [bandwidth capture and pilot cases](../spec/bandwidth.md#required-conformance-and-pilot-tests).

Current validators target wire 0.6. Use the [migration guide](migrating-to-wire-0.6.md) for dual-version receipt. Duty conformance checks cover both types of duty, removed-field rejection, actual abandonment cutoffs and signed publication offsets.
