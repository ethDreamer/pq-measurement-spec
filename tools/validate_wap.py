"""Build small WAP cases on the shared WOOF examples, including incomplete pulls."""
from copy import deepcopy

from jsonschema import ValidationError

from event_selection import select_pq_record
from metadata import check_metadata, check_metadata_sequence
from otlp import ExportLogsServiceRequest, decode, encode
from wap import NEVER


def wap_examples(examples):
    origin, receiver, _, incomplete, complete, *_ = deepcopy(
        [r for r in examples if r["context_id"].startswith("woof-")])
    for row in (origin, receiver, incomplete, complete):
        row["context_id"] = "wap-" + row["context_id"]
        row["event_seq"] += 100
    for context in (origin, receiver):
        data = context["data"]
        data["aggregate_transports"]["waggle"]["dissemination_policy"] = {
            "push_phase_ms": 0, "request_delay_ms": 0}
        data["wap"] = {
            "requests": {"coverage": "observed", "description": "Fixture tracker, all pulls selected."},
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
    duty = dict(receiver, event_name="pq.duty_completed", event_seq=104,
                timestamp_unix_ns=point(receiver, 400)["unix_ns"], data={
                    "duty": {"process_id": receiver["process_id"], "id": "later-wave"},
                    "kind": "committee", "slot": 1000, "revision": 0, "outcome": "suppressed",
                    "reason": "already_covered", "collection_closed": point(receiver, 150),
                    "terminal": point(receiver, 400), "wap_suppression": {
                        "checked": point(receiver, 375), "decision": "suppress",
                        "covering_message": complete["data"]["message"]}})
    return [origin, receiver, incomplete, complete, service, duty]


def validate_wap(examples, validator):
    rows = wap_examples(examples)
    _, receiver, incomplete, complete, service, duty = rows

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
    assert check_metadata_sequence([complete, service, duty])["unresolved_contexts"] == 3

    partial = deepcopy(incomplete)
    req = partial["data"]["wap_requests"]
    req["first_available_us"] = {"missing": "not_exposed"}
    req["first_write_us"][1] = NEVER  # admitted, never flushed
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
    for hook, row in (("requests", complete), ("service", service), ("suppression", duty)):
        context = deepcopy(next(r for r in rows[:2] if r["process_id"] == row["process_id"]))
        context["data"]["wap"][hook]["coverage"] = "not_exposed"
        try:
            check_metadata_sequence([row, context])
        except ValueError:
            continue
        raise AssertionError(f"WAP hook conflict accepted: {hook}")
    return {"records": len(rows), "invalid_cases_rejected": len(cases) + 3}
