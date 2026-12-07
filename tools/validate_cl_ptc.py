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
    reject_sequence([wrong_digest], "PTC message topic and vote fork digest disagree")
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
    for source in ("self", "api", "replay"):
        invalid = deepcopy(gossip_receipt)
        invalid["data"]["source"] = source
        assert not VALIDATOR.is_valid(invalid)

    check_receipt_window(root_receipt)
    return {"protobuf_records": len(records), "selector_identity_and_window_checks": "passed"}


if __name__ == "__main__":
    print(json.dumps(validate_cl_ptc(), indent=2))
