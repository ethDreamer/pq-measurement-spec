"""Exercise connected CL records through the shared schema, joins, and OTLP mapper."""
import json
from copy import deepcopy
from pathlib import Path

from jsonschema import ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from cl import check
from otlp import decode, encode
from readiness import check_readiness_sequence

ROOT = Path(__file__).resolve().parents[1]
RESOLVED = {
    "unresolved_contexts": 0,
    "unresolved_receipts": 0,
    "unresolved_stage_receipts": 0,
    "unresolved_stage_attempts": 0,
}
NOT_REACHED = {"missing": "not_reached"}
NOT_EXPOSED = {"missing": "not_exposed"}
NOT_APPLICABLE = {"missing": "not_applicable"}


def elapsed(end, start):
    assert end["process_id"] == start["process_id"]
    return int(end["mono_ns"]) - int(start["mono_ns"])


def expect_error(records, reason=None, field=None):
    if reason is not None:
        # A negative join vector must be valid before links are resolved.
        for record in records:
            check(record)
    try:
        check_readiness_sequence(records)
    except ValueError as error:
        assert str(error) == reason, error
    except ValidationError as error:
        assert list(error.absolute_path) == ["data", field], error
    else:
        raise AssertionError(f"Expected rejection for {reason or field}")


def validate_cl_lifecycle():
    vectors = json.loads((ROOT / "cl.lifecycle.json").read_text())
    original = list(vectors.values())
    wire = ExportLogsServiceRequest.FromString(encode(original).SerializeToString())
    decoded = decode(wire)
    assert decoded == original
    records = dict(zip(vectors, decoded, strict=True))

    def sequence(*names):
        return check_readiness_sequence([records[name] for name in names])

    def data(name):
        return records[name]["data"]

    # An out-of-order retry can arrive before its receipt, its first attempt and
    # its context. An identical delivery retains original sequence and payload.
    assert sequence("retry_attempt") == {**RESOLVED, "unresolved_contexts": 1, "unresolved_receipts": 1}
    assert sequence("retry_attempt", "deferred_attempt", "deferred_receipt", "context", "retry_attempt") == RESOLVED
    first, retry = data("deferred_attempt"), data("retry_attempt")
    assert (first["outcome"], first["reason"], retry["outcome"]) == ("deferred", "unknown_parent", "accepted")
    assert first["attempt"] != retry["attempt"] and first["receipt"] == retry["receipt"]
    assert elapsed(retry["admitted"], first["terminal"]) > 0
    assert elapsed(retry["validation_started"], retry["admitted"]) == 10_000_000
    assert retry["decode_started"] == retry["decode_finished"] == NOT_APPLICABLE

    for path, outcome, reason in (
        ("invalid", "rejected", "invalid"),
        ("decode_error", "decode_error", "decode_error"),
        ("queue_full", "dropped", "queue_full"),
        ("cancelled", "cancelled", "cancelled"),
    ):
        assert sequence("context", path + "_receipt") == RESOLVED
        assert sequence("context", path + "_attempt", path + "_receipt") == RESOLVED
        observed = data(path + "_attempt")
        assert (observed["outcome"], observed["reason"]) == (outcome, reason)

    invalid = data("invalid_attempt")
    assert elapsed(invalid["validation_finished"], invalid["validation_started"]) == 10_000_000
    failed_decode = data("decode_error_attempt")
    assert elapsed(failed_decode["decode_finished"], failed_decode["decode_started"]) == 7_000_000
    for path in ("decode_error", "queue_full", "cancelled"):
        observed = data(path + "_attempt")
        assert observed["object"] == {"missing": "not_decoded"}
        assert observed["validation_started"] == observed["validation_finished"] == NOT_REACHED
    for path in ("queue_full", "cancelled"):
        assert data(path + "_attempt")["decode_started"] == data(path + "_attempt")["decode_finished"] == NOT_REACHED

    expired = data("expired_attempt")
    slot_duration = int(data("context")["chain"]["slot_duration_ns"])
    assert elapsed(expired["terminal"], expired["admitted"]) == 2 * slot_duration + 5_000_000
    assert (expired["outcome"], expired["reason"]) == ("expired", "timeout")
    assert expired["validation_finished"] == expired["readiness"]["execution_validated"] == NOT_REACHED
    stages = ("late_syncing", "native_timeout", "native_cancelled", "late_valid")
    stage_data = [data(name) for name in stages]
    assert [(stage["outcome"], stage["reason"]) for stage in stage_data] == [
        ("syncing", "none"), ("error", "timeout"), ("cancelled", "cancelled"), ("valid", "none"),
    ]
    assert all(elapsed(stage["observed"], expired["terminal"]) > 0 for stage in stage_data)
    assert len({stage["stage_id"]["id"] for stage in stage_data}) == len(stages)

    # A carried ID whose target did not arrive is unresolved. An absent
    # optional ID carries no join promise, even with context and receipt present.
    assert sequence("late_syncing", "native_timeout") == {
        **RESOLVED, "unresolved_contexts": 2, "unresolved_stage_receipts": 1, "unresolved_stage_attempts": 1,
    }
    assert data("native_timeout")["related_receipt"] == data("native_timeout")["related_attempt"] == NOT_EXPOSED
    assert sequence("native_timeout", "context", "expired_receipt") == RESOLVED
    assert sequence("context", "expired_attempt", "late_valid") == {
        **RESOLVED, "unresolved_receipts": 1, "unresolved_stage_receipts": 1,
    }
    assert sequence(*reversed(stages), "expired_attempt", "expired_receipt", "context", "late_valid") == RESOLVED

    partial = data("partial_attempt")
    assert partial["outcome"] == "accepted"
    assert partial["decode_started"] == partial["decode_finished"] == NOT_EXPOSED
    assert partial["readiness"]["payload_available"] == NOT_EXPOSED
    assert elapsed(partial["validation_finished"], partial["validation_started"]) == 20_000_000
    assert sequence("partial_attempt", "context", "partial_receipt") == RESOLVED

    ctx = records["context"]
    receipt = records["deferred_receipt"]
    candidate = deepcopy(records["retry_attempt"])
    candidate["data"]["attempt"] = first["attempt"]
    expect_error([ctx, receipt, records["deferred_attempt"], candidate], reason="Reused lifecycle ID")

    candidate = deepcopy(records["retry_attempt"])
    candidate["context_id"] = "cl-new-context"
    expect_error([ctx, receipt, candidate], reason="Receipt context changed")

    candidate = deepcopy(records["retry_attempt"])
    candidate["data"]["admitted"].update(mono_ns="999000000", unix_ns="1800000000999000000")
    expect_error([ctx, receipt, candidate], reason="Processing before receipt")

    candidate = deepcopy(records["decode_error_attempt"])
    candidate["data"]["validation_started"] = failed_decode["decode_finished"]
    try:
        check(candidate)
    except ValueError as error:
        assert str(error) == "Decode failure cannot claim validation execution", error
    else:
        raise AssertionError("Decode error incorrectly accepted validation work")

    candidate = deepcopy(records["queue_full_attempt"])
    candidate["data"]["admitted"] = NOT_EXPOSED
    expect_error([ctx, candidate], field="admitted")

    candidate = deepcopy(records["partial_attempt"])
    candidate["data"]["validation_finished"] = NOT_EXPOSED
    expect_error([ctx, records["partial_receipt"], candidate], field="validation_finished")

    candidate = deepcopy(records["partial_receipt"])
    candidate["data"]["source"] = "replay"
    candidate["mode"] = "replay"
    expect_error([ctx, candidate], reason="Source outside declared coverage")

    candidate = deepcopy(ctx)
    candidate["data"]["coverage"][1]["hooks"]["execution_validation"]["status"] = "not_exposed"
    expect_error([candidate, records["native_timeout"]], reason="Stage contradicts hook coverage")

    candidate = deepcopy(records["late_syncing"])
    candidate["data"]["observed"] = data("cancelled_receipt")["received"]
    candidate["timestamp_unix_ns"] = candidate["data"]["observed"]["unix_ns"]
    expect_error([ctx, records["expired_receipt"], records["expired_attempt"], candidate], reason="Stage precedes its cause")

    candidate = deepcopy(records["native_cancelled"])
    candidate["data"]["reason"] = "timeout"
    expect_error([ctx, candidate], field="reason")

    return {"roundtrip_records": len(records), "negative_cases_rejected": 10, "lifecycle_and_unresolved_joins": "passed"}


if __name__ == "__main__":
    print(json.dumps(validate_cl_lifecycle(), indent=2))
