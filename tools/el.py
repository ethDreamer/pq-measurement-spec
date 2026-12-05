"""Execution-layer EIP-8141 frame and verification OTLP metric contract and fixtures."""
import math
from opentelemetry.proto.metrics.v1.metrics_pb2 import AGGREGATION_TEMPORALITY_CUMULATIVE
from otlp import attribute_map, attributes

FRAME_DURATION_METRIC = "eth.el.frame.duration"
VERIFY_DURATION_METRIC = "eth.el.verify.duration"
TX_DURATION_METRIC = "eth.el.tx.duration"
PREFIX_GAS_METRIC = "eth.el.validation_prefix.gas"
GAS_PROCESSED_METRIC = "eth.el.gas.processed"

DURATION_BOUNDS_S = [
    0.0000005, 0.000001, 0.0000025, 0.000005, 0.00001, 0.000025, 0.00005, 0.0001,
    0.00015, 0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1,
    0.25, 0.5, 1.0, 2.5, 10.0,
]
PREFIX_GAS_BOUNDS = [
    25000.0, 50000.0, 75000.0, 100000.0, 150000.0, 200000.0, 250000.0, 300000.0,
    400000.0, 500000.0, 750000.0, 1000000.0, 2000000.0, 16777216.0,
]

EL_PATHS = {
    "block_exec", "block_sync", "block_build", "mempool_ingress",
    "mempool_revalidate", "focil_check", "rpc_simulate",
}
FRAME_MODES = {"default", "verify", "sender", "proof", "assert", "dep_verify", "other"}
GAS_FRAME_MODES = FRAME_MODES | {"non_frame"}
FRAME_ROLES = {
    "proof", "expiry_verify", "self_verify", "only_verify", "pay", "deploy",
    "user_op", "post_op", "assert", "dep_verify", "other",
}
EVAL_PATHS = {"evm", "native_verifier", "default_code", "stripped_aggregated", "not_executed"}
FRAME_STATUSES = {
    "success", "reverted", "exceptional_halt", "batch_rolled_back",
    "assert_rolled_back", "skipped", "not_reached", "not_simulated",
}
VERIFY_METRIC_SCHEMES = {
    "secp256k1", "p256", "leansphincs", "contract_pure",
    "stark_verify", "stark_prove", "other",
}
VERIFY_METRIC_SOURCES = {"computed", "cache"}
VERIFY_METRIC_OUTCOMES = {"valid", "invalid"}
TX_METRIC_TYPES = {"frame_0x06", "baseline"}
TX_METRIC_OUTCOMES = {"valid", "valid_reverted_body", "invalid", "rejected", "error"}
GAS_DIMENSIONS = {"execution", "state"}

METRIC_SPECS = {
    FRAME_DURATION_METRIC: {
        "kind": "histogram",
        "unit": "s",
        "bounds": DURATION_BOUNDS_S,
        "attrs": {
            "eth.el.path": EL_PATHS,
            "eth.el.frame.mode": FRAME_MODES,
            "eth.el.frame.role": FRAME_ROLES,
            "eth.el.frame.eval_path": EVAL_PATHS,
            "eth.el.frame.status": FRAME_STATUSES,
        },
    },
    VERIFY_DURATION_METRIC: {
        "kind": "histogram",
        "unit": "s",
        "bounds": DURATION_BOUNDS_S,
        "attrs": {
            "eth.el.path": EL_PATHS,
            "eth.el.verify.scheme": VERIFY_METRIC_SCHEMES,
            "eth.el.verify.source": VERIFY_METRIC_SOURCES,
            "eth.el.outcome": VERIFY_METRIC_OUTCOMES,
        },
    },
    TX_DURATION_METRIC: {
        "kind": "histogram",
        "unit": "s",
        "bounds": DURATION_BOUNDS_S,
        "attrs": {
            "eth.el.path": EL_PATHS,
            "eth.el.tx.type": TX_METRIC_TYPES,
            "eth.el.outcome": TX_METRIC_OUTCOMES,
        },
    },
    PREFIX_GAS_METRIC: {
        "kind": "histogram",
        "unit": "{gas}",
        "bounds": PREFIX_GAS_BOUNDS,
        "attrs": {
            "eth.el.path": EL_PATHS,
            "eth.el.outcome": TX_METRIC_OUTCOMES,
        },
    },
    GAS_PROCESSED_METRIC: {
        "kind": "counter",
        "unit": "{gas}",
        "bounds": None,
        "attrs": {
            "eth.el.path": EL_PATHS,
            "eth.el.tx.type": TX_METRIC_TYPES,
            "eth.el.gas.dimension": GAS_DIMENSIONS,
            "eth.el.frame.mode": GAS_FRAME_MODES,
        },
    },
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _bucket_counts(bounds, observations):
    counts = [0] * (len(bounds) + 1)
    for obs in observations:
        placed = False
        for i, bound in enumerate(bounds):
            if obs <= bound:
                counts[i] += 1
                placed = True
                break
        if not placed:
            counts[-1] += 1
    return counts


def add_el_fixture_metrics(scope, start):
    """Populate representative cumulative OTLP metrics for all five EL instruments."""
    end = start + 100_000_000

    # 1. eth.el.frame.duration
    m1 = scope.metrics.add(name=FRAME_DURATION_METRIC, unit="s")
    m1.histogram.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
    p1 = m1.histogram.data_points.add(
        start_time_unix_nano=start, time_unix_nano=end,
        count=2, sum=0.00042, min=0.00018, max=0.00024,
    )
    p1.explicit_bounds.extend(DURATION_BOUNDS_S)
    p1.bucket_counts.extend(_bucket_counts(DURATION_BOUNDS_S, [0.00018, 0.00024]))
    p1.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.frame.mode": "proof",
        "eth.el.frame.role": "proof",
        "eth.el.frame.eval_path": "native_verifier",
        "eth.el.frame.status": "success",
    }))

    # 2. eth.el.verify.duration
    m2 = scope.metrics.add(name=VERIFY_DURATION_METRIC, unit="s")
    m2.histogram.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
    p2 = m2.histogram.data_points.add(
        start_time_unix_nano=start, time_unix_nano=end,
        count=1, sum=0.00019, min=0.00019, max=0.00019,
    )
    p2.explicit_bounds.extend(DURATION_BOUNDS_S)
    p2.bucket_counts.extend(_bucket_counts(DURATION_BOUNDS_S, [0.00019]))
    p2.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.verify.scheme": "leansphincs",
        "eth.el.verify.source": "computed",
        "eth.el.outcome": "valid",
    }))

    # 3. eth.el.tx.duration
    m3 = scope.metrics.add(name=TX_DURATION_METRIC, unit="s")
    m3.histogram.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
    p3 = m3.histogram.data_points.add(
        start_time_unix_nano=start, time_unix_nano=end,
        count=1, sum=0.00085, min=0.00085, max=0.00085,
    )
    p3.explicit_bounds.extend(DURATION_BOUNDS_S)
    p3.bucket_counts.extend(_bucket_counts(DURATION_BOUNDS_S, [0.00085]))
    p3.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.tx.type": "frame_0x06",
        "eth.el.outcome": "valid",
    }))

    # 4. eth.el.validation_prefix.gas
    m4 = scope.metrics.add(name=PREFIX_GAS_METRIC, unit="{gas}")
    m4.histogram.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
    p4 = m4.histogram.data_points.add(
        start_time_unix_nano=start, time_unix_nano=end,
        count=1, sum=92000.0, min=92000.0, max=92000.0,
    )
    p4.explicit_bounds.extend(PREFIX_GAS_BOUNDS)
    p4.bucket_counts.extend(_bucket_counts(PREFIX_GAS_BOUNDS, [92000.0]))
    p4.attributes.extend(attributes({
        "eth.el.path": "block_exec",
        "eth.el.outcome": "valid",
    }))

    # 5. eth.el.gas.processed
    m5 = scope.metrics.add(name=GAS_PROCESSED_METRIC, unit="{gas}")
    m5.sum.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
    m5.sum.is_monotonic = True
    for tx_type, dim, mode, val in (
        ("frame_0x06", "execution", "verify", 45000.0),
        ("frame_0x06", "state", "sender", 12000.0),
        ("baseline", "execution", "non_frame", 21000.0),
    ):
        p5 = m5.sum.data_points.add(
            start_time_unix_nano=start, time_unix_nano=end, as_double=val,
        )
        p5.attributes.extend(attributes({
            "eth.el.path": "block_exec",
            "eth.el.tx.type": tx_type,
            "eth.el.gas.dimension": dim,
            "eth.el.frame.mode": mode,
        }))


def check_el_metric(metric):
    """Validate one OTLP metric against the pinned EL metric contract."""
    require(metric.name in METRIC_SPECS, f"Unknown EL metric: {metric.name}")
    spec = METRIC_SPECS[metric.name]
    require(metric.unit == spec["unit"], f"Unexpected unit for {metric.name}: {metric.unit}")

    if spec["kind"] == "histogram":
        require(metric.WhichOneof("data") == "histogram", f"Expected histogram for {metric.name}")
        require(
            metric.histogram.aggregation_temporality == AGGREGATION_TEMPORALITY_CUMULATIVE,
            f"Expected cumulative temporality for {metric.name}",
        )
        require(len(metric.histogram.data_points) >= 1, f"Empty histogram for {metric.name}")
        expected_bounds = spec["bounds"]
        for point in metric.histogram.data_points:
            require(0 < point.start_time_unix_nano <= point.time_unix_nano, "Invalid histogram timestamps")
            require(
                list(point.explicit_bounds) == expected_bounds,
                f"Bucket bounds drift for {metric.name}",
            )
            require(
                len(point.bucket_counts) == len(expected_bounds) + 1,
                f"Bucket counts length mismatch for {metric.name}",
            )
            require(sum(point.bucket_counts) == point.count, "Histogram bucket count sum differs from count")
            require(math.isfinite(point.sum) and point.sum >= 0.0, "Invalid histogram sum")
            labels = attribute_map(point.attributes)
            require(set(labels.keys()) == set(spec["attrs"].keys()), f"Attribute set mismatch for {metric.name}")
            for key, allowed in spec["attrs"].items():
                require(labels[key] in allowed, f"Disallowed attribute value {key}={labels[key]} on {metric.name}")
    else:
        require(metric.WhichOneof("data") == "sum", f"Expected sum for {metric.name}")
        require(
            metric.sum.is_monotonic and metric.sum.aggregation_temporality == AGGREGATION_TEMPORALITY_CUMULATIVE,
            f"Expected monotonic cumulative sum for {metric.name}",
        )
        require(len(metric.sum.data_points) >= 1, f"Empty counter for {metric.name}")
        for point in metric.sum.data_points:
            require(0 < point.start_time_unix_nano <= point.time_unix_nano, "Invalid counter timestamps")
            require(
                point.WhichOneof("value") == "as_double" and math.isfinite(point.as_double) and point.as_double >= 0.0,
                f"Expected nonnegative Float64 (as_double) for {metric.name}",
            )
            labels = attribute_map(point.attributes)
            require(set(labels.keys()) == set(spec["attrs"].keys()), f"Attribute set mismatch for {metric.name}")
            for key, allowed in spec["attrs"].items():
                require(labels[key] in allowed, f"Disallowed attribute value {key}={labels[key]} on {metric.name}")
            if labels["eth.el.tx.type"] == "baseline":
                require(labels["eth.el.frame.mode"] == "non_frame", "Baseline tx gas must use frame.mode=non_frame")
            else:
                require(labels["eth.el.frame.mode"] != "non_frame", "Frame tx gas cannot use frame.mode=non_frame")
