# Registry and conformance tooling

The reusable envelope and the independently enabled `pq.*` and `eth.cl.*` families are defined as a Weaver semantic-convention registry in [registry/](../registry/). It includes event names, typed scalar attributes, shared metadata and resource identity. The committed [event attribute reference](../docs/generated/events.md) is generated from it.

This is an experimental community registry. It is not a claim that these Ethereum/PQ conventions have been adopted upstream by OpenTelemetry. Standard `service.name`, `service.instance.id` and `error.type` semantics are reused; their local definitions make these checks self-contained/offline. The registry manifest URL identifies this source registry, not a hosted OpenTelemetry schema-migration document. Do not emit it as OTLP `SchemaUrl` or claim automatic schema translation.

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
python tools/validate_duties.py
python tools/build_bandwidth_registry.py --check
python tools/validate_bandwidth.py
weaver registry check -r registry --future
weaver registry generate markdown docs/generated -r registry
```

`validate.py` checks both JSON Schemas, all complete examples, saved valid/invalid shapes, selected timing/reference calculations, version/identity negatives, and real protobuf encode/serialize/decode round-trips. It also checks [conformance-metadata.json](../tests/fixtures/pq/conformance-metadata.json) using `tools/metadata.py`: canonical SSZ bitlist lengths/delimiters/unused bits, popcounts, applicable committee-length and size arithmetic, required/unavailable metadata, and observed receipt/reprocessing/message joins. Both absent and display-string Body are exercised. Structured Body, duplicate attribute/nested-map keys, wrong versions, missing EventName and JSON-stringified structured attributes are rejected. `tools/event_selection.py` additionally checks that `cl` selects all five events, PQ remains separate, and invalid/duplicate options are rejected. These are reference contract tests, not tests of client CLI implementations. The tools are test helpers, not a production router or a full implementation of every prose conformance case.

The CL suite includes [baseline examples](../tests/fixtures/cl/examples.json), [lifecycle shape and reference vectors](../tests/fixtures/cl/conformance.json), [native readiness examples](../tests/fixtures/cl-readiness/examples.json) and [connected lifecycle fixtures](../tests/fixtures/cl/lifecycle.json). Use the [CL implementation checklist](implementing-cl.md#acceptance) to test source hooks and deployment behavior.

`tools/build_registry.py` projects the schema's PQ fields and shared attributes into [registry/events.yaml](../registry/events.yaml). Re-run it after changing schema fields, then regenerate docs. Its descriptions and the prose contract define occurrence semantics; JSON Schema remains authoritative for exact payload structure. `--check` rejects projection drift. The generation template under `templates/markdown` is a small example of Weaver code/document generation; clients can supply language-specific templates against the same registry.

## Live OTLP fixture check

```sh
python tools/live_check.py --weaver weaver
python tools/live_check.py --weaver weaver --negative --output out/live-check-negative.json
python tools/live_check.py --weaver weaver --negative --negative-target cl-receipt --output out/live-check-cl-negative.json
```

This starts a temporary loopback Weaver receiver, sends the example and valid-shape records through actual OTLP/gRPC protobuf requests, reads its report, and shuts it down. It does **not** start a client, prove messages, or contact Pandaops/Xatu. The positive check must return no violations. The negative check removes a required envelope attribute and must detect a violation. Reports and logs go in ignored `out/`.

All conventions newly introduced here are marked `development`; expected `not_stable` improvement advisories are not format violations. Standard reused service/error attributes retain their stable status. Missing optional attributes and conditional `error.type` on non-failures produce informational advisories; the reference mapping checks the actual error condition. Check the report's event coverage; a process exit alone is not proof that any samples arrived.

## Checking a real client

Start the receiver:

```sh
weaver registry live-check -r registry \
  --otlp-grpc-address 127.0.0.1 --otlp-grpc-port 4317 \
  --admin-port 4320 --inactivity-timeout 60 \
  --format json --output out/client-live-check.json
```

Run a client **implementing version 0.4** with `--telemetry-events=pq`, `OTEL_EXPORTER_OTLP_LOGS_PROTOCOL=grpc`, `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT=http://127.0.0.1:4317`, and an `eth.node.id` resource setting. Use an appropriate reachable host if the client is containerized. Do not enable tracing for this test. Let it exercise the relevant duties/gossip paths, then stop the receiver through its admin API or inactivity timeout. This test target is separate from production collection; do not overwrite a running collector's port or route live production data without deployment approval.

## What Weaver does and does not validate

Weaver checks registered event/attribute names, projected scalar types and unconditional required event attributes. The reference mapper/JSON Schema also checks required resource identity; do not assume an unmatched resource entity has been validated for required-field presence by Weaver. Version 0.28 supports nested OTLP values, but its registry projection represents these structured fields as `any`: timing points, references, workload objects, missing-value unions and ordered traffic buckets. Their nested keys/types/ranges and conditional requirements **must still be validated with the dispatched `schemas/pq.schema.json` (PQ) or `schemas/cl.schema.json` (CL) after lossless reconstruction**. Strings containing JSON are not substitutes for nested AnyValues.

Some attributes marked `opt_in` in the projection become required under conditions in the JSON Schema (for example owning-duty or caller timing fields). `error.type` is conditional on a failure; the reference mapping checks its exact derivation. A passing Weaver check alone does not establish these properties.

The metadata semantic helper must run after JSON Schema validation. A passing Weaver check does not establish canonical bitlist encoding, a true committee assignment/state root, or any signature validity. The helper checks exposed-field consistency, preserves explicit gaps and counts unresolved observed references; it does not obtain a committee from another node or certify cumulative signer unions as current packable votes.

Neither Weaver nor JSON Schema proves that timestamps came from the stated code boundary, that backend and caller durations were not double counted, that an absent event reflects loss versus no applicable work, that a real cross-client gossip ID matches, or that collection overhead is acceptable. Keep the lifecycle scenarios in [conformance-cases.json](../tests/fixtures/pq/conformance-cases.json), compare actual hook mappings, and run a collection-off/on client pilot. `pq.validation_batch` is only applicable to a real inseparable validation batch; its absence on an individual-only path is correct.

For operational Prometheus conformance, run the [exporter-health acceptance scenarios](../spec/exporter-health.md#compatibility-and-conformance) in `tests/fixtures/pq/conformance-cases.json` against the actual client exporter and a controlled receiver for each supported transport. Record the wire responses, request counts and counter deltas, including the no-retry check for populated valid partial success. The static/protobuf fixture tools cover event records. The transport scenarios require a client-specific test harness and leave the registry and event-schema version unchanged.

## Reference sources

- [OTel event conventions](https://opentelemetry.io/docs/specs/semconv/general/events/) — EventName, attributes, source timestamps, severity and display-only Body.
- [OTel service resources](https://opentelemetry.io/docs/specs/semconv/resource/service/) — `service.name` and `service.instance.id`.
- [OTLP exporter configuration](https://opentelemetry.io/docs/specs/otel/protocol/exporter/) — standard logs-specific settings and endpoint precedence/path rules.
- [Weaver 0.28.0 documentation](https://github.com/open-telemetry/weaver/tree/v0.28.0) — pinned registry/generation/live-check behavior used here.

The CL projection is generated independently by `tools/build_cl_registry.py` into `registry/cl.yaml`; it leaves the PQ projection unchanged. Validate nested CL payloads with `schemas/cl.schema.json` and semantic joins with `tools/cl.py`. Historically, registry package version 0.4.0 added event definitions under wire envelope 0.3. The combined validator and live fixture check include CL records and mixed PQ/CL transport. Registry 0.6.0 also included stage results under `cl`. New-family context, origin, whole-object boundaries and rollout requirements are defined in [CL.md](../spec/cl.md).


Registry 0.6.0 selects the native readiness shape as part of `cl`; `tools/validate_readiness.py` checks late/parallel stage results, optional source references and error outcomes. `tools/validate.py` includes these checks. Live fixture checks also send `tests/fixtures/cl-readiness/examples.json`; use `--negative --negative-target cl-stage` to remove the required native observation point. Existing PQ and four-event CL shape fixtures are unchanged. This validates syntax/correlation, not hook placement or native-stage coverage.

## Bandwidth profile tooling

`tools/build_bandwidth_registry.py` projects the traffic context event; `schemas/bandwidth.schema.json` and `tools/bandwidth.py` validate its nested shape, capabilities and immutability. [registry/bandwidth_metrics.yaml](../registry/bandwidth_metrics.yaml) defines the `eth.cl.gossip.*` counters, units and attributes. The live fixture check sends the context and cumulative metric points; `--negative-target bandwidth` removes a required context attribute and `--negative-target gossip-metric` removes a required metric attribute. To check a client, point both `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` and `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` at the `weaver registry live-check` receiver. These fixture checks do not establish actual client admission semantics, traffic coverage or overhead; run the pilot in [BANDWIDTH.md](../spec/bandwidth.md).

## Wire 0.4 / registry 0.9.0

Current schemas, fixtures and tools target 0.4. [SCHEMA_0_4.md](migrating-to-wire-0.4.md) preserves the 0.3 source reference and defines dual-version receiver rollout. The registry package version and event wire version are separate. Cumulative bandwidth metric definitions are unchanged. Duty conformance checks cover both kinds, removed-field rejection, required abandonment cutoffs and signed publication-delay arithmetic; they do not establish clock accuracy or certify a real abandonment hook.

The live fixture check includes the 0.4 duty records. Use `--negative --negative-target duty-schedule` to check that Weaver detects a missing common publication target. Conditional deadline rules and removed-field rejection remain covered by the strict JSON Schema fixtures.
