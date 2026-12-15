"""Validate examples, saved negative cases, representative lifecycle arithmetic and OTLP mapping."""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from otlp import BANDWIDTH_EVENTS, CL_EVENTS, PQ_EVENTS, VERSION, any_value, decode, encode, error_type
from metadata import PIECE_NOT_RETAINED, aggregate_key, bit_positions, check_metadata, check_metadata_sequence
from validate_cl import validate_cl
from validate_cl_attestation import validate_cl_attestation
from validate_cl_lifecycle import validate_cl_lifecycle
from validate_cl_ptc import validate_cl_ptc
from validate_readiness import validate_readiness
from validate_bandwidth import validate_bandwidth
from event_selection import validate_selection
from validate_duties import validate_duties
from validate_wap import validate_wap
from validate_orbit import load_examples as orbit_examples, validate_orbit

ROOT = Path(__file__).resolve().parents[1]

def read(name):
    return json.loads((ROOT / name).read_text())


def validate():
    schema = read("schemas/pq.schema.json")
    envelope = read("schemas/envelope.schema.json")
    for item in (schema, envelope):
        Draft202012Validator.check_schema(item)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    envelope_validator = Draft202012Validator(envelope, format_checker=FormatChecker())
    for key, definition in envelope["properties"].items():
        if key != "event_name":
            assert schema["properties"][key] == definition, f"Envelope drift: {key}"
    assert schema["required"] == envelope["required"]
    assert schema["properties"].keys() == envelope["properties"].keys()
    examples = read("tests/fixtures/pq/examples.json")
    shapes = read("tests/fixtures/pq/conformance-shapes.json")
    metadata_cases = read("tests/fixtures/pq/conformance-metadata.json")
    records = examples + [case["record"] for case in shapes["valid"]] + [case["record"] for case in metadata_cases["valid"]]
    for index, record in enumerate(records):
        validator.validate(record)
        envelope_validator.validate(record)
        check_metadata(record)
        # Encode, serialize to actual protobuf wire, parse, decode. Display text
        # is deliberately not part of normalized identity or the event payload.
        for body in (None, "Illustrative measurement"):
            request = encode([record], display_body=body)
            parsed = ExportLogsServiceRequest.FromString(request.SerializeToString())
            assert decode(parsed) == [record], index
    for case in shapes["invalid"]:
        assert not validator.is_valid(case["record"]), case["name"]
    for case in metadata_cases["invalid"]:
        try:
            validator.validate(case["record"])
            check_metadata(case["record"])
        except (ValueError, ValidationError):
            pass
        else:
            raise AssertionError(f"Invalid metadata accepted: {case['name']}")
    for category in ("valid_sequences", "invalid_sequences"):
        for case in metadata_cases[category]:
            # These fixtures isolate cross-event errors: each record is valid alone.
            for record in case["records"]:
                validator.validate(record)
                check_metadata(record)
            try:
                result = check_metadata_sequence(case["records"])
            except ValueError:
                assert category == "invalid_sequences", case["name"]
            else:
                assert category == "valid_sequences", case["name"]
                for field in ("unresolved_receipts", "unresolved_contexts", "missing_receipt_ids"):
                    if "expected_" + field in case:
                        assert result[field] == case["expected_" + field], case["name"]
    for vector in metadata_cases["bitlist_vectors"]:
        assert sorted(bit_positions({k: vector[k] for k in ("bit_length", "ssz")})) == vector["positions"]
    union = metadata_cases["union_example"]
    assert sorted(bit_positions(union["left"]) | bit_positions(union["right"])) == union["expected_union_positions"]
    joins = check_metadata_sequence(examples)
    assert joins["unresolved_receipts"] == joins["unresolved_contexts"] == 0
    conformance = read("tests/fixtures/pq/conformance-cases.json")
    assert metadata_cases["schema_version"] == shapes["schema_version"] == conformance["schema_version"] == VERSION
    # New wire/identity invariants are negative tests, not inferred from valid examples.
    for key, value in [("schema_version", "pq.measurement/0.1"), ("schema_version", "eth.telemetry/0.2"), ("schema_version", "eth.telemetry/0.3"), ("schema_version", "eth.telemetry/0.4"), ("schema_version", "eth.telemetry/0.5"), ("service_name", ""),
                       ("process_id", "1234"), ("event_seq", 9007199254740992),
                       ("timestamp_unix_ns", 1800000000000000000)]:
        bad = copy.deepcopy(examples[0]); bad[key] = value
        assert not validator.is_valid(bad), key
    future = copy.deepcopy(examples[0])
    future.update(event_name="eth.cl.block.received", data={})
    assert envelope_validator.is_valid(future)
    assert not validator.is_valid(future), "Unknown family must not pass PQ validation"
    invalid_wire = []
    req = encode([examples[0]])
    log = req.resource_logs[0].scope_logs[0].log_records[0]
    log.body.CopyFrom(any_value({"old": "structured body"})); invalid_wire.append(req)
    req = encode([examples[0]])
    log = req.resource_logs[0].scope_logs[0].log_records[0]
    log.attributes.add().CopyFrom(log.attributes[0]); invalid_wire.append(req)
    req = encode([examples[0]])
    log = req.resource_logs[0].scope_logs[0].log_records[0]
    log.attributes[0].value.string_value = "pq.measurement/0.1"; invalid_wire.append(req)
    req = encode([examples[0]])
    req.resource_logs[0].scope_logs[0].log_records[0].event_name = ""; invalid_wire.append(req)
    for request in invalid_wire:
        try:
            decode(request)
        except (ValueError, KeyError):
            pass
        else:
            raise AssertionError("Invalid wire record accepted")
    # A structured attribute cannot be JSON-stringified to bypass nested validation.
    record = next(e for e in examples if e["event_name"] == "pq.aggregate_received")
    request = encode([record]); log = request.resource_logs[0].scope_logs[0].log_records[0]
    message = next(a for a in log.attributes if a.key == "pq.message")
    message.value.CopyFrom(any_value(json.dumps(record["data"]["message"])))
    assert not validator.is_valid(decode(request)[0])
    # Duplicate nested-map keys must also be rejected.
    request = encode([record]); log = request.resource_logs[0].scope_logs[0].log_records[0]
    message = next(a for a in log.attributes if a.key == "pq.message")
    message.value.kvlist_value.values.add().CopyFrom(message.value.kvlist_value.values[0])
    try: decode(request)
    except ValueError: pass
    else: raise AssertionError("Duplicate nested key accepted")
    check_examples(examples, conformance)
    lifecycle_cases = check_lifecycle(examples, shapes, validator)
    excerpt = (ROOT / "spec/common.md").read_text().split("<!-- BEGIN GENERATED OTLP ERROR TYPE -->")[1]
    namespace = {}
    exec(excerpt.split("```python\n")[1].split("```")[0], namespace)
    for record in [*records, *read("tests/fixtures/cl/lifecycle.json").values(), *orbit_examples().values()]:
        assert namespace["error_type"](record) == error_type(record)
    assert PQ_EVENTS == set(schema["properties"]["event_name"]["enum"])
    for family, events in (("cl", CL_EVENTS), ("bandwidth", BANDWIDTH_EVENTS)):
        assert events == set(read(f"schemas/{family}.schema.json")["properties"]["event_name"]["enum"])
    for shared in ("observed_point", "closed", "admission", "publication_result", "receipt_ref"):
        assert schema["$defs"][shared] == read("schemas/cl.schema.json")["$defs"][shared]

    subprocess.run([sys.executable, str(ROOT / "tools/build_registry.py"), "--check"], check=True)
    subprocess.run([sys.executable, str(ROOT / "tools/build_spec_excerpts.py"), "--check"], check=True)
    return {
            "pq_lifecycle": lifecycle_cases,
            "wap": validate_wap(examples, validator),
            "orbit": validate_orbit(),
            "waggle": check_waggle(examples, validator, conformance),
            "failure_excerpt_execution": "passed",
            "duty_timing": validate_duties(),
            "bandwidth": validate_bandwidth(),
            "selector_contract": validate_selection(),
            "cl_readiness": validate_readiness(),
            "cl_family": validate_cl(),
            "cl_lifecycle": validate_cl_lifecycle(),
            "cl_ptc": validate_cl_ptc(),
            "cl_attestation": validate_cl_attestation(),
            "schema_version": VERSION, "schema_valid": True, "example_records_validated": len(examples),
            "saved_valid_shapes": len(shapes["valid"]), "saved_invalid_shapes_rejected": len(shapes["invalid"]),
            "otlp_protobuf_roundtrip_records": len(records), "roundtrip_body_variants": 2,
            "wire_and_envelope_negative_checks": "passed", "registry_projection_drift_check": "passed",
            "representative_lifecycle_and_arithmetic_checks": "passed",
            "metadata_valid_records": len(metadata_cases["valid"]),
            "metadata_invalid_records_rejected": len(metadata_cases["invalid"]),
            "metadata_valid_sequences": len(metadata_cases["valid_sequences"]),
            "metadata_invalid_sequences_rejected": len(metadata_cases["invalid_sequences"]),
            "bitlist_encoding_popcount_and_join_checks": "passed",
            "note": "Fixture/helper checks only. Does not certify live client hooks, Xatu ingestion, cross-client aggregate identities, SDK performance or every prose conformance case."}


def check_examples(examples, conformance):
    def by(event, field, ident):
        return next(e["data"] for e in examples if e["event_name"] == "pq." + event and e["data"][field]["id"] == ident)
    def delta(end, start):
        assert end["process_id"] == start["process_id"], "Mixed monotonic clock domains"
        return int(end["mono_ns"]) - int(start["mono_ns"])
    pub = by("aggregate_publication", "publication", "pub-1")
    rec = by("aggregate_received", "attempt", "recv-1")
    proc = by("aggregate_processed", "attempt", "recv-1")
    baseline = next(case for case in conformance["positive"] if case["name"] == "publication_and_receipt")
    assert int(rec["received"]["unix_ns"]) - int(pub["invoked"]["unix_ns"]) == int(baseline["expected_dissemination_ns"])
    assert int(rec["received"]["unix_ns"]) - int(pub["handoff"]["unix_ns"]) == int(baseline["expected_handoff_to_first_ready_ns"])
    assert delta(proc["usable"], rec["received"]) == 45_000_000
    assert delta(proc["started"], proc["submitted"]) == 15_000_000
    assert delta(proc["finished"], proc["started"]) == 20_000_000
    rejected = by("aggregate_processed", "attempt", "recv-2")
    assert rejected["outcome"] == "rejected" and rejected["usable"] == {"missing": "not_reached"}
    for ident, duration in [("committee-proof", 500_000_000), ("merge-1", 2_000_000_000), ("merge-2", 2_000_000_000)]:
        completed = by("operation_completed", "operation", ident)
        admitted = by("operation_admitted", "operation", ident)
        assert all(completed[k] == value for k, value in admitted.items())
        assert delta(completed["started"], completed["queued"]) == 50_000_000
        assert delta(completed["backend_finished"], completed["started"]) == duration
        assert delta(completed["ready"], completed["backend_finished"]) == 50_000_000
    assert by("operation_completed", "operation", "merge-2")["claims"] == {
        "input_sum": 384, "input_unique": 320, "baseline_unique": 256, "output_unique": 320, "added_unique": 64}
    keys = [(r["process_id"], r["event_seq"]) for r in examples]
    assert len(keys) == len(set(keys))
    contexts = {(r["process_id"], r["context_id"]) for r in examples if r["event_name"] == "pq.context"}
    assert all((r["process_id"], r["context_id"]) in contexts for r in examples)
    for record in examples:
        if record["event_name"] == "pq.aggregate_traffic":
            data = record["data"]
            assert len(data["buckets"]) == 10 and data["bucket_ns"] == "100000000"
            assert int(record["timestamp_unix_ns"]) - int(data["window_start"]["unix_ns"]) == 1_000_000_000


def check_lifecycle(examples, shapes, validator):
    """Exercise scoped evidence and old/new dispatch."""
    unknown, unreached = {"missing": "not_exposed"}, {"missing": "not_reached"}
    proc = next(r for r in examples if r["event_name"] == "pq.aggregate_processed")
    pub = next(r for r in examples if r["event_name"] == "pq.aggregate_publication")

    def verify(record, expected_error=None):
        validator.validate(record)
        check_metadata(record)
        assert error_type(record) == expected_error
        assert decode(ExportLogsServiceRequest.FromString(encode([record]).SerializeToString())) == [record]

    for outcome, usable in (("unknown", unknown), ("pending", unreached), ("inserted", unknown)):
        row = copy.deepcopy(proc)
        row["data"].update(pool_outcome=outcome, usable=usable, receipt_attempt=unknown)
        if outcome != "inserted":
            row["data"]["closed"]["cause"] = "interrupted"
        verify(row)
        assert check_metadata_sequence([row])["missing_receipt_ids"] == 1
        assert check_metadata_sequence([row])["unresolved_receipts"] == 0
    assert check_metadata_sequence([proc])["unresolved_receipts"] == 1
    assert check_metadata_sequence([proc])["missing_receipt_ids"] == 0

    for name, error in (("queue_drop", "queue_full"), ("deferred_pool_failure", "pool_error")):
        row = next(c["record"] for c in shapes["valid"] if c["name"] == name)
        verify(row, error)
    refused = copy.deepcopy(next(c["record"] for c in shapes["valid"] if c["name"] == "queue_drop"))
    refused["data"]["started"] = refused["data"]["closed"]["at"]
    assert not validator.is_valid(refused)
    for admission in ("pending", "not_reached"):
        row = copy.deepcopy(proc)
        row["data"]["admission"] = {"outcome": admission}
        assert not validator.is_valid(row)
    row = copy.deepcopy(proc)
    row["data"]["admission"] = {"outcome": "unknown"}
    verify(row)
    row["data"].update(outcome="unknown", finished=unknown)
    row["data"].pop("decision_stage")
    row["data"]["closed"]["cause"] = "interrupted"
    verify(row)
    row = copy.deepcopy(proc)
    row["data"].update(outcome="not_reached", reason="none", started=unreached, finished=unreached,
                       admission={"outcome":"rejected", "at":unknown, "reason":"queue_full"})
    row["data"].pop("decision_stage")
    assert not validator.is_valid(row)
    row = next(c["record"] for c in shapes["valid"] if c["name"] == "deferred_but_pool_available")
    verify(row)

    for outcome, reason, failure in (
        ("deferred", "missing_state", None), ("dropped", "queue_full", "queue_full"),
    ):
        row = copy.deepcopy(proc)
        row["data"].update(
            submitted={"missing": "not_applicable"}, admission={"outcome": "not_applicable"},
            outcome=outcome, reason=reason, pool_outcome="not_applicable",
            usable={"missing": "not_applicable"}, decision_stage="validation",
        )
        verify(row, failure)
        row["data"].update(decision_stage="precheck", started=unreached, finished=unreached)
        verify(row, failure)

    row = copy.deepcopy(pub)
    row["data"]["result"]["reason"] = "accepted_zero_recipients"
    row["data"]["recipient_count"] = 0
    verify(row)
    row["data"]["result"]["reason"] = "no_peers"
    assert not validator.is_valid(row)
    row["data"]["result"]["reason"] = "accepted_zero_recipients"
    row["data"]["message"] = {"topic": pub["data"]["message"]["topic"], "transport": "gossipsub", "missing": "not_created"}
    assert not validator.is_valid(row)

    row = copy.deepcopy(pub)
    row["data"]["invoked"] = row["data"]["result"]["at"] = unknown
    verify(row)
    row["data"]["result"]["at"] = unreached
    assert not validator.is_valid(row)
    row = copy.deepcopy(pub)
    row["data"].update(invoked=unreached, origin_dispatch=unreached, handoff=pub["data"]["invoked"],
                       result={"stage":"local", "outcome":"failed", "at":unknown, "reason":"encode_error"})
    verify(row, "encode_error")
    row = copy.deepcopy(pub)
    row["data"]["closed"]["cause"] = "interrupted"
    row["data"]["result"] = {"outcome":"unknown"}
    verify(row)
    row["data"]["result"]["at"] = unknown
    assert not validator.is_valid(row)
    wire = encode([pub])
    log = wire.resource_logs[0].scope_logs[0].log_records[0]
    log.event_name = "pq.aggregate_published"
    try:
        decode(wire)
    except ValueError:
        pass
    else:
        raise AssertionError("Old event accepted under wire 0.6")
    log.event_name = pub["event_name"]
    version = next(a for a in log.attributes if a.key == "eth.telemetry.schema_version")
    version.value.string_value = "eth.telemetry/0.5"
    try:
        decode(wire)
    except ValueError:
        pass
    else:
        raise AssertionError("Old wire version accepted under current dispatch")
    return "scoped outcomes, receipt gaps, publication states and version dispatch passed"


def check_waggle(examples, validator, conformance):
    """Exercise native identity, boundary ordering and real receipt references."""
    def verify_variant(record):
        validator.validate(record)
        check_metadata(record)
        wire = ExportLogsServiceRequest.FromString(encode([record]).SerializeToString())
        assert decode(wire) == [record]


    def shift_point(point, nanoseconds):
        return {**point, **{key: str(int(point[key]) + nanoseconds) for key in ("mono_ns", "unix_ns")}}

    records = [row for row in examples if row["context_id"].startswith("woof-")]
    origin, receiver, published, incomplete, received, processed, retry = records
    message = received["data"]["message"]
    identity = aggregate_key(receiver["data"], message)
    assert origin["data"]["client_commit"] != receiver["data"]["client_commit"]
    assert origin["service_name"] != receiver["service_name"]
    assert identity == aggregate_key(origin["data"], published["data"]["message"])
    assert aggregate_key(receiver["data"], {**message, "slot": message["slot"] + 1}) != identity
    assert aggregate_key(receiver["data"], {**message, "aggregator_index": 0}) != identity
    assert check_metadata_sequence([*reversed(records), received]) == {
        "message_keys": 1, "unresolved_receipts": 0,
        "unresolved_contexts": 0, "missing_receipt_ids": 0,
        "unavailable_acceleration_duties": 0, "unresolved_acceleration_schedules": 0,
    }
    alternate_rule = copy.deepcopy(receiver)
    alternate_rule["data"]["aggregate_transports"]["waggle"]["identity_rule"] = "woof-aggregate-id-v2"
    # This receiver accepts registered v1 records. The join includes the rule so a
    # separately registered future rule can never alias a v1 object.
    assert not validator.is_valid(alternate_rule)
    assert aggregate_key(alternate_rule["data"], message) != identity
    assert receiver["data"]["aggregate_transports"]["waggle"]["identity_rule"] == "woof-aggregate-id-v1"
    gossip_context = copy.deepcopy(receiver["data"])
    gossip_context["aggregate_transports"]["gossipsub"] = {"identity_rule": "woof-aggregate-id-v1"}
    gossip_message = {"topic": message["topic"], "transport": "gossipsub",
                      "gossip_message_id": message["woof_header_root"]}
    assert aggregate_key(gossip_context, gossip_message) != identity
    alternate_policy = copy.deepcopy(receiver)
    policy = alternate_policy["data"]["aggregate_transports"]["waggle"]["dissemination_policy"]
    policy.update(push_phase_ms=0, request_delay_ms=0)
    verify_variant(alternate_policy)
    assert aggregate_key(alternate_policy["data"], message) == identity
    assert check_metadata_sequence([alternate_policy if row is receiver else row for row in records])["message_keys"] == 1
    for value in ({"missing": "not_exposed"}, {"missing": "not_applicable"}, 2**32 - 1):
        policy["request_delay_ms"] = value
        verify_variant(alternate_policy)
    for value in (-1, 2**32, "0", 1.5, {"missing": "unknown"}, None):
        policy["request_delay_ms"] = value
        assert not validator.is_valid(alternate_policy)
    del policy["request_delay_ms"]
    assert not validator.is_valid(alternate_policy)

    assert check_metadata_sequence([received])["unresolved_contexts"] == 1
    assert check_metadata_sequence([incomplete])["unresolved_contexts"] == 1
    missing_contexts = [incomplete, received, incomplete, received, processed, published, processed]
    assert check_metadata_sequence(missing_contexts)["unresolved_contexts"] == 4
    assert check_metadata_sequence([*missing_contexts, receiver])["unresolved_contexts"] == 1
    assert check_metadata_sequence([*missing_contexts, receiver, origin])["unresolved_contexts"] == 0

    expected = next(case for case in conformance["positive"] if case["name"] == "waggle_complete_delivery")
    for event, count in (
        ("aggregate_receive_incomplete", expected["expected_terminal_incomplete_trackers"]),
        ("aggregate_received", expected["expected_complete_deliveries"]),
        ("aggregate_processed", expected["expected_processing_attempts"]),
    ):
        assert sum(row["event_name"] == f"pq.{event}" for row in records) == count
    pub = published["data"]
    assert int(pub["result"]["at"]["mono_ns"]) < int(pub["origin_dispatch"]["mono_ns"])
    first_ready_ns = min(int(row["data"]["reconstruction_ready"]["unix_ns"]) for row in (incomplete, received))
    handoff_to_ready = first_ready_ns - int(pub["handoff"]["unix_ns"])
    assert str(handoff_to_ready) == expected["expected_handoff_to_first_ready_ns"]
    handoff_to_complete = int(received["timestamp_unix_ns"]) - int(pub["handoff"]["unix_ns"])
    complete_to_usable = int(processed["data"]["usable"]["mono_ns"]) - int(received["data"]["received"]["mono_ns"])
    assert str(handoff_to_complete) == expected["expected_handoff_to_complete_receipt_ns"]
    assert str(complete_to_usable) == expected["expected_complete_receipt_to_usable_ns"]
    assert int(processed["data"]["admission"]["at"]["mono_ns"]) < int(received["data"]["received"]["mono_ns"])
    assert retry["data"]["attempt"] != received["data"]["attempt"] == retry["data"]["receipt_attempt"]
    assert error_type(incomplete) == "assembly_error"
    assert check_metadata_sequence([origin, receiver, published, incomplete, retry])["unresolved_receipts"] == 1

    accepted_only = copy.deepcopy(published)
    accepted_only["data"]["origin_dispatch"] = {"missing": "not_reached"}
    validator.validate(accepted_only)
    check_metadata(accepted_only)
    accepted_only["data"]["closed"]["cause"] = "expired"
    validator.validate(accepted_only)
    check_metadata(accepted_only)
    dispatch_first = copy.deepcopy(published)
    dispatch_first["data"]["result"]["at"], dispatch_first["data"]["origin_dispatch"] = (
        pub["origin_dispatch"], pub["result"]["at"],
    )
    validator.validate(dispatch_first)
    check_metadata(dispatch_first)

    expired = copy.deepcopy(incomplete)
    expired["data"].update(outcome="expired", reason="timeout",
                           reconstruction_ready={"missing": "not_reached"})
    expired["data"]["waggle_progress"] = {
        "format": "woof_all_64_v1", "header_ready": {"missing": "not_reached"},
        "first_valid_piece": {"missing": "not_reached"}, "piece_offsets_us": [PIECE_NOT_RETAINED] * 64,
    }
    verify_variant(expired)
    assert error_type(expired) == "timeout"
    partial = copy.deepcopy(expired)
    partial_progress = partial["data"]["waggle_progress"]
    full_progress = incomplete["data"]["waggle_progress"]
    partial_progress.update(header_ready=full_progress["header_ready"],
                            first_valid_piece=full_progress["first_valid_piece"])
    partial_progress["piece_offsets_us"][9] = 0
    partial_progress["piece_offsets_us"][16] = 0
    verify_variant(partial)
    simultaneous = copy.deepcopy(received)
    progress = simultaneous["data"]["waggle_progress"]
    progress["piece_offsets_us"] = [0] * 64
    progress["header_ready"] = progress["first_valid_piece"]
    simultaneous["data"]["reconstruction_ready"] = progress["first_valid_piece"]
    verify_variant(simultaneous)
    rounded = copy.deepcopy(received)
    rounded["data"]["reconstruction_ready"] = shift_point(received["data"]["reconstruction_ready"], 999)
    rounded["data"]["waggle_progress"]["header_ready"] = {"missing": "not_exposed"}
    verify_variant(rounded)
    unknown_ready = copy.deepcopy(incomplete)
    unknown_ready["data"]["reconstruction_ready"] = {"missing": "not_exposed"}
    verify_variant(unknown_ready)
    unsampled = copy.deepcopy(incomplete)
    del unsampled["data"]["waggle_progress"]
    verify_variant(unsampled)
    assert unsampled["data"]["reconstruction_ready"] == incomplete["data"]["reconstruction_ready"]
    stale = copy.deepcopy(published)
    stale["data"].update(origin_dispatch={"missing": "not_reached"},
                         result={"outcome": "suppressed", "stage": "network",
                                 "reason": "stale", "at": pub["result"]["at"]})
    verify_variant(stale)
    no_topic = copy.deepcopy(published)
    no_topic["data"].update(invoked={"missing": "not_reached"}, origin_dispatch={"missing": "not_reached"},
                            result={"outcome": "failed", "stage": "local", "reason": "no_topic", "at": pub["result"]["at"]},
                            handoff_admission={"outcome": "rejected", "at": pub["handoff_admission"]["at"],
                                               "reason": "other"})
    verify_variant(no_topic)
    assert error_type(no_topic) == "no_topic"

    invalid_messages = [
        {**message, "gossip_message_id": message["woof_header_root"]},
        {**message, "woof_header_root": "0xaabb"},
        {**message, "woof_header_root": message["woof_header_root"] + "\n"},
        {**message, "transport": "gossipsub"},
        {"topic": message["topic"], "gossip_id": "0xaabb"},
    ]
    for bad_message in invalid_messages:
        bad = copy.deepcopy(received)
        bad["data"]["message"] = bad_message
        assert not validator.is_valid(bad), bad_message

    def reject(row, replacement, diagnosis):
        validator.validate(replacement)
        changed = [replacement if item is row else item for item in records]
        try:
            check_metadata_sequence(changed)
        except ValueError as error:
            assert diagnosis in str(error), str(error)
        else:
            raise AssertionError(f"Expected {diagnosis}")

    wrong_scope = copy.deepcopy(receiver)
    wrong_scope["data"]["aggregate_transports"] = {}
    reject(receiver, wrong_scope, "missing from its context")
    unavailable_readiness = copy.deepcopy(receiver)
    unavailable_readiness["data"]["aggregate_transports"]["waggle"]["reconstruction"]["coverage"] = "not_exposed"
    reject(receiver, unavailable_readiness, "readiness conflicts")
    unavailable_progress = copy.deepcopy(receiver)
    hook = unavailable_progress["data"]["aggregate_transports"]["waggle"]["piece_progress"]
    hook["coverage"] = "disabled"
    del hook["format"]
    reject(receiver, unavailable_progress, "Piece progress conflicts")
    false_coverage = copy.deepcopy(receiver)
    false_coverage["data"]["aggregate_transports"]["waggle"]["incomplete_receive"]["coverage"] = "not_exposed"
    reject(receiver, false_coverage, "conflicts with declared coverage")
    early_send = copy.deepcopy(published)
    early_send["data"]["origin_dispatch"] = pub["handoff"]
    reject(published, early_send, "Reversed monotonic boundaries")
    early_verify = copy.deepcopy(processed)
    early_verify["data"]["started"] = processed["data"]["admission"]["at"]
    reject(processed, early_verify, "Reversed monotonic boundaries")
    for outcome in (incomplete, received):
        fabricated_receipt = copy.deepcopy(retry)
        fabricated_receipt["data"]["receipt_attempt"] = outcome["data"]["tracking"]
        reject(retry, fabricated_receipt, "references a receive tracker")
    duplicated_close = copy.deepcopy(received)
    duplicated_close["data"]["tracking"] = incomplete["data"]["tracking"]
    reject(received, duplicated_close, "Repeated receive tracker closure")
    late_ready = copy.deepcopy(received)
    late_ready["data"]["reconstruction_ready"] = processed["data"]["usable"]
    reject(received, late_ready, "Readiness follows receive closure")
    failed_before_ready = copy.deepcopy(incomplete)
    failed_before_ready["data"]["reconstruction_ready"] = {"missing": "not_reached"}
    reject(incomplete, failed_before_ready, "Assembly failure requires reachable readiness")
    missing_piece = copy.deepcopy(received)
    missing_piece["data"]["waggle_progress"]["piece_offsets_us"][17] = PIECE_NOT_RETAINED
    reject(received, missing_piece, "requires all indexed pieces")
    late_piece = copy.deepcopy(incomplete)
    late_piece["data"]["waggle_progress"]["piece_offsets_us"][17] += 1
    reject(incomplete, late_piece, "disagrees with final retained piece offset")
    falsely_simultaneous = copy.deepcopy(received)
    falsely_simultaneous["data"]["waggle_progress"]["piece_offsets_us"] = [0] * 64
    reject(received, falsely_simultaneous, "disagrees with final retained piece offset")
    delayed_ready = copy.deepcopy(rounded)
    delayed_ready["data"]["reconstruction_ready"] = shift_point(received["data"]["reconstruction_ready"], 1000)
    reject(received, delayed_ready, "disagrees with final retained piece offset")
    late_header = copy.deepcopy(received)
    late_header["data"]["waggle_progress"]["header_ready"] = shift_point(
        received["data"]["waggle_progress"]["first_valid_piece"], 1,
    )
    reject(received, late_header, "Reversed piece progress boundaries")
    wrong_clock = copy.deepcopy(received)
    wrong_clock["data"]["waggle_progress"]["first_valid_piece"]["process_id"] = origin["process_id"]
    reject(received, wrong_clock, "Piece progress clock is not the tracker")
    missing_header = copy.deepcopy(received)
    missing_header["data"]["waggle_progress"]["header_ready"] = {"missing": "not_reached"}
    reject(received, missing_header, "require a validated header")
    incomplete_vector = copy.deepcopy(received)
    incomplete_vector["data"]["waggle_progress"]["piece_offsets_us"].pop()
    assert not validator.is_valid(incomplete_vector)
    overflow_vector = copy.deepcopy(received)
    overflow_vector["data"]["waggle_progress"]["piece_offsets_us"][17] = PIECE_NOT_RETAINED + 1
    assert not validator.is_valid(overflow_vector)
    suppressed_dispatch = copy.deepcopy(stale)
    suppressed_dispatch["data"]["origin_dispatch"] = pub["origin_dispatch"]
    reject(published, suppressed_dispatch, "Suppressed publication cannot have origin dispatch")
    conflicting_retry = copy.deepcopy(retry)
    conflicting_retry["data"]["message"]["woof_header_root"] = "0x" + "cd" * 32
    reject(retry, conflicting_retry, "receipt/message mismatch")
    guessed_size = copy.deepcopy(processed)
    guessed_size["data"]["sizes"]["compressed_payload_bytes"] = 100
    reject(processed, guessed_size, "no whole GossipSub compressed_payload_bytes")
    return "canonical identity, effective policy, context coverage, readiness precision and receipt retries passed"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-result", action="store_true")
    args = parser.parse_args()
    result = validate()
    if args.write_result:
        (ROOT / "tests/validation.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
