"""Build small WAP cases on the shared WOOF examples, including incomplete pulls."""
from copy import deepcopy

from jsonschema import ValidationError

from event_selection import select_pq_record
from metadata import check_metadata, check_metadata_sequence
from otlp import ExportLogsServiceRequest, decode, encode
from validate_wap_acceleration import validate_wap_acceleration
from wap import NEVER


def wap_examples(examples):
    origin, receiver, _, incomplete, complete, processed, _ = deepcopy(
        [r for r in examples if r["context_id"].startswith("woof-")])
    for row in (origin, receiver, incomplete, complete, processed):
        row["context_id"] = "wap-" + row["context_id"]
        row["event_seq"] += 100
    for context in (origin, receiver):
        data = context["data"]
        data["aggregate_transports"]["waggle"]["dissemination_policy"] = {
            "push_phase_ms": 0, "request_delay_ms": 0}
        data["wap"] = {
            "requests": {"coverage": "observed", "description": "Fixture tracker, all pulls selected."},
            "request_writes": {"coverage": "observed", "description": "Final frame flush."},
            "suppression_ready": {"coverage": "observed", "description": "Verified coverage cache update."},
            "suppression": {"coverage": "observed", "description": "Final coverage query."},
            "service": {"coverage": "observed", "description": "All fixture bitmaps, shared trace tag."},
        }

    def point(row, ms):
        return {"process_id": row["process_id"], "mono_ns": str(ms * 10**6),
                "unix_ns": str(1800000010000000000 + ms * 10**6)}

    tag = "0x" + "ab" * 16
    for row, start in ((incomplete, 160), (complete, 225)):
        row["data"]["wap_requests"] = {
            "started": point(row, start), "sample": "ordinary" if row is incomplete else "both",
            "first_available_us": [0, 1000] + [NEVER] * 62,
            "first_request_us": [2000, 2000] + [NEVER] * 62,
            "first_write_us": [3000, 3000] + [NEVER] * 62,
            "providers_at_request": [1, 2] + [0] * 62,
            "retries": [0] * 64, "timeouts": [0] * 64,
        }
    incomplete["data"]["wap_requests"]["timeouts"][1] = 1
    incomplete["data"]["wap_requests"]["retries"][1] = 1
    complete["data"]["wap_requests"]["first_write_tags"] = [tag, tag] + [""] * 62
    service = dict(origin, event_name="pq.wap_service", event_seq=102,
                   timestamp_unix_ns=point(origin, 232)["unix_ns"], data={
                       "message": complete["data"]["message"], "request_tag": tag,
                       "request_received": point(origin, 230), "requested_indices": [0, 1],
                       "response_offsets_us": [1000, NEVER], "terminal": point(origin, 232)})
    # Cache update during verification, before the validation return and pool insertion.
    processed["data"]["wap_suppression_ready"] = point(receiver, 324)
    duty = dict(receiver, event_name="pq.duty_completed", event_seq=105,
                timestamp_unix_ns=point(receiver, 400)["unix_ns"], data={
                    "duty": {"process_id": receiver["process_id"], "id": "later-wave"},
                    "kind": "committee", "slot": 1000, "revision": 0, "outcome": "suppressed",
                    "reason": "already_covered", "collection_closed": point(receiver, 150),
                    "terminal": point(receiver, 400), "wap_suppression": {
                        "checked": point(receiver, 375), "decision": "suppress",
                        "covering_message": complete["data"]["message"]}})
    return [origin, receiver, incomplete, complete, service, duty, processed]


def validate_wap(examples, validator):
    rows = wap_examples(examples)
    _, receiver, incomplete, complete, service, duty, processed = rows

    def verify(row):
        validator.validate(row)
        check_metadata(row)
        wire = encode([row]).SerializeToString()
        assert decode(ExportLogsServiceRequest.FromString(wire)) == [row]
        return len(wire)

    for row in rows:
        verify(row)
        assert select_pq_record({"pq", "wap"}, row) and not select_pq_record({"pq"}, row)
    assert all(select_pq_record({"pq"}, row) for row in examples)
    assert not check_metadata_sequence([*reversed(rows), service])["unresolved_contexts"]
    assert check_metadata_sequence([complete, service, duty, processed])["unresolved_contexts"] == 4

    native, no_write, cache, suppressed = deepcopy([receiver, complete, processed, duty])
    for key in ("request_writes", "service"):
        native["data"]["wap"][key] = {"coverage": "disabled", "description": "No transport hooks enabled."}
    for key in ("first_write_us", "first_write_tags"):
        del no_write["data"]["wap_requests"][key]
    del suppressed["data"]["wap_suppression"]["covering_message"]  # Boolean cache check.
    # An update can be visible even if pool insertion fails.
    cache["data"].update(pool_outcome="error", pool_reason="pool_error", usable={"missing": "not_reached"})
    for row in (native, no_write, cache, suppressed):
        verify(row)
    check_metadata_sequence([suppressed, cache, no_write, native])
    for reason in ("not_reached", "not_exposed", "not_applicable"):
        missing = deepcopy(processed)
        missing["data"]["wap_suppression_ready"] = {"missing": reason}
        verify(missing)
    later = deepcopy(processed)
    later["data"]["wap_suppression_ready"] = later["data"]["usable"]
    verify(later)  # A client may check the production pool itself.
    partial = deepcopy(incomplete)
    req = partial["data"]["wap_requests"]
    req["first_available_us"] = {"missing": "not_exposed"}
    req["first_write_us"][1] = NEVER  # admitted, never flushed
    req["timeouts"][0] = 1  # Expiry with no later admission.
    verify(partial)
    req["timeouts"][1] = 0  # Provider switch without expiry.
    verify(partial)
    proceed = deepcopy(next(r for r in examples if r["event_name"] == "pq.duty_completed"
                            and r["data"]["outcome"] == "published" and r["data"]["kind"] == "committee"))
    proceed["data"]["wap_suppression"] = {"checked": proceed["data"]["published_at"], "decision": "proceed"}
    verify(proceed)
    cross_process = deepcopy(duty)
    cross_process["data"]["wap_suppression"]["checked"].update(
        process_id=service["process_id"], mono_ns="9000000000")
    verify(cross_process)  # No cross-process monotonic subtraction.
    pushed = deepcopy(complete)
    push = pushed["data"]["wap_requests"]
    del push["first_write_tags"]
    for field in ("first_request_us", "first_write_us", "first_available_us"):
        push[field] = [NEVER] * 64
    push["providers_at_request"] = [0] * 64
    verify(pushed)
    unpaired = deepcopy(service)
    del unpaired["data"]["request_tag"]
    verify(unpaired)

    gossip = next(r["data"]["message"] for r in examples if r["event_name"] == "pq.aggregate_received"
                  and r["data"]["message"]["transport"] == "gossipsub")
    cases = [
        (processed, "message", gossip),
        (processed, "wap_suppression_ready.mono_ns", "304999999"),
        (processed, "wap_suppression_ready.mono_ns", "334000001"),
        (processed, "wap_suppression_ready", {"missing": "unknown"}),
        (processed, "admission", {"outcome": "not_reached"}),
        (complete, "wap_requests.first_write_us", None),  # Tags require writes.
        (complete, "wap_requests.first_write_us", {"missing": "not_exposed"}),
        (receiver, "wap.requests.coverage", "disabled"),
        (complete, "message", gossip),
        (service, "message", gossip),
        (duty, "wap_suppression.covering_message", gossip),
        (complete, "wap_requests.first_request_us", {"missing": "not_exposed"}),
        (complete, "wap_requests.first_request_us.0", NEVER),
        (complete, "wap_requests.providers_at_request.0", 65536),
        (complete, "wap_requests.first_request_us", [0] * 63),
        (complete, "wap_requests.first_available_us.0", NEVER + 1),
        (complete, "wap_requests.first_write_us.0", 1000),
        (complete, "wap_requests.first_write_us.0", NEVER),
        (complete, "wap_requests.first_write_us.2", 5000),
        (complete, "wap_requests.started.process_id", service["process_id"]),
        (complete, "wap_requests.started.mono_ns", "299000000"),
        (incomplete, "wap_requests.first_available_us.1", 110001),
        (incomplete, "wap_requests.providers_at_request.2", 1),
        (incomplete, "wap_requests.timeouts.1", 3),
        (incomplete, "wap_requests.retries.1", -1),
        (incomplete, "waggle_progress", None),
        (duty, "wap_suppression.checked.mono_ns", "400000001"),
        (duty, "wap_suppression.covering_message.slot", 1001),
        (duty, "wap_suppression.decision", "proceed"),
        (proceed, "wap_suppression.decision", "suppress"),
        (service, "response_offsets_us", [0]),
        (service, "response_offsets_us.1", 2001),
        (service, "requested_indices", [1, 0]),
        (service, "requested_indices", [1, 1]),
        (service, "request_received.process_id", receiver["process_id"]),
        (service, "request_tag", "peer-id"),
        (receiver, "aggregate_transports.waggle.piece_progress.coverage", "disabled"),
    ]
    for source, path, value in cases:
        row = deepcopy(source)
        target = row["data"]
        *keys, field = path.split(".")
        for key in keys:
            target = target[key]
        if value is None:
            del target[field]
        else:
            target[int(field) if field.isdigit() else field] = value
        try:
            verify(row)
        except (ValueError, ValidationError):
            continue
        raise AssertionError(f"Invalid WAP case accepted: {path}")
    no_hook = deepcopy(native)
    no_hook["data"]["wap"]["request_writes"]["coverage"] = "not_exposed"
    unavailable = deepcopy(no_write)
    unavailable["data"]["wap_requests"]["first_write_us"] = {"missing": "not_exposed"}
    verify(unavailable)
    check_metadata_sequence([no_hook, unavailable])
    conflicts = [
        [unavailable, native],
        [complete, native],  # Undeclared stream writes.
        [no_write, receiver],  # Declared write observation omitted.
    ]
    bare = deepcopy(processed)
    del bare["data"]["wap_suppression_ready"]
    conflicts.append([bare, receiver])
    for hook, row in (("requests", no_write), ("service", service), ("suppression", duty),
                      ("suppression_ready", processed)):
        context = deepcopy(next(r for r in [rows[0], native] if r["process_id"] == row["process_id"]))
        context["data"]["wap"][hook]["coverage"] = "not_exposed"
        verify(context)
        conflicts.append([row, context])
    for sequence in conflicts:
        try:
            check_metadata_sequence(sequence)
        except ValueError:
            continue
        raise AssertionError(f"WAP context conflict accepted: {sequence[0]['event_name']}")
    return {"records": len(rows), "invalid_cases_rejected": len(cases) + len(conflicts),
            "acceleration": validate_wap_acceleration(rows, verify)}
