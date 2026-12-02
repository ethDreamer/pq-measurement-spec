"""Exercise connected CL records through the shared schema, joins, and OTLP mapper."""
import json
from copy import deepcopy
from itertools import permutations
from pathlib import Path

from jsonschema import ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from cl import check
from cl_lifecycle import (
    Point,
    PublicationResult,
    bind_attempt,
    message_key,
    observe_delivery,
    publication_at_opportunity,
)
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


def round_trip(records):
    wire = ExportLogsServiceRequest.FromString(encode(records).SerializeToString())
    decoded = decode(wire)
    assert decoded == records
    return decoded


def check_publication_delivery_order():
    sender, receiver, publication, receipt, attempt = json.loads(
        (ROOT / "cl.examples.json").read_text()
    )[:5]
    handoff = publication["data"]["handoff"]
    received = receipt["data"]["received"]

    # Sender wall time steps back while its monotonic clock moves forward.
    # The receiver stamps its own clock, and the asynchronous return follows
    # receipt even though the sender handed the object off earlier in real time.
    publication["data"]["invoked"]["unix_ns"] = str(int(handoff["unix_ns"]) - 5_000_000)
    returned = publication["data"]["returned"]
    returned["unix_ns"] = str(int(handoff["unix_ns"]) + 390_000_000)
    returned["mono_ns"] = str(int(handoff["mono_ns"]) + 400_000_000)
    publication["data"]["terminal"] = dict(returned)
    publication["timestamp_unix_ns"] = returned["unix_ns"]
    for record in (receipt, attempt):
        # Preserve all local intervals while modeling receiver UTC uncertainty.
        for point in record["data"].values():
            if isinstance(point, dict) and "unix_ns" in point:
                point["unix_ns"] = str(int(point["unix_ns"]) - 310_000_000)
        record["timestamp_unix_ns"] = str(int(record["timestamp_unix_ns"]) - 310_000_000)

    assert int(received["unix_ns"]) - int(handoff["unix_ns"]) == -10_000_000
    assert int(received["unix_ns"]) < int(returned["unix_ns"])
    reordered = [attempt, receipt, publication, receiver, sender, receipt]
    assert check_readiness_sequence(round_trip(reordered)) == RESOLVED


def check_stage_context_change(records):
    stage = deepcopy(records["late_valid"])
    attempt, receipt, original_context = (
        records[name] for name in ("expired_attempt", "expired_receipt", "context")
    )
    new_context = deepcopy(original_context)
    new_context.update(
        context_id="cl-new-stage-context",
        event_seq=max(record["event_seq"] for record in records.values()) + 1,
        timestamp_unix_ns=str(int(attempt["timestamp_unix_ns"]) + 1),
    )
    new_context["data"]["instrumentation_revision"] = "revised-stage-hook"
    stage.update(context_id=new_context["context_id"], event_seq=new_context["event_seq"] + 1)

    # Native work describes the current hook; the older attempt and receipt
    # retain their own context. Either context can arrive after its dependent.
    reordered = round_trip([stage, attempt, new_context, receipt, original_context])
    assert check_readiness_sequence(reordered[:3]) == {
        **RESOLVED, "unresolved_contexts": 1, "unresolved_receipts": 1,
        "unresolved_stage_receipts": 1,
    }
    assert check_readiness_sequence(reordered) == RESOLVED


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


def check_publication_closure():
    context, _, publication = json.loads((ROOT / "cl.examples.json").read_text())[:3]
    handoff = Point(**publication["data"]["handoff"])
    invoked = Point(**publication["data"]["invoked"])
    slot_ns = int(context["data"]["chain"]["slot_duration_ns"])

    def at(elapsed_ns, invocation="not_reached", result=None, **kwargs):
        # Deliberately step the wall clock backwards across closure.
        now = Point(handoff.process_id, str(int(handoff.unix_ns) - 1), str(int(handoff.mono_ns) + elapsed_ns))
        return publication_at_opportunity(handoff, now, slot_ns, invocation, result, **kwargs)

    deadline = 2 * slot_ns
    assert at(deadline - 1) is None
    closures = []
    for invocation in ("not_reached", "not_exposed", "not_applicable", invoked):
        closed = at(deadline, invocation)
        assert (closed.invoked, closed.returned, closed.outcome, closed.reason) == (
            invocation, "not_exposed", "not_observed", "timeout",
        )
        assert int(closed.terminal.mono_ns) - int(handoff.mono_ns) == deadline
        closures.append(closed)
    assert at(deadline + 5).terminal.mono_ns == str(int(handoff.mono_ns) + deadline + 5)
    assert at(1, result_observation_timed_out=True).outcome == "not_observed"

    for reason in ("encode_error", "timeout"):
        closed = at(1, result=PublicationResult("failure", failure_reason=reason))
        assert (closed.invoked, closed.returned, closed.outcome, closed.reason) == (
            "not_reached", "not_reached", "failed", reason,
        )
        closures.append(closed)

    later_elapsed = deadline + 3
    returned = Point(handoff.process_id, handoff.unix_ns, str(int(handoff.mono_ns) + later_elapsed))
    actual_timeout = PublicationResult("failure", returned, "timeout")
    for result, outcome, reason in (
        (PublicationResult("success", returned), "accepted", "none"),
        (PublicationResult("duplicate", returned), "duplicate_suppressed", "duplicate"),
        (actual_timeout, "failed", "timeout"),
    ):
        # A result already visible at a delayed first opportunity wins over absence.
        closed = at(later_elapsed, invoked, result)
        assert (closed.outcome, closed.reason, closed.returned) == (outcome, reason, returned)
        closures.append(closed)
        assert at(later_elapsed, invoked, result, closed=closures[0]) is closures[0]
    assert at(later_elapsed, "not_exposed", PublicationResult("success", returned)) == "unsupported"
    try:
        at(later_elapsed, result=actual_timeout)
    except ValueError as error:
        assert str(error) == "A definitive pre-invocation result requires a local failure without a library return"
    else:
        raise AssertionError("An unreached invocation cannot have a library return")

    def boundary(value):
        return value._asdict() if isinstance(value, Point) else {"missing": value}

    records = [context]
    for sequence, closed in enumerate(closures, 1):
        record = deepcopy(publication)
        record.update(event_seq=sequence, timestamp_unix_ns=closed.terminal.unix_ns)
        record["data"]["publication"]["id"] = f"publication-{sequence}"
        record["data"].update(
            invoked=boundary(closed.invoked), returned=boundary(closed.returned),
            terminal=closed.terminal._asdict(), outcome=closed.outcome, reason=closed.reason,
        )
        records.append(record)
    assert check_readiness_sequence(round_trip(list(reversed(records)))) == RESOLVED


def check_distinct_deliveries(records):
    receipt = records["deferred_receipt"]
    data = receipt["data"]
    process_id, context_id = receipt["process_id"], receipt["context_id"]
    kind, message = data["object_kind"], data["message"]
    key = message_key(kind, message)
    first, emit = observe_delivery(process_id, data["receipt"]["id"], context_id, kind, message, set())
    duplicate, duplicate_emits = observe_delivery(process_id, "second-delivery", context_id, kind, message, {key})
    assert emit and not duplicate_emits and first.receipt() != duplicate.receipt()
    assert observe_delivery(process_id, "new-window", context_id, kind, message, set())[1]
    assert observe_delivery(process_id, "unkeyed", context_id, kind, NOT_EXPOSED, {key})[1]
    assert observe_delivery(process_id, "distinct-topic", context_id, kind, {**message, "topic": "other"}, {key})[1]
    assert not observe_delivery(process_id, "after-eviction", context_id, kind, message, set(), known_duplicate=True)[1]

    initial = records["deferred_attempt"]["data"]
    retry = records["retry_attempt"]["data"]
    bindings = [
        bind_attempt(owner, attempt_id, Point(**admitted))
        for owner, attempt_id, admitted in (
            (first, "initial", initial["admitted"]),
            (first, "retry", retry["admitted"]),
            (duplicate, "duplicate-attempt", retry["admitted"]),
        )
    ]
    assert bindings[0]["receipt"] == bindings[1]["receipt"] == data["receipt"]
    assert bindings[0]["admitted"] != bindings[1]["admitted"]
    assert bindings[1]["receipt"] != bindings[2]["receipt"]
    assert bind_attempt(None, "unsupported-attempt", Point(**initial["admitted"])) is None

    other = deepcopy(records["retry_attempt"])
    other["context_id"] = bindings[2].pop("context_id")
    other["data"].update(bindings[2])
    assert check_readiness_sequence([other, receipt, records["context"]]) == {
        **RESOLVED, "unresolved_receipts": 1,
    }


def check_partial_claims(records):
    receipt = records["deferred_receipt"]
    first, retry = records["deferred_attempt"], records["retry_attempt"]
    unresolved = {**RESOLVED, "unresolved_contexts": 2, "unresolved_receipts": 2}
    hidden = deepcopy(first)
    hidden["data"]["message"] = NOT_EXPOSED
    hidden["data"]["object"]["beacon_block_root"] = NOT_EXPOSED
    for claims in [(first, retry), (hidden, retry), (first, retry, first)]:
        for order in permutations(claims):
            assert check_readiness_sequence(order) == unresolved

    changed = deepcopy(retry)
    changed["data"]["message"]["gossip_id"] = "0xaaaa"
    for order in permutations([first, changed]):
        expect_error(order, reason="Conflicting IDs for one receipt or attempt")
    changed["data"]["message"] = NOT_APPLICABLE
    for order in permutations([hidden, changed]):
        expect_error(order, reason="Incompatible message markers for one receipt")
    inapplicable = deepcopy(first)
    inapplicable["data"]["message"] = NOT_APPLICABLE
    assert check_readiness_sequence([inapplicable, changed]) == unresolved
    for order in permutations([receipt, hidden]):
        expect_error(order, reason="Known receipt message changed")

    changed = deepcopy(retry)
    changed["context_id"] = "other-context"
    for order in permutations([first, changed]):
        expect_error(order, reason="Receipt context changed")
    changed = deepcopy(retry)
    changed["data"]["object"]["slot"] += 1
    changed["data"]["receipt"]["id"] = "independent-delivery"
    for order in permutations([first, changed]):
        expect_error(order, reason="Conflicting object identity in one context")
    changed["context_id"] = "other-context"
    assert check_readiness_sequence([first, changed]) == unresolved

    wrong_kind = deepcopy(records["expired_attempt"])
    wrong_kind["data"]["receipt"] = first["data"]["receipt"]
    for order in permutations([first, wrong_kind]):
        expect_error(order, reason="Receipt or attempt kind mismatch")

    native, later = records["late_syncing"], deepcopy(records["late_valid"])
    later["context_id"] = "independent-stage-context"
    assert check_readiness_sequence([later, native]) == {
        **RESOLVED, "unresolved_contexts": 2, "unresolved_stage_receipts": 2,
        "unresolved_stage_attempts": 2,
    }
    later["data"]["related_receipt"]["id"] = "different-cause"
    for order in permutations([native, later]):
        expect_error(order, reason="Stage receipt and attempt disagree")

    later["data"]["related_receipt"] = NOT_EXPOSED
    later["data"]["object"]["builder_index"] = "8"
    for order in permutations([native, later]):
        expect_error(order, reason="Conflicting causal object identity")


def validate_cl_lifecycle():
    vectors = json.loads((ROOT / "cl.lifecycle.json").read_text())
    decoded = round_trip(list(vectors.values()))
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

    check_publication_delivery_order()
    check_stage_context_change(records)
    check_publication_closure()
    check_distinct_deliveries(records)
    check_partial_claims(records)
    return {
        "roundtrip_records": len(records),
        "negative_cases_rejected": 10,
        "lifecycle_and_unresolved_joins": "passed",
        "publication_order_and_stage_context_change": "passed",
        "closure_delivery_and_partial_identity_decisions": "passed",
    }


if __name__ == "__main__":
    print(json.dumps(validate_cl_lifecycle(), indent=2))
