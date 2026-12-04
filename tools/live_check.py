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
from bandwidth import RPC_METRIC, add_p2p_fixture_metrics
from otlp import encode, attributes
from validate import read, validate

ROOT = Path(__file__).resolve().parents[1]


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
    return wire


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--weaver", default="weaver")
    parser.add_argument("--output", type=Path, default=ROOT / "out/live-check.json")
    parser.add_argument("--negative", action="store_true", help="Remove one required event attribute; expect a finding")
    parser.add_argument("--negative-target", choices=("pq", "duty-schedule", "cl-receipt", "cl-stage", "bandwidth", "gossip-metric", "rpc-metric"), default="pq", help="Fixture whose required attribute is removed with --negative (not event selectors)")
    args = parser.parse_args()
    validate()
    version = subprocess.check_output([args.weaver, "--version"], text=True).strip()
    if version != "weaver 0.28.0":
        raise SystemExit(f"Use tested Weaver 0.28.0 (found {version})")
    records = read("tests/fixtures/pq/examples.json")
    records += [c["record"] for c in read("tests/fixtures/pq/conformance-shapes.json")["valid"]]
    records += [c["record"] for c in read("tests/fixtures/pq/conformance-metadata.json")["valid"]]
    records += [r for case in read("tests/fixtures/pq/conformance-duty.json")["valid"] for r in case["records"]]
    records += read("tests/fixtures/cl/examples.json") + [c["record"] for c in read("tests/fixtures/cl/conformance.json")["valid"]]
    records += [r for r in read("tests/fixtures/cl-readiness/examples.json") if r["event_name"] == "eth.cl.object_stage"]
    records += list(read("tests/fixtures/cl/lifecycle.json").values())
    records += read("tests/fixtures/bandwidth/examples.json") + [c["record"] for c in read("tests/fixtures/bandwidth/conformance.json")["valid"]]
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
            if args.negative and args.negative_target not in {"gossip-metric", "rpc-metric"}:
                record = next(log for resource in wire.resource_logs for scope in resource.scope_logs for log in scope.log_records if log.event_name == ({"pq":"pq.context", "duty-schedule":"pq.duty_scheduled", "cl-receipt":"eth.cl.object_received", "cl-stage":"eth.cl.object_stage", "bandwidth":"eth.cl.traffic_context"}[args.negative_target]))
                # Missing required envelope metadata should be caught by Weaver,
                # independently of the full JSON-schema reference mapper.
                required_key = {"pq":"eth.telemetry.event_seq", "duty-schedule":"pq.scheduled_publish_unix_ns", "cl-receipt":"eth.cl.received", "cl-stage":"eth.cl.observed", "bandwidth":"eth.cl.traffic.descriptors"}[args.negative_target]
                index = next(i for i, a in enumerate(record.attributes) if a.key == required_key)
                del record.attributes[index]
            bandwidth_record = next(r for r in records if r["event_name"] == "eth.cl.traffic_context" and "rpc_io" in r["data"])
            metrics = bandwidth_metrics(bandwidth_record)
            if args.negative and args.negative_target in {"gossip-metric", "rpc-metric"}:
                metric_name = RPC_METRIC if args.negative_target == "rpc-metric" else "eth.cl.gossip.io"
                scope = metrics.resource_metrics[0].scope_metrics[0]
                metric = next(m for m in scope.metrics if m.name == metric_name)
                point = metric.sum.data_points[0]
                index = next(i for i, a in enumerate(point.attributes) if a.key == "network.io.direction")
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
