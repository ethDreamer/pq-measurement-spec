"""Attestation sampling, receipt identities and effective subscription history."""
from copy import deepcopy
import json
from pathlib import Path

from jsonschema import ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from cl import VALIDATOR, check_sequence
from event_selection import select_cl_record
from otlp import decode, encode
from reference.cl_attestation import subscription_intervals
from reference.cl_lifecycle import (
    ATTESTATION_OBSERVATION_KEY_LIMIT, SINGLE_ATTESTATION, ObservationScope,
    observe_delivery, observation_key,
)
from reference.cl_sampling import measured_slot, parse_slot_sampling

ROOT = Path(__file__).resolve().parents[1]
MISSING = {"missing": "not_exposed"}


def reject(records, reason):
    try:
        check_sequence(records)
    except (ValueError, ValidationError) as error:
        assert reason in str(error), error
    else:
        raise AssertionError(reason)


def check_sampling_context(context):
    sampling = context["data"]["attestation_sampling"]
    assert sampling == {"slots_per_epoch": 32, "slot_positions": [4, 8, 16, 24]}
    invalid = deepcopy(context)
    del invalid["data"]["attestation_sampling"]
    assert not VALIDATOR.is_valid(invalid)
    legacy = deepcopy(context)
    legacy["data"]["attestation_sampling"] = {
        "slots_per_epoch": 32, "slots_sampled": 4, "seed": "0x" + "ab" * 32,
    }
    assert not VALIDATOR.is_valid(legacy)  # Dispatch this context to registry 0.15.0.

    invalid = deepcopy(context)
    invalid_sampling = invalid["data"]["attestation_sampling"]
    for positions in ([], [4, 4], [-1], [64], [4.5], [False], ["4"]):
        invalid_sampling["slot_positions"] = positions
        assert not VALIDATOR.is_valid(invalid), positions
    invalid_sampling["slot_positions"] = [4, 3]
    reject([invalid], "Sampled slot positions must be sorted")
    invalid_sampling["slot_positions"] = [4, 32]
    reject([invalid], "Sampled slot position exceeds epoch length")
    for slot_count in (0, 65):
        invalid_sampling["slots_per_epoch"] = slot_count
        assert not VALIDATOR.is_valid(invalid)

    all_slot = deepcopy(context)
    all_slot["data"]["attestation_sampling"] = parse_slot_sampling([], 64, enabled=True)
    assert check_sequence(decode(encode([all_slot])))['unresolved_contexts'] == 0


def check_history(context, first, on, off, later):
    def intervals(*records):
        return subscription_intervals([r["data"] for r in records])

    first_at, on_at, off_at, later_at = (r["data"]["observed"] for r in (first, on, off, later))
    chain = context["data"]["chain"]
    genesis_ns = chain["genesis_time_unix_seconds"] * 1_000_000_000
    for at in (first_at, off_at, later_at):
        observed_slot = (int(at["unix_ns"]) - genesis_ns) // int(chain["slot_duration_ns"])
        assert not measured_slot(observed_slot, context["data"]["attestation_sampling"])
    assert intervals(later, on, off, first) == [
        (first_at, on_at, {0, 1}), (on_at, off_at, {0, 1, 2}), (off_at, later_at, {0, 1}),
    ]
    assert intervals(first, off, later) == []  # Loss cannot be bridged by the recovery snapshot.
    assert intervals(on, off, later) == []  # Unknown before the first resolved snapshot.
    assert intervals(first, on, later) == [(first_at, on_at, {0, 1})]
    assert intervals(first, on, off) == [(first_at, on_at, {0, 1}), (on_at, off_at, {0, 1, 2})]

    recovery = deepcopy(later)
    recovery["event_seq"] += 1
    recovery["data"]["subscription_seq"] += 1
    recovery["data"]["observed"]["mono_ns"] = str(int(later_at["mono_ns"]) + 1)
    assert intervals(first, off, later, recovery) == [(later_at, recovery["data"]["observed"], {0, 1})]

    next_fork = deepcopy(first)
    next_fork["event_seq"] += 10
    next_fork["data"].update(fork_digest="0x11223344", subnets=[])
    empty_checkpoint = deepcopy(later)
    empty_checkpoint["event_seq"] += 10
    empty_checkpoint["data"].update(fork_digest="0x11223344", subscription_seq=1, subnets=[])
    assert intervals(next_fork, empty_checkpoint) == [(first_at, later_at, set())]
    assert check_sequence([first, on, next_fork, empty_checkpoint, context])["unresolved_contexts"] == 0

    restarted = deepcopy(context)
    process = "99999999-9999-4999-8999-999999999999"
    restarted["data"]["clock"]["source_process_id"] = restarted["process_id"] = process
    restart_snapshot = deepcopy(next_fork)
    restart_snapshot["process_id"] = restart_snapshot["data"]["observed"]["process_id"] = process
    restart_snapshot["data"]["fork_digest"] = first["data"]["fork_digest"]
    assert check_sequence([context, first, on, restarted, restart_snapshot])["unresolved_contexts"] == 0

    wrong = deepcopy(later)
    wrong["data"]["subnets"] = [0, 1, 2]
    reject([context, first, on, off, wrong], "Snapshot conflicts")
    wrong = deepcopy(on)
    wrong["data"]["subnets"] = [0]
    reject([context, first, wrong], "Subscription did not change")
    wrong = deepcopy(off)
    wrong["data"]["subnets"] = [3]
    reject([context, first, on, wrong], "Unsubscription did not change")
    wrong = deepcopy(first)
    wrong["data"].update(operation="subscribe", subnets=[2])
    reject([context, wrong], "must start with a snapshot")
    wrong = deepcopy(off)
    wrong["data"]["subscription_seq"] = 1
    reject([context, first, on, wrong], "Reused subscription sequence")
    wrong = deepcopy(off)
    wrong["data"]["observed"]["mono_ns"] = "0"
    reject([context, first, on, wrong], "occurrence moved backwards")
    # Wall-clock steps are retained as observations, not used for ordering.
    wrong["data"]["observed"] = {**off_at, "unix_ns": "1"}
    wrong["timestamp_unix_ns"] = "1"
    check_sequence([context, first, on, wrong])
    wrong = deepcopy(first)
    wrong["data"]["observed"]["process_id"] = "99999999-9999-4999-8999-999999999999"
    reject([context, wrong], "Mixed source clock origins")
    wrong = deepcopy(first)
    wrong["timestamp_unix_ns"] = "1"
    reject([context, wrong], "Source event time differs")

    unsupported = deepcopy(context)
    unsupported["data"]["attestation_subscriptions"]["status"] = "not_exposed"
    reject([unsupported, first], "outside declared coverage")
    for invalid, reason in (([0, 0], "non-unique elements"), ([64], "greater than the maximum")):
        wrong = deepcopy(first)
        wrong["data"]["subnets"] = invalid
        reject([context, wrong], reason)


def check_receipt_pool(receipt):
    data = receipt["data"]
    process = receipt["process_id"]
    scope = ObservationScope(("chain", 1, "12000000000"), "gossipsub", "pilot",
                             "id-rule", "production", "gossip", "decoded", "signed_vote_root")

    def observe(slot, subnet, retained):
        return observe_delivery(process, "first", receipt["context_id"], scope, slot,
                                SINGLE_ATTESTATION, data["message"], retained,
                                object_identity=data["object"], attestation_subnet=subnet)

    first = observe(260, 2, {})
    key = observation_key(process, scope, SINGLE_ATTESTATION, data["message"],
                          object_identity=data["object"], attestation_subnet=2)
    assert first.emit_receipt and first.entry.expires_at_slot == 264
    assert not observe(263, 2, {key: first.entry}).emit_receipt
    assert observe(263, 3, {key: first.entry}).emit_receipt  # Same vote, different observed route.
    assert observe(264, 2, {key: first.entry}).emit_receipt
    pool = {}
    for i in range(ATTESTATION_OBSERVATION_KEY_LIMIT):
        pool[(process, scope, (SINGLE_ATTESTATION, "0x01020304", f"0x{i:064x}"), 2)] = None
    first_observed = observe(261, 2, dict(list(pool.items())[:8192]))
    assert first_observed.emit_receipt  # Four peak slots do not fill this pool.
    overflow = observe(261, 2, pool)
    assert overflow.tracking_lost and overflow.incomplete_until_slot == 265


def check_timing(publisher, receiver, root, publication, receipt, root_receipt):
    pub, rec = publication["data"], receipt["data"]
    assert pub["message"] == rec["message"]
    assert pub["object"] == rec["object"] == root_receipt["data"]["object"]
    assert int(rec["received"]["unix_ns"]) - int(pub["handoff"]["unix_ns"]) == 300_000_000

    wrong = deepcopy(receipt)
    wrong["data"]["attestation_subnet"] = 3
    assert check_sequence([wrong])["unresolved_contexts"] == 1
    for rows in ([receiver, wrong], [wrong, receiver]):
        reject(rows, "Attestation topic, subnet and fork digest disagree")

    wrong = deepcopy(receipt)
    wrong["data"]["attestation_subnet"] = MISSING
    reject([receiver, wrong], "route lacks its observed subnet")

    wrong = deepcopy(receipt)
    wrong["data"]["message"] = MISSING
    reject([receiver, wrong], "Attestation receipt lacks its declared identity")

    late, policy = deepcopy(receipt), receiver["data"]["attestation_sampling"]
    vote_slot = rec["object"]["slot"]
    next_epoch_slot = vote_slot + policy["slots_per_epoch"] - vote_slot % policy["slots_per_epoch"]
    assert not measured_slot(next_epoch_slot, policy)
    delay = (next_epoch_slot - vote_slot) * int(receiver["data"]["chain"]["slot_duration_ns"])
    for field in ("unix_ns", "mono_ns"):
        late["data"]["received"][field] = str(int(rec["received"][field]) + delay)
    late["timestamp_unix_ns"] = late["data"]["received"]["unix_ns"]
    check_sequence([receiver, late])
    late["data"]["object"]["slot"] = next_epoch_slot
    assert check_sequence([late])["unresolved_contexts"] == 1
    reject([receiver, late], "vote slot outside sampling schedule")
    unsampled_publication = deepcopy(publication)
    unsampled_publication["data"]["object"]["slot"] = next_epoch_slot
    reject([publisher, unsampled_publication], "vote slot outside sampling schedule")

    alternate = deepcopy(root)
    alternate["data"].update(protocol="experimental", gossip_id_rule="fixture-native-attestation-id-v1")
    candidate = deepcopy(root_receipt)
    candidate["data"].update(attestation_subnet=MISSING, message={"topic": "vote-lane", "gossip_id": "0xa0"})
    check_sequence([alternate, candidate, publisher, publication])
    candidate["data"]["object"]["attester_index"] = "12345678"
    reject([alternate, candidate, publisher, publication], "Conflicting Attestation vote identity")

    # A subscription route is independently observed evidence, not a signed claim.
    route = deepcopy(root_receipt)
    route["data"]["attestation_subnet"] = 3
    check_sequence([publisher, publication, root, route])

    invalid = deepcopy(root)
    invalid["data"]["limits"]["max_tracked_receipts"] = 4096
    reject([invalid], "16384 was expected")


def validate_cl_attestation():
    records = json.loads((ROOT / "tests/fixtures/cl-attestation/examples.json").read_text())
    publisher, receiver, root, publication, receipt, root_receipt, first, on, off, later, all_on, _ = records
    for record in records:
        assert select_cl_record({"cl-attestation"}, record)
        assert select_cl_record({"cl", "cl-ptc", "cl-attestation"}, record)
        assert not select_cl_record({"cl", "cl-ptc"}, record)
    for directory in ("cl", "cl-ptc"):
        old = json.loads((ROOT / "tests/fixtures" / directory / "examples.json").read_text())
        assert not any(select_cl_record({"cl-attestation"}, r) for r in old)

    reordered = [*reversed(records), receipt, on]
    wire = ExportLogsServiceRequest.FromString(encode(reordered).SerializeToString())
    assert decode(wire) == reordered
    assert not any(check_sequence(decode(wire)).values())

    check_sampling_context(receiver)
    check_history(receiver, first, on, off, later)
    check_timing(publisher, receiver, root, publication, receipt, root_receipt)
    check_receipt_pool(root_receipt)
    estimate_records = (
        ("publication", publication), ("gossipsub_receipt", receipt), ("root_only_receipt", root_receipt),
        ("partial_snapshot", first), ("all_subnet_snapshot", all_on), ("subscribe", on), ("unsubscribe", off),
    )
    return {"protobuf_records": len(records), "schedule_identity_and_bounded_receipt_checks": "passed",
            "effective_subscription_history_checks": "passed",
            "single_record_otlp_request_bytes": {
                name: len(encode([record]).SerializeToString()) for name, record in estimate_records
            }}


if __name__ == "__main__":
    print(json.dumps(validate_cl_attestation(), indent=2))
