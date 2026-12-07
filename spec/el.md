# Execution-layer EIP-8141 frame and verification metrics

The `el` metric family measures EIP-8141 type-0x06 frame transactions, cryptographic signature verification (including `PROOF` frames and verification caches), EIP-8037 dual-dimensional gas accounting and optional EIP-8288 block-level STARK aggregation on execution-layer clients.

It defines five cumulative OpenTelemetry metrics under the `eth.el.` prefix in [registry/el_metrics.yaml](../registry/el_metrics.yaml). No custom log events or collector schemas are required: Xatu ingests these metrics through its existing OTLP MetricsService pipeline when `eth.el.` is listed in `otlp.metricNamePrefixes`.

## Enablement and export

Enable block execution and block building metrics with the `el_frames` selector in the [shared enable switch](common.md#common-enable-switch). Enable optional mempool ingress and revalidation metrics with `el_frames,el_frames_mempool`. Passing `el_frames_mempool` without `el_frames` is a startup configuration error.

Export all five metrics over OTLP MetricsService with cumulative aggregation temporality. Include standard OTLP resource attributes (`eth.node.id`, `service.name`, `service.instance.id`) so collectors can distinguish clients, versions and instances without inflating metric cardinality. Apply the [bounded collection and exporter-health rules](exporter-health.md) so metric collection never blocks block validation, payload building or pool admission.

## OTLP metrics

All five EL metrics use cumulative temporality under the `eth.el.` prefix. Clients must pin exact explicit histogram boundaries so cross-client percentile aggregation remains exact.

| Metric | Instrument | Unit | Bounds | Required attributes |
| --- | --- | --- | --- | --- |
| `eth.el.frame.duration` | Histogram | `s` | `DURATION_BOUNDS_S` | `eth.el.path`, `eth.el.frame.mode`, `eth.el.frame.role`, `eth.el.frame.eval_path`, `eth.el.frame.status` |
| `eth.el.verify.duration` | Histogram | `s` | `DURATION_BOUNDS_S` | `eth.el.path`, `eth.el.verify.scheme`, `eth.el.verify.source`, `eth.el.outcome` |
| `eth.el.tx.duration` | Histogram | `s` | `DURATION_BOUNDS_S` | `eth.el.path`, `eth.el.tx.type`, `eth.el.outcome` |
| `eth.el.validation_prefix.gas` | Histogram | `{gas}` | `PREFIX_GAS_BOUNDS` | `eth.el.path`, `eth.el.outcome` |
| `eth.el.gas.processed` | Counter (`Float64` monotonic Sum) | `{gas}` | none | `eth.el.path`, `eth.el.tx.type`, `eth.el.gas.dimension`, `eth.el.frame.mode` |

### Attribute value restrictions

- `eth.el.path`: `block_exec | block_sync | block_build | mempool_ingress | mempool_revalidate | focil_check | rpc_simulate`.
- `eth.el.frame.duration`:
  - `eth.el.frame.mode`: `default | verify | sender | proof | assert | dep_verify | other` (must exclude `non_frame`).
  - `eth.el.frame.role`: `proof | expiry_verify | self_verify | only_verify | pay | deploy | user_op | post_op | assert | dep_verify | other`.
  - `eth.el.frame.eval_path`: `evm | native_verifier | default_code | stripped_aggregated | not_executed`.
  - `eth.el.frame.status`: `success | reverted | exceptional_halt | batch_rolled_back | assert_rolled_back | skipped | not_reached | not_simulated`.
  - Record only executed frames with observed monotonic duration; never fabricate zero durations for `not_reached`, `skipped`, `not_simulated` or `stripped_aggregated` frames.
- `eth.el.verify.duration`:
  - `eth.el.verify.scheme`: `secp256k1 | p256 | leansphincs | contract_pure | stark_verify | stark_prove | other`.
  - `eth.el.verify.source`: `computed | cache`.
  - `eth.el.outcome`: `valid | invalid`.
- `eth.el.tx.duration`:
  - `eth.el.tx.type`: `frame_0x06 | baseline`.
  - `eth.el.outcome`: `valid | valid_reverted_body | invalid | rejected | error`.
- `eth.el.validation_prefix.gas`:
  - `eth.el.outcome`: `valid | valid_reverted_body | invalid | rejected | error`.
  - Record only once a validation prefix gas figure is established (do not fabricate `0` when prefix validation was never reached).
- `eth.el.gas.processed`:
  - `eth.el.tx.type`: `frame_0x06 | baseline`.
  - `eth.el.gas.dimension`: `execution | state`.
  - `eth.el.frame.mode`: must be `non_frame` for `baseline` transactions and one of the seven frame modes (`default | verify | sender | proof | assert | dep_verify | other`) for `frame_0x06` transactions.
  - For frames rolled back by an atomic batch or assert failure, net `state` gas is `0`.

### Execution path isolation and counting

Client emitters must keep `eth.el.path=block_exec` strictly 1:1 with canonical block validation so `count` and `eth.el.gas.processed` totals match on-chain execution:

- **Block building (`block_build`):** Iterative payload-building jobs and pending-block builders must tag executions as `block_build`, not `block_exec`.
- **RPC replay and tracing (`rpc_simulate`):** Block replay for `debug_traceBlock*`, `trace_*` and historical `eth_call` must tag executions as `rpc_simulate`, not `block_exec`.
- **Parallel block execution:** When a client validates a block across parallel workers (for example EIP-7928 Block Access List workers that execute without committing on the worker and commit on a separate canonical executor), record each canonical transaction once on `block_exec` at execution time and do not double-count on commit.

### Optional OTLP traces

The v1 collector contract is metrics-only (Xatu ClickHouse). Clients may optionally emit OTLP traces scoped to frame-containing blocks (`execution.block -> execution.tx.execute -> execution.frame.execute`, plus optional `execution.frame.verify` and `execution.frame.aggregate_verify`) aligned with [ethereum/client-traces](https://github.com/ethereum/client-traces/pull/2) (`frame-traces.md`) to a local Tempo or Jaeger collector for per-block waterfall inspection without requiring any Xatu trace schema.

### Pinned explicit bucket arrays

- `DURATION_BOUNDS_S` (23 bounds, 0.5 us to 10 s):
  `[0.0000005, 0.000001, 0.0000025, 0.000005, 0.00001, 0.000025, 0.00005, 0.0001, 0.00015, 0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 10.0]`
- `PREFIX_GAS_BOUNDS` (14 bounds, exact edges at `100000` and `300000`):
  `[25000, 50000, 75000, 100000, 150000, 200000, 250000, 300000, 400000, 500000, 750000, 1000000, 2000000, 16777216]`

## Offline validation

Run `python3 tools/validate_el.py` or `python3 tools/validate.py` to verify [registry/el_metrics.yaml](../registry/el_metrics.yaml) parity, pinned bucket bounds, OTLP MetricsService protobuf round trips and negative metric rejection cases.
