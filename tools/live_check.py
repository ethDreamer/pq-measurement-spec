"""Send real fixture OTLP protobufs to a pinned Weaver listener and check findings."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen
import grpc
from opentelemetry.proto.collector.logs.v1.logs_service_pb2_grpc import LogsServiceStub
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2_grpc import MetricsServiceStub
from opentelemetry.proto.metrics.v1.metrics_pb2 import AGGREGATION_TEMPORALITY_CUMULATIVE
from bandwidth import (
    DIRECTION_ATTRIBUTE, PROTOCOL_ATTRIBUTE, PROTOCOL_METRIC, RPC_METRIC, WAGGLE_COMPONENT, WAGGLE_IO,
    add_p2p_fixture_metrics, add_waggle_fixture_metrics,
)
from otlp import encode, attributes
from validate import read, validate
from validate_bandwidth import protocol_fixture
from validate_wap import wap_examples
from validate_orbit import load_examples as orbit_examples
from validate_wap_acceleration import wap_acceleration_examples

ROOT = Path(__file__).resolve().parents[1]
NEGATIVE_LOG_TARGETS = {
    "pq": ("pq.context", "eth.telemetry.event_seq"),
    "wap-service": ("pq.wap_service", "pq.requested_indices"),
    "pq-incomplete-receive": ("pq.aggregate_receive_incomplete", "pq.tracking"),
    "orbit-verification": ("eth.orbit.block_verification", "eth.orbit.fresh_verifications"),
    "duty-schedule": ("pq.duty_scheduled", "pq.scheduled_publish_unix_ns"),
    "cl-receipt": ("eth.cl.object_received", "eth.cl.received"),
    "cl-stage": ("eth.cl.object_stage", "eth.cl.observed"),
    "attestation-subscription": ("eth.cl.attestation_subscription", "eth.cl.subscription_seq"),
    "bandwidth": ("eth.cl.traffic_context", "eth.cl.traffic.descriptors"),
    "object-bytes": ("eth.cl.traffic_object_bytes", "eth.cl.traffic.window_end_unix_ns"),
}
NEGATIVE_METRIC_TARGETS = {
    "gossip-metric": ("eth.cl.gossip.io", DIRECTION_ATTRIBUTE),
    "rpc-metric": (RPC_METRIC, DIRECTION_ATTRIBUTE),
    "waggle-metric": (WAGGLE_IO, WAGGLE_COMPONENT),
    "protocol-metric": (PROTOCOL_METRIC, PROTOCOL_ATTRIBUTE),
}


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(port, path, method="GET"):
    with urlopen(Request(f"http://127.0.0.1:{port}{path}", data=b"" if method == "POST" else None, method=method), timeout=10) as response:
        return response.read()


def bandwidth_metrics(record):
    wire = ExportMetricsServiceRequest()
    resource = wire.resource_metrics.add()
    resource.resource.attributes.extend(attributes({"eth.node.id": record["node_id"], "service.name": record["service_name"], "service.instance.id": record["process_id"]}))
    scope = resource.scope_metrics.add()
    scope.scope.name = "eth.telemetry.spec.fixtures"
    start = int(record["timestamp_unix_ns"])
    series = [(d["category"], d["representation"], direction) for d in record["data"]["descriptors"]
              for key, direction in (("rx", "receive"), ("tx", "transmit")) if d[key]["status"] == "observed"]
    for name, unit, value in (("eth.cl.gossip.io", "By", 1500), ("eth.cl.gossip.messages", "{message}", 3)):
        metric = scope.metrics.add(name=name, unit=unit)
        metric.sum.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
        metric.sum.is_monotonic = True
        for category, representation, direction in series:
            point = metric.sum.data_points.add(start_time_unix_nano=start, time_unix_nano=start + 100_000_000, as_int=value)
            point.attributes.extend(attributes({"eth.cl.gossip.category": category, "eth.cl.gossip.representation": representation, "network.io.direction": direction}))
    metric = scope.metrics.add(name="eth.cl.gossip.capture.dropped", unit="{message}")
    metric.sum.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
    metric.sum.is_monotonic = True
    point = metric.sum.data_points.add(start_time_unix_nano=start, time_unix_nano=start + 100_000_000, as_int=1)
    point.attributes.extend(attributes({"network.io.direction": "receive"}))
    add_p2p_fixture_metrics(scope, record, start)
    add_waggle_fixture_metrics(scope, record, start)
    return wire


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--weaver", default="weaver")
    parser.add_argument("--output", type=Path, default=ROOT / "out/live-check.json")
    parser.add_argument("--negative", action="store_true", help="Remove one required event attribute; expect a finding")
    parser.add_argument("--negative-target", choices=(*NEGATIVE_LOG_TARGETS, *NEGATIVE_METRIC_TARGETS),
                        default="pq", help="Fixture whose required attribute is removed with --negative")
    args = parser.parse_args()
    validate()
    version = subprocess.check_output([args.weaver, "--version"], text=True).strip()
    if version != "weaver 0.28.0":
        raise SystemExit(f"Use tested Weaver 0.28.0 (found {version})")
    records = read("tests/fixtures/pq/examples.json")
    wap = wap_examples(records)
    records += [*wap, *wap_acceleration_examples(wap).values()]
    records += [c["record"] for c in read("tests/fixtures/pq/conformance-shapes.json")["valid"]]
    records += [c["record"] for c in read("tests/fixtures/pq/conformance-metadata.json")["valid"]]
    records += [r for case in read("tests/fixtures/pq/conformance-duty.json")["valid"] for r in case["records"]]
    records += read("tests/fixtures/cl/examples.json") + [c["record"] for c in read("tests/fixtures/cl/conformance.json")["valid"]]
    records += [r for r in read("tests/fixtures/cl-readiness/examples.json") if r["event_name"] == "eth.cl.object_stage"]
    records += list(read("tests/fixtures/cl/lifecycle.json").values())
    records += read("tests/fixtures/cl-ptc/examples.json")
    records += read("tests/fixtures/cl-attestation/examples.json")
    records += list(orbit_examples().values())
    bandwidth = read("tests/fixtures/bandwidth/examples.json")
    base = next(r for r in bandwidth if {"rpc_io", "waggle_io"} <= r["data"].keys())
    bandwidth_record, protocol = protocol_fixture(base)
    records += bandwidth + [c["record"] for c in read("tests/fixtures/bandwidth/conformance.json")["valid"]]
    records += [bandwidth_record, *protocol["object_records"]]
    grpc_port, admin_port = free_port(), free_port()
    while grpc_port == admin_port:
        admin_port = free_port()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(mode="w+") as logs:
        process = subprocess.Popen([
            args.weaver, "registry", "live-check", "-r", str(ROOT / "registry"),
            "--input-source", "otlp", "--format", "json", "--output", "http",
            "--otlp-grpc-address", "127.0.0.1", "--otlp-grpc-port", str(grpc_port), "--admin-port", str(admin_port),
            "--fail-on", "violation"], stdout=logs, stderr=logs, cwd=ROOT)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    logs.seek(0); raise RuntimeError(logs.read())
                try:
                    request(admin_port, "/health"); break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Weaver listener did not start")
            wire = encode(records)
            if args.negative and args.negative_target in NEGATIVE_LOG_TARGETS:
                event, required_key = NEGATIVE_LOG_TARGETS[args.negative_target]
                record = next(
                    log for resource in wire.resource_logs for scope in resource.scope_logs
                    for log in scope.log_records if log.event_name == event
                )
                index = next(i for i, a in enumerate(record.attributes) if a.key == required_key)
                del record.attributes[index]
            metrics = bandwidth_metrics(bandwidth_record)
            if args.negative and args.negative_target in NEGATIVE_METRIC_TARGETS:
                metric_name, required_key = NEGATIVE_METRIC_TARGETS[args.negative_target]
                scope = metrics.resource_metrics[0].scope_metrics[0]
                metric = next(m for m in scope.metrics if m.name == metric_name)
                point = metric.sum.data_points[0]
                index = next(i for i, a in enumerate(point.attributes) if a.key == required_key)
                del point.attributes[index]
            with grpc.insecure_channel(f"127.0.0.1:{grpc_port}") as channel:
                response = LogsServiceStub(channel).Export(wire, timeout=10)
                if response.partial_success.rejected_log_records:
                    raise RuntimeError("Weaver rejected fixture transport")
                response = MetricsServiceStub(channel).Export(metrics, timeout=10)
                if response.partial_success.rejected_data_points:
                    raise RuntimeError("Weaver rejected metric fixture transport")
            request(admin_port, "/stop", "POST")
            report = json.loads(request(admin_port, "/report"))
            args.output.write_text(json.dumps(report, indent=2) + "\n")
            request(admin_port, "/shutdown", "POST")
            code = process.wait(timeout=10)
            # Weaver's own fail-on exit is authoritative for violations.
            if args.negative:
                if code == 0:
                    raise RuntimeError("Negative live-check did not detect a violation")
            elif code != 0:
                raise RuntimeError(f"Weaver reported violations; inspect {args.output}")
            print(json.dumps({"weaver": version, "otlp_records_sent": len(records),
                              "negative": args.negative, "negative_target": args.negative_target, "weaver_exit": code,
                              "report": str(args.output)}, indent=2))
        finally:
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=5)
                except subprocess.TimeoutExpired: process.kill(); process.wait()
            logs.seek(0)
            text = logs.read()
            (args.output.parent / (args.output.stem + ".log")).write_text(text)


if __name__ == "__main__":
    main()
