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
from otlp import encode
from validate import read, validate

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(port, path, method="GET"):
    with urlopen(Request(f"http://127.0.0.1:{port}{path}", data=b"" if method == "POST" else None, method=method), timeout=10) as response:
        return response.read()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--weaver", default="weaver")
    parser.add_argument("--output", type=Path, default=ROOT / "out/live-check.json")
    parser.add_argument("--negative", action="store_true", help="Remove one required event attribute; expect a finding")
    parser.add_argument("--negative-target", choices=("pq", "cl-receipt", "cl-stage", "bandwidth"), default="pq", help="Fixture whose required attribute is removed with --negative (not event selectors)")
    args = parser.parse_args()
    validate()
    version = subprocess.check_output([args.weaver, "--version"], text=True).strip()
    if version != "weaver 0.28.0":
        raise SystemExit(f"Use tested Weaver 0.28.0 (found {version})")
    records = read("examples.json") + [c["record"] for c in read("conformance-shapes.json")["valid"]] + [c["record"] for c in read("conformance-metadata.json")["valid"]]
    records += read("cl.examples.json") + [c["record"] for c in read("cl.conformance.json")["valid"]]
    records += [r for r in read("readiness.examples.json") if r["event_name"] == "eth.cl.object_stage"]
    records += read("bandwidth.examples.json") + [c["record"] for c in read("bandwidth.conformance.json")["valid"]]
    grpc_port, admin_port = free_port(), free_port()
    while grpc_port == admin_port:
        admin_port = free_port()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(mode="w+") as logs:
        process = subprocess.Popen([
            args.weaver, "registry", "live-check", "-r", str(ROOT / "registry"),
            "--input-source", "otlp", "--format", "json", "--output", "http",
            "--otlp-grpc-port", str(grpc_port), "--admin-port", str(admin_port),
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
            if args.negative:
                record = next(log for resource in wire.resource_logs for scope in resource.scope_logs for log in scope.log_records if log.event_name == ({"pq":"pq.context", "cl-receipt":"eth.cl.object_received", "cl-stage":"eth.cl.object_stage", "bandwidth":"eth.cl.traffic"}[args.negative_target]))
                # Missing required envelope metadata should be caught by Weaver,
                # independently of the full JSON-schema reference mapper.
                required_key = {"pq":"eth.telemetry.event_seq", "cl-receipt":"eth.cl.received", "cl-stage":"eth.cl.observed", "bandwidth":"eth.cl.traffic.series"}[args.negative_target]
                index = next(i for i, a in enumerate(record.attributes) if a.key == required_key)
                del record.attributes[index]
            with grpc.insecure_channel(f"127.0.0.1:{grpc_port}") as channel:
                response = LogsServiceStub(channel).Export(wire, timeout=10)
                if response.partial_success.rejected_log_records:
                    raise RuntimeError("Weaver rejected fixture transport")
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
