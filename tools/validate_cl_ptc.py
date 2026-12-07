"""PTC selection, receipt-window, identity and protobuf fixtures."""
import json
from copy import deepcopy
from pathlib import Path

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from cl import VALIDATOR, check, check_sequence
from event_selection import select_cl_record
from otlp import decode, encode
from reference.cl_lifecycle import (
    OBSERVATION_KEY_LIMIT, PTC_VOTE, ObservationScope, observe_delivery, observation_key,
)
from reference.cl_sampling import measured_slot, parse_slot_sampling

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/cl-ptc/examples.json"
NOT_APPLICABLE = {"missing": "not_applicable"}
NOT_EXPOSED = {"missing": "not_exposed"}


def reject_sequence(records, reason):
    try:
        check_sequence(records)
    except ValueError as error:
        assert str(error) == reason, error
    else:
        raise AssertionError(reason)


def check_receipt_window(receipt):
    data, process = receipt["data"], receipt["process_id"]
    scope = ObservationScope(("chain-root", 1, "12000000000"), "waggle", "pilot",
                             "not_applicable", "production", "gossip", "decoded", "signed_vote_root")
    vote = data["object"]
    message = data["message"]

    def observe(slot, retained, obj=vote):
        return observe_delivery(process, f"receipt-{slot}", receipt["context_id"], scope, slot,
                                PTC_VOTE, message, retained, object_identity=obj)

    first = observe(83, {})
    key = observation_key(process, scope, PTC_VOTE, message, object_identity=vote)
    live = {key: first.entry}
    assert first.emit_receipt and first.entry.expires_at_slot == 87
    duplicate = observe(86, live)
    assert not duplicate.emit_receipt and duplicate.binding == first.binding
    assert observe(87, live).emit_receipt
    assert observe(86, live, {**vote, "signed_vote_root": "0x" + "0b" * 32}).emit_receipt
    full = dict.fromkeys((process, scope, (PTC_VOTE, vote["fork_digest"], f"0x{i:064x}"))
                         for i in range(OBSERVATION_KEY_LIMIT))
    overflow = observe(86, full)
    assert overflow.tracking_lost and overflow.incomplete_until_slot == 90


def check_transport_and_capture(publisher, gossip_context, root_context, publication,
                                gossip_receipt, root_receipt):
    # A complete-message native ID on another transport keeps its real topic.
    alt_publisher, alt_receiver = deepcopy(publisher), deepcopy(root_context)
    for context in (alt_publisher, alt_receiver):
        context['data'].update(protocol='waggle', gossip_id_rule='fixture-native-vote-id-v1')
    alt_receiver['data']['coverage'][0]['receipt_identity'] = 'gossip_id'
    alt_pub, alt_receipt = deepcopy(publication), deepcopy(root_receipt)
    for record in (alt_pub, alt_receipt):
        record['data']['message'] = {'topic': 'ptc-votes', 'gossip_id': '0x' + 'ab' * 32}
    alternate = [alt_publisher, alt_receiver, alt_pub, alt_receipt]
    assert check_sequence(alternate)['unresolved_contexts'] == 0
    assert decode(encode(alternate)) == alternate

    # The same topic is invalid only when the resolved transport is GossipSub.
    for context, record in ((publisher, publication), (gossip_context, gossip_receipt)):
        wrong_topic = deepcopy(record)
        wrong_topic['data']['message']['topic'] = 'ptc-votes'
        assert check_sequence([wrong_topic])['unresolved_contexts'] == 1
        for ordered in ([context, wrong_topic], [wrong_topic, context]):
            reject_sequence(ordered, 'PTC message topic and vote fork digest disagree')

    # Decode-before-queue, decode-in-worker and zero-copy clients need no
    # pipeline rearrangement. Source review must verify these hook claims.
    for after_queue, decode_status, description in (
        ('no', 'available', 'Adapter decodes the complete vote before queue submission.'),
        ('yes', 'available', 'Worker decodes after queue wait, before substantive validation.'),
        ('no', 'not_applicable', 'Adapter exposes complete vote fields through zero-copy access.'),
    ):
        context, receipt = deepcopy(gossip_context), deepcopy(gossip_receipt)
        coverage = context['data']['coverage'][0]
        coverage['receipt_after_validation_queue'] = after_queue
        coverage['hooks']['receipt']['description'] = description
        coverage['hooks']['decode'] = {'status': decode_status, 'description': description}
        original_time = deepcopy(receipt['data']['received'])
        pair = decode(encode([context, receipt]))
        assert check_sequence(pair)['unresolved_contexts'] == 0
        assert pair[1]['data']['received'] == original_time


def check_sampling(publisher, receiver, publication, receipt):
    sampling = receiver['data']['ptc_sampling']
    assert sampling == publisher['data']['ptc_sampling']
    vote_slot = receipt['data']['object']['slot']
    assert measured_slot(vote_slot, sampling)
    epoch_length = sampling['slots_per_epoch']
    next_epoch_slot = vote_slot + epoch_length - vote_slot % epoch_length
    assert not measured_slot(next_epoch_slot, sampling)

    late = deepcopy(receipt)
    delay = (next_epoch_slot - vote_slot) * int(receiver['data']['chain']['slot_duration_ns'])
    for field in ('unix_ns', 'mono_ns'):
        at = late['data']['received']
        at[field] = str(int(at[field]) + delay)
    late['timestamp_unix_ns'] = late['data']['received']['unix_ns']
    assert check_sequence([receiver, late])['unresolved_contexts'] == 0

    for context, record in ((publisher, publication), (receiver, late)):
        unsampled = deepcopy(record)
        unsampled['data']['object']['slot'] = next_epoch_slot
        assert check_sequence([unsampled])['unresolved_contexts'] == 1
        reject_sequence([unsampled, context], 'PTC vote slot outside sampling schedule')

        all_slots = deepcopy(context)
        all_slots['data']['ptc_sampling'] = parse_slot_sampling([], epoch_length, enabled=True)
        assert check_sequence(decode(encode([all_slots, unsampled])))['unresolved_contexts'] == 0

        legacy = deepcopy(context)
        del legacy['data']['ptc_sampling']
        legacy['data']['instrumentation_revision'] = 'ptc-fixture-v1'
        assert check_sequence([legacy, unsampled])['unresolved_contexts'] == 0

    invalid = deepcopy(receiver)
    invalid['data']['ptc_sampling']['slot_positions'] = [0, epoch_length]
    reject_sequence([invalid], 'Sampled slot position exceeds epoch length')


def validate_cl_ptc():
    records = json.loads(FIXTURE.read_text())
    publisher, gossip_context, root_context, publication, gossip_receipt, root_receipt = records
    old = json.loads((ROOT / "tests/fixtures/cl/examples.json").read_text())
    for record in records:
        check(record)
        assert select_cl_record({"cl-ptc"}, record)
        assert select_cl_record({"cl", "cl-ptc"}, record)
        assert not select_cl_record({"cl"}, record)
    for record in old:
        assert not select_cl_record({"cl-ptc"}, record)

    reordered = [*reversed(records), gossip_receipt]
    wire = ExportLogsServiceRequest.FromString(encode(reordered).SerializeToString())
    assert decode(wire) == reordered
    assert check_sequence(decode(wire)) == {
        "unresolved_contexts": 0, "unresolved_receipts": 0, "missing_receipt_ids": 0,
    }
    handoff = int(publication["data"]["handoff"]["unix_ns"])
    assert int(gossip_receipt["data"]["received"]["unix_ns"]) - handoff == 300_000_000
    assert int(root_receipt["data"]["received"]["unix_ns"]) - handoff == 450_000_000
    assert publication["data"]["message"] == gossip_receipt["data"]["message"]
    assert publication["data"]["object"] == root_receipt["data"]["object"]

    native_only = deepcopy(gossip_receipt)
    native_only["data"]["object"]["signed_vote_root"] = NOT_EXPOSED
    check_sequence([gossip_context, native_only])
    for receipt in (gossip_receipt, root_receipt):
        missing_digest = deepcopy(receipt)
        missing_digest["data"]["object"]["fork_digest"] = NOT_EXPOSED
        assert not VALIDATOR.is_valid(missing_digest)
    root_only = deepcopy(gossip_receipt)
    root_only["data"]["message"] = NOT_EXPOSED
    reject_sequence([gossip_context, root_only], "PTC receipt lacks its declared identity")
    root_only["data"]["object"]["signed_vote_root"] = NOT_EXPOSED
    assert not VALIDATOR.is_valid(root_only)

    conflict = deepcopy(root_receipt)
    conflict["data"]["object"]["blob_data_available"] = True
    reject_sequence([publisher, root_context, publication, conflict],
                    "Conflicting PTC vote identity for signed root")
    wrong_digest = deepcopy(gossip_receipt)
    wrong_digest["data"]["object"]["fork_digest"] = "0x01020305"
    assert check_sequence([wrong_digest])['unresolved_contexts'] == 1
    reject_sequence([gossip_context, wrong_digest], "PTC message topic and vote fork digest disagree")
    without_selected_fork = deepcopy(publication)
    without_selected_fork["data"].update(
        message=NOT_EXPOSED, invoked={"missing": "not_reached"},
        result={"stage": "local", "outcome": "failed", "reason": "other",
                "at": publication["data"]["handoff"]},
    )
    without_selected_fork["data"]["object"]["fork_digest"] = NOT_EXPOSED
    check_sequence([publisher, without_selected_fork])

    missing_object = deepcopy(gossip_receipt)
    del missing_object["data"]["object"]
    assert not VALIDATOR.is_valid(missing_object)
    mixed = deepcopy(publisher)
    mixed["data"]["coverage"].append(old[0]["data"]["coverage"][0])
    assert not VALIDATOR.is_valid(mixed)
    baseline = deepcopy(old[0])
    baseline['data']['ptc_sampling'] = publisher['data']['ptc_sampling']
    assert not VALIDATOR.is_valid(baseline)
    for source in ("self", "api", "replay"):
        invalid = deepcopy(gossip_receipt)
        invalid["data"]["source"] = source
        assert not VALIDATOR.is_valid(invalid)

    check_receipt_window(root_receipt)
    check_transport_and_capture(publisher, gossip_context, root_context, publication,
                                gossip_receipt, root_receipt)
    check_sampling(publisher, gossip_context, publication, gossip_receipt)
    sizes = {name: len(encode([record]).SerializeToString()) for name, record in (
        ('publication', publication), ('gossipsub_receipt', gossip_receipt),
        ('root_only_receipt', root_receipt),
    )}
    return {"protobuf_records": len(records), "selector_identity_and_window_checks": "passed",
            "transport_and_capture_checks": "passed", "slot_sampling_and_legacy_context_checks": "passed",
            "single_record_otlp_request_bytes": sizes}


if __name__ == "__main__":
    print(json.dumps(validate_cl_ptc(), indent=2))
