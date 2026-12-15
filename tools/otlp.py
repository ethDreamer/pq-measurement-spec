"""Reference lossless mapping for eth.telemetry/0.6, not a production exporter."""
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue

VERSION = "eth.telemetry/0.6"
CL_EVENTS = {"eth.cl." + n for n in ("context", "object_publication", "object_received", "object_processed", "object_stage", "attestation_subscription")}

PQ_EVENTS = {"pq." + n for n in (
    "context", "aggregate_received", "aggregate_receive_incomplete", "aggregate_processed", "aggregate_publication",
    "validation_batch", "operation_admitted", "operation_completed", "duty_scheduled",
    "duty_completed", "aggregate_traffic", "wap_service",
)}
ORBIT_EVENTS = {"eth.orbit." + n for n in (
    "context", "duty_scheduled", "duty_completed", "proposal_attempt", "block_verification",
)}
BANDWIDTH_EVENTS = {"eth.cl.traffic_context", "eth.cl.traffic_object_bytes"}

def payload_prefix(name):
    if name in BANDWIDTH_EVENTS:
        return "eth.cl.traffic."
    if name in CL_EVENTS:
        return "eth.cl."
    if name in ORBIT_EVENTS:
        return "eth.orbit."
    if name in PQ_EVENTS:
        return "pq."
    raise ValueError("Unknown event family for this reference mapper")

META = {k: f"eth.telemetry.{k}" for k in
        ("schema_version", "event_seq", "context_id", "mode")}
RESOURCE = {"node_id": "eth.node.id", "service_name": "service.name",
            "process_id": "service.instance.id"}
PROCESSING_FAILURES = {"rejected", "error", "dropped", "decode_error"}
FAILURES = {
    "eth.orbit.duty_completed": ((None, "outcome", {"failed", "missed_deadline"}, "reason"),),
    "eth.orbit.proposal_attempt": ((None, "outcome", {"failed"}, "reason"),),
    "eth.orbit.block_verification": ((None, "outcome", {"invalid", "failed"}, "reason"),),
    "eth.cl.object_stage": ((None, "outcome", {"invalid", "error"}, "reason"),),
    "eth.cl.object_publication": (("result", "outcome", {"failed"}, "reason"),),
    "pq.aggregate_receive_incomplete": ((None, "outcome", {"failed", "expired"}, "reason"),),
    "pq.aggregate_publication": (("result", "outcome", {"failed"}, "reason"),),
    "eth.cl.object_processed": (
        (None, "outcome", PROCESSING_FAILURES, "reason"),
        ("admission", "outcome", {"rejected"}, "reason"),
    ),
    "pq.aggregate_processed": (
        (None, "pool_outcome", {"error"}, "pool_reason"),
        (None, "outcome", PROCESSING_FAILURES, "reason"),
        ("admission", "outcome", {"rejected"}, "reason"),
    ),
    "pq.validation_batch": ((None, "outcome", {"failed"}, "reason"),),
    "pq.operation_completed": ((None, "outcome", {"failed", "expired"}, "reason"),),
    "pq.duty_completed": ((None, "outcome", {"failed", "unavailable", "missed_deadline"}, "reason"),),
}


def error_type(record):
    data = record["data"]
    for scope, field, failures, reason_field in FAILURES.get(record["event_name"], ()):
        result = data if scope is None else data[scope]
        outcome = result.get(field)
        if outcome in failures:
            reason = result.get(reason_field)
            return reason if reason and reason != "none" else outcome
    return None


def any_value(value):
    if isinstance(value, bool):
        return AnyValue(bool_value=value)
    if isinstance(value, int):
        return AnyValue(int_value=value)
    if isinstance(value, str):
        return AnyValue(string_value=value)
    if isinstance(value, list):
        result = AnyValue()
        result.array_value.values.extend(any_value(v) for v in value)
        return result
    if isinstance(value, dict):
        result = AnyValue()
        result.kvlist_value.values.extend(attributes(value))
        return result
    raise ValueError(f"Unsupported contract value type: {type(value).__name__}")


def attributes(values):
    return [KeyValue(key=k, value=any_value(v)) for k, v in values.items()]


def value_from_otlp(value):
    kind = value.WhichOneof("value")
    if kind in ("string_value", "bool_value", "int_value"):
        return getattr(value, kind)
    if kind == "array_value":
        return [value_from_otlp(v) for v in value.array_value.values]
    if kind == "kvlist_value":
        return attribute_map(value.kvlist_value.values)
    raise ValueError(f"Unsupported or missing contract AnyValue: {kind}")


def attribute_map(items):
    result = {}
    for item in items:
        if item.key in result:
            raise ValueError(f"Duplicate attribute/map key: {item.key}")
        result[item.key] = value_from_otlp(item.value)
    return result


def encode(records, display_body=None):
    request = ExportLogsServiceRequest()
    for record in records:
        if record["schema_version"] != VERSION:
            raise ValueError("Unsupported wire version")
        prefix = payload_prefix(record["event_name"])
        resource = request.resource_logs.add()
        resource.resource.attributes.extend(attributes({wire: record[key] for key, wire in RESOURCE.items()}))
        scope = resource.scope_logs.add()
        scope.scope.name = "eth.telemetry.spec.fixtures"
        scope.scope.version = "0.13.0"
        log = scope.log_records.add()
        log.event_name = record["event_name"]
        log.time_unix_nano = int(record["timestamp_unix_ns"])
        log.severity_number = 9
        log.attributes.extend(attributes({wire: record[key] for key, wire in META.items()}))
        log.attributes.extend(attributes({f"{prefix}{key}": value for key, value in record["data"].items()}))
        error = error_type(record)
        if error:
            log.attributes.extend(attributes({"error.type": error}))
        if display_body is not None:
            if not isinstance(display_body, str):
                raise ValueError("Body must be an optional display string")
            log.body.string_value = display_body
    return request


def decode(request):
    records = []
    for resource in request.resource_logs:
        # This reference mapper accepts only contract types. A production router
        # may retain other standard resource metadata separately, including doubles.
        res = attribute_map(resource.resource.attributes)
        for scope in resource.scope_logs:
            for log in scope.log_records:
                if log.HasField("body") and log.body.WhichOneof("value") != "string_value":
                    raise ValueError("Structured Body is not valid for 0.6 events")
                attrs = attribute_map(log.attributes)
                if attrs.get(META["schema_version"]) != VERSION:
                    raise ValueError("Unsupported wire version")
                prefix = payload_prefix(log.event_name)
                if prefix.startswith("eth.cl.") and any(k.startswith("pq.") for k in attrs):
                    raise ValueError("PQ payload on a CL record")
                if prefix == "eth.orbit." and any(k.startswith(("pq.", "eth.cl.")) for k in attrs):
                    raise ValueError("Foreign telemetry family payload on an Orbit record")
                if prefix != "eth.orbit." and any(k.startswith("eth.orbit.") for k in attrs):
                    raise ValueError("Orbit payload on a different event family")
                record = {key: res[wire] for key, wire in RESOURCE.items()}
                record.update({key: attrs[wire] for key, wire in META.items()})
                record.update(event_name=log.event_name, timestamp_unix_ns=str(log.time_unix_nano),
                              data={key[len(prefix):]: value for key, value in attrs.items() if key.startswith(prefix)})
                if attrs.get("error.type") != error_type(record):
                    raise ValueError("error.type does not match the failure outcome/reason")
                records.append(record)
    return records
