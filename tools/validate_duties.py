"""Exercise wire-0.4 duty shapes and target-relative signed delay calculations."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from otlp import VERSION, decode, encode

ROOT = Path(__file__).resolve().parents[1]


def validate_duties():
    cases = json.loads((ROOT / "tests/fixtures/pq/conformance-duty.json").read_text())
    validator = Draft202012Validator(
        json.loads((ROOT / "schemas/pq.schema.json").read_text()), format_checker=FormatChecker()
    )
    assert cases["schema_version"] == VERSION
    roundtrips = 0
    for case in cases["valid"]:
        records = case["records"]
        for record in records:
            validator.validate(record)
        parsed = ExportLogsServiceRequest.FromString(encode(records).SerializeToString())
        assert decode(parsed) == records, case["name"]
        roundtrips += len(records)
        schedules = {
            (r["data"]["duty"]["process_id"], r["data"]["duty"]["id"], r["data"]["revision"]): r["data"]
            for r in records if r["event_name"] == "pq.duty_scheduled"
        }
        completed = next(r["data"] for r in records if r["event_name"] == "pq.duty_completed")
        key = (completed["duty"]["process_id"], completed["duty"]["id"], completed["revision"])
        scheduled = schedules.get(key)
        delay = None
        if scheduled is not None and completed["outcome"] == "published":
            assert all(scheduled[k] == completed[k] for k in ("kind", "slot"))
            delay = str(int(completed["published_at"]["unix_ns"]) - int(scheduled["scheduled_publish_unix_ns"]))
        assert delay == case["expected_publication_delay_ns"], case["name"]
    for case in cases["invalid"]:
        assert not validator.is_valid(case["record"]), case["name"]
    return {
        "valid_cases": len(cases["valid"]),
        "invalid_shapes_rejected": len(cases["invalid"]),
        "protobuf_roundtrip_records": roundtrips,
        "signed_offsets_and_unknown_schedule": "passed",
        "note": "Synthetic contract cases, not proof of real abandonment hooks or clock accuracy.",
    }


if __name__ == "__main__":
    print(json.dumps(validate_duties(), indent=2))
