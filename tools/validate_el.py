"""EL frame and verification OTLP metric registry parity and protobuf conformance checks."""
import copy
import json
from pathlib import Path
import yaml
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AGGREGATION_TEMPORALITY_DELTA,
    ScopeMetrics,
)
from el import (
    DURATION_BOUNDS_S,
    EL_PATHS,
    EVAL_PATHS,
    FRAME_DURATION_METRIC,
    FRAME_ROLES,
    FRAME_STATUSES,
    GAS_DIMENSIONS,
    GAS_FRAME_MODES,
    GAS_PROCESSED_METRIC,
    METRIC_SPECS,
    PREFIX_GAS_BOUNDS,
    PREFIX_GAS_METRIC,
    TX_DURATION_METRIC,
    TX_METRIC_OUTCOMES,
    TX_METRIC_TYPES,
    VERIFY_DURATION_METRIC,
    VERIFY_METRIC_SCHEMES,
    VERIFY_METRIC_SOURCES,
    add_el_fixture_metrics,
    check_el_metric,
)
from otlp import attributes

ROOT = Path(__file__).resolve().parents[1]


def reject(fn, args, name):
    try:
        fn(*args)
    except (ValueError, KeyError):
        return
    raise AssertionError(f"Expected rejection: {name}")


def check_metric_registry():
    groups = yaml.safe_load((ROOT / "registry/el_metrics.yaml").read_text())["groups"]
    attr_defs = {a["id"]: a for g in groups if g["type"] == "attribute_group" for a in g["attributes"]}
    members = lambda name: {m["value"] for m in attr_defs[name]["type"]["members"]}
    assert members("eth.el.path") == EL_PATHS
    assert members("eth.el.outcome") == TX_METRIC_OUTCOMES
    assert members("eth.el.frame.mode") == GAS_FRAME_MODES
    assert members("eth.el.frame.role") == FRAME_ROLES
    assert members("eth.el.frame.eval_path") == EVAL_PATHS
    assert members("eth.el.frame.status") == FRAME_STATUSES
    assert members("eth.el.verify.scheme") == VERIFY_METRIC_SCHEMES
    assert members("eth.el.verify.source") == VERIFY_METRIC_SOURCES
    assert members("eth.el.tx.type") == TX_METRIC_TYPES
    assert members("eth.el.gas.dimension") == GAS_DIMENSIONS

    metrics = {g["metric_name"]: g for g in groups if g["type"] == "metric"}
    assert set(metrics.keys()) == set(METRIC_SPECS.keys())
    for name, spec in METRIC_SPECS.items():
        g = metrics[name]
        assert g["instrument"] == spec["kind"], name
        assert g["unit"] == spec["unit"], name
        required = {a["ref"] for a in g["attributes"] if a["requirement_level"] == "required"}
        assert required == set(spec["attrs"].keys()), name
        assert {a["ref"] for a in g["attributes"]} == required, name
    return len(metrics)


def check_metric_roundtrip(start_ns):
    assert len(DURATION_BOUNDS_S) == 23
    assert DURATION_BOUNDS_S[0] == 0.0000005 and DURATION_BOUNDS_S[-1] == 10.0
    assert len(PREFIX_GAS_BOUNDS) == 14
    assert 100000.0 in PREFIX_GAS_BOUNDS and 300000.0 in PREFIX_GAS_BOUNDS

    scope = ScopeMetrics()
    add_el_fixture_metrics(scope, start_ns)
    roundtrip = ScopeMetrics.FromString(scope.SerializeToString())
    assert [m.name for m in roundtrip.metrics] == [
        FRAME_DURATION_METRIC,
        VERIFY_DURATION_METRIC,
        TX_DURATION_METRIC,
        PREFIX_GAS_METRIC,
        GAS_PROCESSED_METRIC,
    ]
    for metric in roundtrip.metrics:
        check_el_metric(metric)

    frame_m, verify_m, _tx_m, prefix_m, gas_m = roundtrip.metrics
    negatives = 0

    bad = copy.deepcopy(frame_m)
    bad.histogram.data_points[0].explicit_bounds[0] = 0.0000004
    reject(check_el_metric, (bad,), "drifted DURATION_BOUNDS_S")
    negatives += 1

    bad = copy.deepcopy(prefix_m)
    bad.histogram.data_points[0].explicit_bounds[3] = 100001.0
    reject(check_el_metric, (bad,), "drifted PREFIX_GAS_BOUNDS")
    negatives += 1

    bad = copy.deepcopy(frame_m)
    bad.histogram.aggregation_temporality = AGGREGATION_TEMPORALITY_DELTA
    reject(check_el_metric, (bad,), "delta histogram temporality")
    negatives += 1

    bad = copy.deepcopy(frame_m)
    pt = bad.histogram.data_points[0]
    del pt.attributes[:]
    pt.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.frame.mode": "non_frame",
        "eth.el.frame.role": "proof",
        "eth.el.frame.eval_path": "native_verifier",
        "eth.el.frame.status": "success",
    }))
    reject(check_el_metric, (bad,), "non_frame on frame.duration")
    negatives += 1

    bad = copy.deepcopy(verify_m)
    pt = bad.histogram.data_points[0]
    del pt.attributes[:]
    pt.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.verify.scheme": "leansphincs",
        "eth.el.verify.source": "stripped_aggregated",
        "eth.el.outcome": "valid",
    }))
    reject(check_el_metric, (bad,), "disallowed verify.source on verify.duration")
    negatives += 1

    bad = copy.deepcopy(gas_m)
    bad.sum.data_points[0].as_int = 45000
    reject(check_el_metric, (bad,), "as_int instead of as_double on gas.processed")
    negatives += 1

    bad = copy.deepcopy(gas_m)
    bad.sum.is_monotonic = False
    reject(check_el_metric, (bad,), "non-monotonic gas.processed")
    negatives += 1

    bad = copy.deepcopy(gas_m)
    pt = bad.sum.data_points[2]
    del pt.attributes[:]
    pt.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.tx.type": "baseline",
        "eth.el.gas.dimension": "execution",
        "eth.el.frame.mode": "default",
    }))
    reject(check_el_metric, (bad,), "baseline tx without non_frame mode")
    negatives += 1

    return negatives


def validate_el():
    registered_metrics = check_metric_registry()
    metric_negatives = check_metric_roundtrip(1_800_000_000_000_000_000)
    return {
        "registered_metrics": registered_metrics,
        "invalid_metric_cases_rejected": metric_negatives,
    }


if __name__ == "__main__":
    print(json.dumps(validate_el(), indent=2))
