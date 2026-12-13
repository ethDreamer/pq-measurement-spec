"""Covering-proof acceleration examples and lifecycle checks."""
from copy import deepcopy

from jsonschema import ValidationError

from event_selection import select_pq_record
from metadata import check_metadata_sequence
from wap import NEVER

ZERO_MASK = "0x0000000000000000"
UNEXPOSED = {"missing": "not_exposed"}


def vector(values):
    result = [0] * 64
    for index, value in values.items():
        result[index] = value
    return result


def advance(point, ms):
    return {**point, **{clock: str(int(point[clock]) + ms * 10**6) for clock in ("mono_ns", "unix_ns")}}


def wap_acceleration_examples(wap_rows):
    _, context, stalled, complete, _, checked, _ = deepcopy(wap_rows)
    for row in (context, stalled, complete, checked):
        row["context_id"] += "-acceleration"
        row["event_seq"] += 200
    context["data"]["wap"]["acceleration"] = {
        "coverage": "observed", "strategies": ["baseline", "parallel", "redundant", "hedged"],
        "description": "Verified covering header for the known local committee before its cutoff. "
                       "Same trigger for every arm; assign the arm at tracker creation. "
                       "Snapshot ads before capacity. Close the episode at the first native end.",
    }
    checking_context = deepcopy(context)
    checking_context["process_id"] = "66666666-6666-4666-8666-666666666666"
    checked["process_id"] = checking_context["process_id"]
    for point in (checked["data"]["terminal"], checked["data"]["collection_closed"],
                  checked["data"]["wap_suppression"]["checked"]):
        point["process_id"] = checked["process_id"]

    ref = {"process_id": "55555555-5555-4555-8555-555555555555", "id": "committee-duty-27"}
    checked["data"].update(duty=ref, revision=1)
    header = complete["data"]["waggle_progress"]["header_ready"]
    known = dict(advance(header, 1), process_id=ref["process_id"], mono_ns="1200000000")
    schedule = dict(context, process_id=ref["process_id"], service_name="lighthouse-vc",
                    event_name="pq.duty_scheduled", event_seq=0, timestamp_unix_ns=known["unix_ns"], data={
                        "duty": ref, "kind": "committee", "slot": 1000, "revision": 1, "known": known,
                        "collection_unix_ns": advance(known, 50)["unix_ns"],
                        "scheduled_publish_unix_ns": advance(known, 130)["unix_ns"],
                        "committee_index": 2, "committee_members": 32, "committees_per_slot": 4})
    requests = complete["data"]["wap_requests"]
    for field, values in (
        ("first_available_us", {0: 0, 1: 1000, 63: 11000}),
        ("first_request_us", {0: 9500, 1: 12000, 63: 12000}),
        ("first_write_us", {0: 9600, 1: 13000}),
    ):
        requests[field] = [values.get(i, NEVER) for i in range(64)]
    requests["providers_at_request"] = vector({0: 1, 1: 2, 63: 2})
    requests["retries"][1] = 1  # Same piece admitted to another peer while the first is outstanding.
    del requests["first_write_tags"]
    complete["data"]["wap_acceleration"] = {
        "strategy": "hedged", "duty": ref, "duty_revision": 1, "committee_index": 2,
        "eligible_at": dict(header), "activated_at": advance(header, 2),
        "ended_at": dict(complete["data"]["reconstruction_ready"]), "termination": "complete",
        "max_outstanding_per_peer": 4, "pieces_remaining": 64, "pieces_remaining_at_activation": 61,
        "max_provider_coverage_at_eligibility": 40, "max_provider_coverage_at_activation": 37,
        "accelerated_requests": "0x0200000000000080", "redundant_requests": "0x0200000000000000",
        "distinct_providers_used": 2, "first_request_batch_size": vector({0: 1, 1: 2, 63: 2}),
        "advertising_providers": vector({0: 1, 1: 3, 63: 3}),
        "max_concurrent_requests": vector({0: 1, 1: 2, 63: 1}),
    }

    baseline = deepcopy(complete)
    baseline["event_seq"] += 10
    baseline["data"]["tracking"]["id"] += "-baseline"
    baseline["data"]["attempt"]["id"] += "-baseline"
    baseline["data"]["message"]["woof_header_root"] = "0x" + "cd" * 32
    baseline["data"]["wap_requests"]["sample"] = "duty"
    baseline["data"]["wap_requests"]["retries"][1] = 0
    control = baseline["data"]["wap_acceleration"]
    for field in ("activated_at", "pieces_remaining_at_activation", "max_provider_coverage_at_activation"):
        del control[field]
    control.update(strategy="baseline", max_outstanding_per_peer=1, distinct_providers_used=0,
                   accelerated_requests=ZERO_MASK, redundant_requests=ZERO_MASK,
                   first_request_batch_size=vector({0: 1, 1: 1, 63: 1}),
                   max_concurrent_requests=vector({0: 1, 1: 1, 63: 1}))

    data = stalled["data"]
    data["wap_requests"]["sample"] = "duty"
    data["outcome"], data["reason"] = "expired", "timeout"
    data["reconstruction_ready"] = {"missing": "not_reached"}
    data["waggle_progress"]["piece_offsets_us"][17] = NEVER
    header = data["waggle_progress"]["header_ready"]
    data["wap_acceleration"] = {
        "strategy": "parallel", "duty": UNEXPOSED, "committee_index": 2, "eligible_at": dict(header),
        "ended_at": advance(header, 11), "termination": "deadline", "max_outstanding_per_peer": 8,
        "pieces_remaining": 64, "max_provider_coverage_at_eligibility": 0,
        "accelerated_requests": ZERO_MASK, "redundant_requests": ZERO_MASK, "distinct_providers_used": 0,
        "first_request_batch_size": UNEXPOSED, "advertising_providers": UNEXPOSED,
        "max_concurrent_requests": vector({0: 1, 1: 1}),
    }
    return dict(context=context, checking_context=checking_context, schedule=schedule,
                baseline=baseline, complete=complete, stalled=stalled, checked=checked)


def validate_wap_acceleration(wap_rows, verify):
    rows = wap_acceleration_examples(wap_rows)
    context, checking_context, schedule, baseline, complete, stalled, checked = rows.values()

    def changed(source, path, value):
        row = deepcopy(source)
        *steps, field = path.split(".")
        target = row
        for step in steps:
            target = target[step]
        if value is None:
            del target[field]
        else:
            target[int(field) if field.isdigit() else field] = value
        return row

    for row in rows.values():
        verify(row)
    assert all(select_pq_record({"pq", "wap"}, row) and not select_pq_record({"pq"}, row)
               for row in (context, complete, baseline, stalled))
    joined = check_metadata_sequence([*reversed(rows.values()), complete])
    assert joined["unavailable_acceleration_duties"] == 1
    assert joined["unresolved_acceleration_schedules"] == 0
    assert joined["unresolved_contexts"] == 0
    assert check_metadata_sequence([complete, stalled])["unresolved_acceleration_schedules"] == 1

    acceleration = "data.wap_acceleration"
    diagnostics = complete["data"]["wap_acceleration"]
    same_tick = deepcopy(complete)
    same_tick["data"]["wap_acceleration"].update(
        activated_at=same_tick["data"]["waggle_progress"]["first_valid_piece"],
        pieces_remaining_at_activation=62,
    )
    verify(same_tick)
    # Piece 63 was retained 40,800 us after the first piece, 50,800 us after tracker creation.
    separate_batches = changed(complete, acceleration + ".first_request_batch_size", vector({0: 1, 1: 1, 63: 1}))
    verify(changed(separate_batches, "data.wap_requests.first_request_us.63", 50800))
    no_ready = changed(complete, "data.reconstruction_ready", UNEXPOSED)
    no_ready["data"]["wap_acceleration"]["termination"] = "deadline"
    verify(no_ready)  # Native order is unresolved within the same microsecond.
    no_admission = deepcopy(complete)
    no_admission["data"]["wap_acceleration"].update(
        strategy="redundant", accelerated_requests=ZERO_MASK, redundant_requests=ZERO_MASK,
        distinct_providers_used=0, max_provider_coverage_at_activation=UNEXPOSED,
    )
    verify(no_admission)
    for reason in ("superseded", "cancelled", "ineligible", "tracker_closed"):
        row = changed(stalled, acceleration + ".termination", reason)
        if reason == "tracker_closed":
            row["data"]["wap_acceleration"]["ended_at"] = stalled["data"]["terminal"]
        verify(row)
    failure = deepcopy(wap_rows[2])
    control = deepcopy(stalled["data"]["wap_acceleration"])
    control.update(termination="complete", ended_at=failure["data"]["reconstruction_ready"])
    failure["data"]["wap_requests"]["sample"] = "both"
    failure["data"]["wap_acceleration"] = control
    verify(failure)  # Final piece retention does not imply successful assembly or delivery.

    malformed = [
        (complete, "data.wap_requests", None),
        (complete, "data.wap_requests.sample", "ordinary"),
        (complete, acceleration + ".strategy", "baseline"),
        (baseline, acceleration + ".distinct_providers_used", 1),
        (baseline, acceleration + ".pieces_remaining_at_activation", 61),
        (stalled, acceleration + ".duty_revision", 0),
        (complete, acceleration + ".duty_revision", None),
        (complete, acceleration + ".eligible_at.mono_ns", "233999999"),
        (complete, acceleration + ".activated_at.process_id", schedule["process_id"]),
        (complete, acceleration + ".activated_at.mono_ns", "233999999"),
        (complete, acceleration + ".ended_at.mono_ns", "300000001"),
        (complete, acceleration + ".ended_at.mono_ns", "294999999"),
        (no_ready, acceleration + ".ended_at.mono_ns", "295001000"),
        (separate_batches, "data.wap_requests.first_request_us.63", 50801),
        (stalled, acceleration + ".termination", "complete"),
        (stalled, acceleration + ".termination", "tracker_closed"),
        (complete, acceleration + ".pieces_remaining", 63),
        (stalled, acceleration + ".pieces_remaining", 1),
        (complete, acceleration + ".pieces_remaining_at_activation", 60),
        (complete, acceleration + ".pieces_remaining_at_activation", 62),
        (complete, acceleration + ".max_provider_coverage_at_eligibility", {"missing": "unknown"}),
        (complete, acceleration + ".max_provider_coverage_at_activation", 62),
        (complete, acceleration + ".redundant_requests", "0x0100000000000000"),
        (complete, acceleration + ".accelerated_requests", "0x020000000000000A"),
        (complete, acceleration + ".accelerated_requests", "0x0200000000000000\n"),
        (complete, acceleration + ".accelerated_requests", "0x0600000000000080"),
        (complete, acceleration + ".accelerated_requests", "0x0300000000000080"),
        (complete, acceleration + ".distinct_providers_used", 4),
        (complete, acceleration + ".first_request_batch_size.1", 4),
        (complete, acceleration + ".first_request_batch_size.2", 1),
        (complete, acceleration + ".advertising_providers.1", 1),
        (complete, acceleration + ".max_concurrent_requests", [0] * 63),
        (complete, acceleration + ".max_concurrent_requests.2", 1),
        (complete, acceleration + ".max_concurrent_requests.1", 1),
        (complete, acceleration + ".max_concurrent_requests.1", 3),
        (complete, acceleration + ".peer_id", "peer-identity"),
        (context, "data.wap.acceleration.strategies", ["baseline", "baseline"]),
        (context, "data.wap.acceleration.strategies", None),
        (context, "data.wap.requests.coverage", "not_exposed"),
    ]
    for row, path, value in malformed:
        try:
            verify(changed(row, path, value))
        except (ValueError, ValidationError):
            continue
        raise AssertionError(f"Invalid acceleration shape or lifecycle accepted: {path}, {value}")

    conflicts = [
        [complete, changed(context, "data.wap.acceleration", None)],
        [complete, changed(context, "data.wap.acceleration.strategies", ["baseline"])],
        [complete, changed(schedule, "data.committee_index", diagnostics["committee_index"] + 1)],
        [complete, changed(schedule, "data.slot", 1001)],
        [complete, changed(checked, "node_id", "unrelated-node"), checking_context],
    ]
    for sequence in conflicts:
        try:
            check_metadata_sequence(sequence)
        except ValueError:
            continue
        raise AssertionError("Conflicting acceleration context or duty accepted")
    other_revision = changed(schedule, "data.revision", 2)
    assert check_metadata_sequence([complete, other_revision])["unresolved_acceleration_schedules"] == 1
    return {"roundtrip_records": len(rows),
            "invalid_cases_rejected": len(malformed) + len(conflicts)}
