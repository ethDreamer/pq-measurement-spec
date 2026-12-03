"""Exercise connected CL records through the shared schema, joins, and OTLP mapper."""
import json
from copy import deepcopy
from itertools import permutations
from pathlib import Path

from jsonschema import ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from cl import check
from reference.cl_lifecycle import (
    OBSERVATION_KEY_LIMIT,
    OBSERVATION_WINDOW_SLOTS,
    ObservationDecision,
    ObservationScope,
    Point,
    PublicationResult,
    SuppressedObservation,
    bind_attempt,
    observation_key,
    observation_loss_until,
    observe_delivery,
    publication_at_opportunity,
)
from otlp import decode, encode, error_type
from readiness import check_readiness_sequence

ROOT = Path(__file__).resolve().parents[1]
RESOLVED = {
    "unresolved_contexts": 0,
    "unresolved_receipts": 0,
    "missing_receipt_ids": 0,
    "unresolved_stage_receipts": 0,
    "unresolved_stage_attempts": 0,
}
NOT_REACHED = {"missing": "not_reached"}
NOT_EXPOSED = {"missing": "not_exposed"}
NOT_APPLICABLE = {"missing": "not_applicable"}


def elapsed(end, start):
    assert end["process_id"] == start["process_id"]
    return int(end["mono_ns"]) - int(start["mono_ns"])


def offset(point, nanoseconds):
    return {
        **point,
        "unix_ns": str(int(point["unix_ns"]) + nanoseconds),
        "mono_ns": str(int(point["mono_ns"]) + nanoseconds),
    }


def round_trip(records):
    wire = ExportLogsServiceRequest.FromString(encode(records).SerializeToString())
    decoded = decode(wire)
    assert decoded == records
    return decoded


def check_publication_delivery_order():
    sender, receiver, publication, receipt, attempt = json.loads(
        (ROOT / "tests/fixtures/cl/examples.json").read_text()
    )[:5]
    handoff = publication["data"]["handoff"]
    received = receipt["data"]["received"]

    # Sender wall time steps back while its monotonic clock moves forward.
    # The receiver stamps its own clock, and the asynchronous return follows
    # receipt even though the sender handed the object off earlier in real time.
    publication["data"]["invoked"]["unix_ns"] = str(int(handoff["unix_ns"]) - 5_000_000)
    returned = publication["data"]["result"]["at"]
    returned["unix_ns"] = str(int(handoff["unix_ns"]) + 390_000_000)
    returned["mono_ns"] = str(int(handoff["mono_ns"]) + 400_000_000)
    publication["data"]["closed"]["at"] = dict(returned)
    publication["timestamp_unix_ns"] = returned["unix_ns"]
    for record in (receipt, attempt):
        # Preserve all local intervals while modeling receiver UTC uncertainty.
        for point in (*record["data"].values(), record["data"].get("closed", {}).get("at", {})):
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
        path = field if isinstance(field, tuple) else (field,)
        assert tuple(error.absolute_path) == ("data", *path), error
    else:
        raise AssertionError(f"Expected rejection for {reason or field}")


def expect_record_error(record, reason):
    try:
        check(record)
    except ValueError as error:
        assert str(error) == reason, error
    else:
        raise AssertionError(f"Expected rejection for {reason}")


def check_publication_closure():
    context, _, publication = json.loads((ROOT / "tests/fixtures/cl/examples.json").read_text())[:3]
    handoff = Point(**publication["data"]["handoff"])
    invoked = Point(**publication["data"]["invoked"])
    slot_ns = int(context["data"]["chain"]["slot_duration_ns"])

    def at(elapsed_ns, invocation="not_reached", result=None, **kwargs):
        now = Point(handoff.process_id, str(int(handoff.unix_ns) - 1), str(int(handoff.mono_ns) + elapsed_ns))
        return publication_at_opportunity(handoff, now, slot_ns, invocation, result, **kwargs)

    deadline = 2 * slot_ns
    assert at(deadline - 1) is None
    closures = [at(deadline, invocation) for invocation in ("not_reached", "not_exposed", "not_applicable", invoked)]
    assert all(c.cause == "expired" and c.result == "unknown" for c in closures)
    assert all(int(c.at.mono_ns) - int(handoff.mono_ns) == deadline for c in closures)
    assert at(deadline + 5).at.mono_ns == str(int(handoff.mono_ns) + deadline + 5)
    assert at(1, result_observation_timed_out=True, result_pending=True).result == "pending"
    closures.append(at(deadline, invoked, result_pending=True))
    interrupted = at(1, "not_exposed", observation_interrupted=True)
    assert interrupted.cause == "interrupted" and interrupted.result == "unknown"
    closures.append(interrupted)
    assert at(deadline, invoked, observation_interrupted=True).cause == "expired"
    for reason in ("encode_error", "timeout"):
        result = PublicationResult("local", "failed", reason=reason)
        closure = at(1, result=result)
        assert closure.result == result and closure.cause == "resolved"
        closures.append(closure)

    later_elapsed = deadline + 3
    returned = Point(handoff.process_id, handoff.unix_ns, str(int(handoff.mono_ns) + later_elapsed))
    for result in (
        PublicationResult("network", "accepted", returned, "none"),  # successful API return without a count
        PublicationResult("network", "accepted", returned, "accepted_zero_recipients"),
        PublicationResult("network", "duplicate_suppressed", returned, "duplicate"),
        PublicationResult("network", "failed", returned, "no_peers"),  # explicit API refusal
        PublicationResult("network", "failed", returned, "timeout"),
        PublicationResult("network", "cancelled", returned, "cancelled"),
    ):
        closure = at(later_elapsed, invoked, result, result_observation_timed_out=True)
        assert closure.result == result and closure.cause == "resolved"
        closures.append(closure)
        assert at(later_elapsed, invoked, result, closed=closures[0]) is closures[0]
    untimed = PublicationResult("network", "accepted")
    accepted = at(later_elapsed, "not_exposed", untimed, observation_interrupted=True)
    assert accepted.cause == "resolved" and accepted.result == untimed
    closures.append(accepted)
    try:
        at(later_elapsed, result=PublicationResult("network", "accepted", returned))
    except ValueError as error:
        assert str(error) == "Result contradicts invocation"
    else:
        raise AssertionError("An unreached invocation cannot have a library return")

    records = [context]
    for sequence, closed in enumerate(closures, 1):
        record = deepcopy(publication)
        record.update(event_seq=sequence, timestamp_unix_ns=closed.at.unix_ns)
        d = record["data"]
        d["publication"]["id"] = f"publication-{sequence}"
        d["invoked"] = closed.invoked._asdict() if isinstance(closed.invoked, Point) else {"missing": closed.invoked}
        d["closed"] = {"at": closed.at._asdict(), "cause": closed.cause}
        if isinstance(closed.result, PublicationResult):
            d["result"] = {k: v for k, v in closed.result._asdict().items() if v is not None}
            d["result"]["at"] = closed.result.at._asdict() if closed.result.at else NOT_EXPOSED
        else:
            d["result"] = {"outcome": closed.result}
        expected_error = d["result"]["reason"] if d["result"]["outcome"] == "failed" else None
        assert error_type(record) == expected_error
        records.append(record)
    assert check_readiness_sequence(round_trip(list(reversed(records)))) == RESOLVED


def check_observation_recovery(delivered, process_id, scope, kind, message):
    retained, actual_first_slots = {}, {}
    until = None
    window = OBSERVATION_WINDOW_SLOTS

    def key(number):
        keyed_message = {**message, "gossip_id": f"0x{number:04x}"}
        return observation_key(process_id, scope, kind, keyed_message)

    def retire(slot):
        for entry_key, entry in list(retained.items()):
            if slot >= entry.expires_at_slot:
                del retained[entry_key]

    def apply(slot, number, *, available=True, known_duplicate=False):
        nonlocal until
        keyed_message = {**message, "gossip_id": f"0x{number:04x}"}
        decision = delivered(
            f"receipt-{number}-{slot}", slot, retained if available else None,
            observed_message=keyed_message, incomplete_until_slot=until,
            known_duplicate_in_window=known_duplicate,
        )
        prior_first = actual_first_slots.get(number)
        is_first = prior_first is None or slot >= prior_first + window
        if is_first:
            assert not known_duplicate
            actual_first_slots[number] = slot
        assert not decision.emit_receipt or is_first
        if decision.entry is not None:
            retained[key(number)] = decision.entry
        assert len(retained) <= OBSERVATION_KEY_LIMIT
        until = decision.incomplete_until_slot
        return decision

    # One genuine loss, then healthy distinct arrivals with a repeated key.
    assert apply(0, 0, available=False) == ObservationDecision(None, False, window, tracking_lost=True)
    fresh_receipts = 0
    for slot in range(1, 200):
        retire(slot)
        fresh = apply(slot, slot)
        assert fresh.emit_receipt == (slot >= window)
        assert until == window and not fresh.tracking_lost
        fresh_receipts += fresh.emit_receipt
        if slot in (12, window):
            # At window the copy of key 0 could start a new window. Its marker
            # grows, while this slot's independent fresh key emits normally.
            missed = apply(slot, 0)
            assert missed == ObservationDecision(SuppressedObservation(slot + window), False, window)
            assert missed.binding is None
            assert bind_attempt(missed.binding, scope, "unbound-copy", Point(process_id, "1", "1")) is None
        if slot == 90:
            assert apply(slot, 0, known_duplicate=True) == (
                ObservationDecision(SuppressedObservation(2 * window), False, window)
            )
        if slot == 2 * window:
            assert apply(slot, 0).emit_receipt
    assert fresh_receipts == 200 - window

    retained.clear()
    actual_first_slots.clear()
    until = None
    first = apply(0, 0)
    assert first.emit_receipt
    assert apply(1, 1, available=False).tracking_lost
    for number in range(2, OBSERVATION_KEY_LIMIT + 1):
        marked = apply(2, number)
        assert marked == ObservationDecision(SuppressedObservation(2 + window), False, 1 + window)
    assert len(retained) == OBSERVATION_KEY_LIMIT
    assert apply(3, 0).binding is first.binding  # A full table keeps live hits.
    assert apply(3, 3).entry == SuppressedObservation(3 + window)
    evicted = retained.pop(key(2))
    until = observation_loss_until(until, evicted.expires_at_slot)
    assert until == 2 + window
    assert apply(3, OBSERVATION_KEY_LIMIT + 1).entry == SuppressedObservation(3 + window)
    assert apply(3, OBSERVATION_KEY_LIMIT + 2) == (
        ObservationDecision(None, False, 3 + window, tracking_lost=True)
    )
    assert apply(4, OBSERVATION_KEY_LIMIT + 3, available=False) == (
        ObservationDecision(None, False, 4 + window, tracking_lost=True)
    )
    retire(3 + window)
    assert apply(3 + window, OBSERVATION_KEY_LIMIT + 4).binding is None
    assert apply(4 + window, OBSERVATION_KEY_LIMIT + 5).emit_receipt


def check_shared_observation(records):
    receipt = records["deferred_receipt"]
    data = receipt["data"]
    process_id, context_id = receipt["process_id"], receipt["context_id"]
    kind, message = data["object_kind"], data["message"]
    context = records["context"]
    context_data = context["data"]
    chain = context_data["chain"]
    scope = ObservationScope(
        (chain["genesis_validators_root"], chain["genesis_time_unix_seconds"], chain["slot_duration_ns"]),
        context_data["protocol"], context_data["protocol_variant"], context_data["gossip_id_rule"],
        receipt["mode"], data["source"], "declared-hooks",
    )

    def delivered(
        new_id, slot, retained, *, context=context_id, delivery_scope=scope,
        observed_message=message, process=process_id, **kwargs,
    ):
        return observe_delivery(
            process, new_id, context, delivery_scope, slot, kind, observed_message, retained, **kwargs,
        )

    first_slot = 100
    first_decision = delivered(data["receipt"]["id"], first_slot, {})
    assert first_decision.emit_receipt
    first = first_decision.binding
    key = observation_key(process_id, scope, kind, message)
    retained = {key: first}
    later = delivered("unused-receipt", first_slot + 1, retained, context="compatible-new-context")
    assert later == ObservationDecision(first, False, None)
    assert later.binding is first
    # A hit at the inclusive end of the window leaves the original expiry.
    expiry = first_slot + OBSERVATION_WINDOW_SLOTS
    assert delivered("last-slot-hit", expiry - 1, retained) == later
    renewed = delivered("renewed", expiry, retained)
    assert renewed.emit_receipt and renewed.binding.receipt() != first.receipt()
    assert renewed.binding.first_slot == expiry

    # Early eviction of a binding loses evidence until its original expiry.
    until = observation_loss_until(None, first.expires_at_slot)
    assert until == expiry
    assert delivered("retained-hit", expiry - 1, retained, incomplete_until_slot=until) == (
        ObservationDecision(first, False, until)
    )
    known = delivered("known-lost-duplicate", first_slot + 1, {}, known_duplicate_in_window=True)
    assert known == ObservationDecision(SuppressedObservation(expiry + 1), False, None)
    retained_gap = {key: known.entry}
    compatible = delivered("same-gap", expiry, retained_gap, context="compatible-new-context")
    assert compatible.binding is None and isinstance(compatible.entry, SuppressedObservation)
    separate_scope = scope._replace(hooks="changed-hooks")
    assert delivered("other-scope", expiry, retained_gap, delivery_scope=separate_scope).emit_receipt
    check_observation_recovery(delivered, process_id, scope, kind, message)

    for changed_message in ({**message, "topic": "other"}, {**message, "gossip_id": "0xaaaa"}):
        assert delivered("other-key", first_slot + 1, retained, observed_message=changed_message).emit_receipt
    assert delivered("restarted", first_slot + 1, retained, process="new-process").emit_receipt
    unkeyed = delivered("unkeyed", first_slot + 1, None, observed_message=NOT_EXPOSED, incomplete_until_slot=until)
    second_unkeyed = delivered("second-unkeyed", first_slot + 2, None, observed_message=NOT_EXPOSED)
    assert unkeyed.emit_receipt and second_unkeyed.emit_receipt
    assert unkeyed.binding.receipt() != second_unkeyed.binding.receipt()
    assert unkeyed.incomplete_until_slot == until
    assert delivered("unkeyed-duplicate", first_slot + 2, None, observed_message=NOT_EXPOSED,
                     known_duplicate_in_window=True) == ObservationDecision(None, False, None)

    initial_record, retry_record = records["deferred_attempt"], records["retry_attempt"]
    retry_admitted = Point(**retry_record["data"]["submitted"])
    assert bind_attempt(first, scope, "unsubmitted-attempt", "not_reached") == {
        "context_id": context_id,
        "attempt": {"process_id": process_id, "id": "unsubmitted-attempt"},
        "receipt": data["receipt"],
        "submitted": NOT_REACHED,
    }
    for changed_scope in (
        scope._replace(hooks="changed-hooks"),
        scope._replace(hooks="unverified-new-context"),
        scope._replace(chain=("another-network", *scope.chain[1:])),
        scope._replace(protocol_variant="other-config"),
        scope._replace(gossip_id_rule="other-id-rule"),
        scope._replace(source="rpc"),
        scope._replace(mode="replay"),
    ):
        separate = delivered(
            "new-scope", first_slot + 1, retained, context="new-context", delivery_scope=changed_scope,
        )
        assert separate.emit_receipt and separate.binding.receipt() != first.receipt()
        assert bind_attempt(first, changed_scope, "incompatible-retry", retry_admitted) is None
    assert bind_attempt(None, scope, "unbound-attempt", retry_admitted) is None
    try:
        bind_attempt(first, scope, "foreign-attempt", retry_admitted._replace(process_id="new-process"))
    except ValueError as error:
        assert str(error) == "Submission uses a foreign source clock"
    else:
        raise AssertionError("A carried receipt cannot bind a foreign-process admission")

    slot_ns = int(chain["slot_duration_ns"])
    duplicate_record = deepcopy(retry_record)
    later_attempt = duplicate_record["data"]
    for name in (
        "submitted", "decode_started", "decode_finished", "validation_started", "validation_finished",
    ):
        later_attempt[name] = offset(initial_record["data"][name], slot_ns)
    later_attempt["admission"]["at"] = offset(initial_record["data"]["admission"]["at"], slot_ns)
    initial_close = initial_record["data"]["closed"]["at"]
    later_attempt["closed"]["at"] = offset(initial_close, slot_ns)
    duplicate_record["event_seq"] += 10_000
    duplicate_record["timestamp_unix_ns"] = later_attempt["closed"]["at"]["unix_ns"]
    binding = bind_attempt(later.binding, scope, "later-copy-attempt", Point(**later_attempt["submitted"]))
    duplicate_record["context_id"] = binding.pop("context_id")
    later_attempt.update(binding)
    attempts = [initial_record, retry_record, duplicate_record]
    assert all(record["data"]["receipt"] == data["receipt"] for record in attempts)
    assert len({record["data"]["attempt"]["id"] for record in attempts}) == 3
    assert len({record["data"]["submitted"]["mono_ns"] for record in attempts}) == 3
    assert elapsed(later_attempt["decode_started"], later_attempt["submitted"]) == 10_000_000
    assert elapsed(later_attempt["decode_finished"], later_attempt["decode_started"]) == 5_000_000
    assert elapsed(later_attempt["validation_finished"], later_attempt["validation_started"]) == 10_000_000
    assert elapsed(later_attempt["closed"]["at"], data["received"]) == slot_ns + 50_000_000

    # Absence models a first-receipt exporter failure. It does not trigger a
    # second first receipt. All three attempts still carry their shared ID.
    assert check_readiness_sequence([*attempts, context]) == {**RESOLVED, "unresolved_receipts": 3}
    for order in permutations(attempts):
        assert check_readiness_sequence([*order, context, receipt]) == RESOLVED
    assert check_readiness_sequence(round_trip([duplicate_record, context, receipt])) == RESOLVED
    # Genuine work can carry the old binding after that lookup window expires.
    window_ns = OBSERVATION_WINDOW_SLOTS * slot_ns
    admitted_after_expiry = retry_admitted._replace(
        mono_ns=str(int(retry_admitted.mono_ns) + window_ns),
        unix_ns=str(int(retry_admitted.unix_ns) + window_ns),
    )
    carried_retry = bind_attempt(first, scope, "retry-after-window", admitted_after_expiry)
    assert carried_retry["receipt"] == data["receipt"] and carried_retry["context_id"] == context_id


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


def check_processing_order(records):
    context, receipt = records["context"], records["invalid_receipt"]
    before_queue = records["invalid_attempt"]["data"]
    after_queue = records["deferred_attempt"]["data"]
    assert elapsed(before_queue["submitted"], before_queue["decode_finished"]) == 2_000_000
    assert elapsed(before_queue["admission"]["at"], before_queue["submitted"]) == 1_000_000
    assert elapsed(before_queue["validation_started"], before_queue["submitted"]) == 3_000_000
    assert elapsed(before_queue["validation_started"], before_queue["decode_finished"]) == 5_000_000
    assert elapsed(after_queue["decode_started"], after_queue["admission"]["at"]) == 5_000_000
    assert elapsed(after_queue["admission"]["at"], after_queue["submitted"]) == 5_000_000

    # Decode can also finish while queue admission is pending.
    candidate = deepcopy(records["invalid_attempt"])
    candidate["data"]["submitted"] = offset(before_queue["decode_started"], -1)
    assert check_readiness_sequence(round_trip([context, receipt, candidate])) == RESOLVED

    # Unknown disposition and known acceptance with unavailable timing both
    # preserve the actual decode and validation clocks.
    for admission in ({"outcome": "unknown"}, {"outcome": "accepted", "at": NOT_EXPOSED}):
        candidate = deepcopy(records["invalid_attempt"])
        candidate["data"].update(admission=admission, outcome="accepted", reason="none")
        assert check_readiness_sequence(round_trip([context, receipt, candidate])) == RESOLVED

    def with_boundary(record, field, value):
        candidate = deepcopy(record)
        if field == "admission":
            candidate["data"][field]["at"] = value
        else:
            candidate["data"][field] = value
        return candidate

    impossible_orders = (
        ("invalid_attempt", "decode_started", offset(before_queue["decode_finished"], 1)),
        ("invalid_attempt", "admission", offset(before_queue["submitted"], -1)),
        ("invalid_attempt", "validation_started", offset(before_queue["admission"]["at"], -1)),
        ("deferred_attempt", "validation_finished", offset(after_queue["validation_started"], -1)),
    )
    for name, field, value in impossible_orders:
        candidate = with_boundary(records[name], field, value)
        expect_record_error(candidate, "Reversed monotonic boundaries")

    candidate = deepcopy(records["deferred_attempt"])
    candidate["data"].update(
        validation_started=NOT_EXPOSED,
        validation_finished=offset(after_queue["decode_finished"], -1),
    )
    expect_record_error(candidate, "Reversed monotonic boundaries")

    # With each other point unavailable, every observed point still has both
    # its receipt lower bound and its closure upper bound.
    boundaries = ("submitted", "admission", "decode_started", "decode_finished",
                  "validation_started", "validation_finished")
    sparse = deepcopy(records["invalid_attempt"])
    sparse["data"].update(dict.fromkeys(boundaries, NOT_EXPOSED))
    sparse["data"]["admission"] = {"outcome": "accepted", "at": NOT_EXPOSED}
    for field in boundaries:
        candidate = with_boundary(sparse, field, offset(receipt["data"]["received"], -1))
        expect_error([context, receipt, candidate], reason="Processing before receipt")
        candidate = with_boundary(sparse, field, offset(before_queue["closed"]["at"], 1))
        expect_record_error(candidate, "Reversed monotonic boundaries")

        boundary = before_queue[field]
        if field == "admission":
            boundary = boundary["at"]
        candidate = with_boundary(records["invalid_attempt"], field, {
            **boundary,
            "process_id": "44444444-4444-4444-8444-444444444444",
        })
        expect_record_error(candidate, "Mixed source clock origins")

    candidate = deepcopy(records["decode_error_attempt"])
    candidate["data"]["admission"] = {"outcome": "unknown"}
    expect_error([candidate], field=("admission", "outcome"))
    return len(impossible_orders) + 1 + 3 * len(boundaries) + 1


def check_holding_store(records):
    context, receipt, deferred, retry = (
        deepcopy(records[name]) for name in ("context", "deferred_receipt", "deferred_attempt", "retry_attempt")
    )
    data = deferred["data"]
    handoff = offset(data["validation_started"], 5_000_000)
    data.update(submitted=NOT_APPLICABLE, admission={"outcome": "not_applicable"})
    assert check_readiness_sequence(round_trip([deferred, context, receipt])) == RESOLVED

    # The bounded dependency store can refuse retention after real validation.
    dropped = deepcopy(deferred)
    dropped["data"].update(outcome="dropped", reason="queue_full")
    assert check_readiness_sequence(round_trip([context, receipt, dropped])) == RESOLVED
    assert error_type(dropped) == "queue_full"

    mislabeled = deepcopy(dropped)
    mislabeled["data"].update(submitted=handoff, admission={"outcome": "rejected", "at": handoff, "reason": "queue_full"})
    expect_error([mislabeled], field="outcome")
    mislabeled["data"]["admission"] = {"outcome": "accepted", "at": handoff}
    expect_record_error(mislabeled, "Reversed monotonic boundaries")

    # This handoff belongs to a real retry that the store actually dispatches.
    # Its submission can predate closure of the original inline attempt.
    retry["data"].update(submitted=handoff, admission={"outcome": "accepted", "at": handoff})
    assert elapsed(data["closed"]["at"], handoff) > 0
    assert check_readiness_sequence(round_trip([retry, deferred, receipt, context])) == RESOLVED
    return 2


def check_serialized_validation(records):
    context, receipt, attempt = (records[name] for name in ("context", "partial_receipt", "partial_attempt"))
    started = attempt["data"]["validation_started"]
    data = {
        **attempt["data"],
        "admission": {"outcome": "accepted", "at": offset(started, -1)},
        "decode_started": offset(started, 1_000_000),
        "decode_finished": offset(started, 2_000_000),
    }
    # The elapsed operation includes acceptance checks before decode, decode,
    # and subsequent validation before disposition.
    spanned = {**attempt, "data": data}
    rejected = {**attempt, "data": {
        **data, "outcome": "rejected", "reason": "invalid", "object": {"missing": "not_decoded"},
        "decode_started": NOT_REACHED, "decode_finished": NOT_REACHED,
    }}
    gate = {**rejected, "data": {
        **rejected["data"], "outcome": "ignored", "reason": "none",
        "validation_started": NOT_REACHED, "validation_finished": NOT_REACHED,
        "submitted": NOT_REACHED, "admission": {"outcome": "not_reached"},
    }}
    failed_decode = {**attempt, "data": {
        **data, "outcome": "decode_error", "reason": "decode_error", "object": {"missing": "not_decoded"},
        "validation_finished": data["decode_finished"],
    }}
    for candidate in (spanned, rejected, gate, failed_decode):
        assert check_readiness_sequence(round_trip([candidate, receipt, context])) == RESOLVED

    impossible = (
        ("validation_started", NOT_REACHED, "Validation finished without starting"),
        ("validation_finished", NOT_REACHED, "Decode failure must preserve the started validation operation"),
        ("validation_started", offset(data["decode_finished"], 1), "Reversed monotonic boundaries"),
        ("object", attempt["data"]["object"], "Decode failure cannot claim decoded identity"),
    )
    for field, value, reason in impossible:
        candidate = {**failed_decode, "data": {**failed_decode["data"], field: value}}
        expect_record_error(candidate, reason)
    return len(impossible)


def validate_cl_lifecycle():
    vectors = json.loads((ROOT / "tests/fixtures/cl/lifecycle.json").read_text())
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
    assert elapsed(retry["submitted"], first["closed"]["at"]) > 0
    assert elapsed(retry["validation_started"], retry["submitted"]) == 10_000_000
    assert retry["decode_started"] == retry["decode_finished"] == NOT_APPLICABLE

    for path, outcome, reason in (
        ("invalid", "rejected", "invalid"),
        ("decode_error", "decode_error", "decode_error"),
        ("queue_full", "not_reached", "none"),
        ("cancelled", "cancelled", "cancelled"),
    ):
        assert sequence("context", path + "_receipt") == RESOLVED
        assert sequence("context", path + "_attempt", path + "_receipt") == RESOLVED
        observed = data(path + "_attempt")
        assert (observed["outcome"], observed["reason"]) == (outcome, reason)

    refused = data("queue_full_attempt")
    assert (refused["admission"]["outcome"], refused["admission"]["reason"]) == ("rejected", "queue_full")
    assert elapsed(refused["decode_finished"], refused["decode_started"]) == 5_000_000
    assert elapsed(refused["submitted"], refused["decode_finished"]) == 4_000_000
    assert elapsed(refused["admission"]["at"], refused["submitted"]) == 1_000_000
    assert refused["object"]["kind"] == "beacon_block"
    invalid = data("invalid_attempt")
    assert elapsed(invalid["validation_finished"], invalid["validation_started"]) == 10_000_000
    failed_decode = data("decode_error_attempt")
    assert elapsed(failed_decode["decode_finished"], failed_decode["decode_started"]) == 7_000_000
    assert failed_decode["submitted"] == NOT_REACHED
    assert failed_decode["admission"] == {"outcome": "not_reached"}
    assert failed_decode["closed"]["cause"] == "resolved"
    for path in ("decode_error", "queue_full", "cancelled"):
        observed = data(path + "_attempt")
        assert observed["validation_started"] == observed["validation_finished"] == NOT_REACHED
    for path in ("decode_error", "cancelled"):
        assert data(path + "_attempt")["object"] == {"missing": "not_decoded"}
    assert data("cancelled_attempt")["decode_started"] == data("cancelled_attempt")["decode_finished"] == NOT_REACHED

    expired = data("expired_attempt")
    slot_duration = int(data("context")["chain"]["slot_duration_ns"])
    assert elapsed(expired["closed"]["at"], expired["submitted"]) == 2 * slot_duration + 5_000_000
    assert (expired["outcome"], expired["reason"]) == ("pending", "none")
    assert expired["closed"]["cause"] == "expired"
    assert expired["validation_finished"] == NOT_REACHED
    assert expired["readiness_gaps"]["execution"] == "not_reached"
    stages = ("late_syncing", "native_timeout", "native_cancelled", "late_valid")
    stage_data = [data(name) for name in stages]
    assert [(stage["outcome"], stage["reason"]) for stage in stage_data] == [
        ("syncing", "none"), ("error", "timeout"), ("cancelled", "cancelled"), ("valid", "none"),
    ]
    assert all(elapsed(stage["observed"], expired["closed"]["at"]) > 0 for stage in stage_data)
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
    assert partial["readiness_gaps"]["data_availability"] == "not_exposed"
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
    candidate["data"]["submitted"].update(mono_ns="999000000", unix_ns="1800000000999000000")
    expect_error([ctx, receipt, candidate], reason="Processing before receipt")

    candidate = deepcopy(records["queue_full_attempt"])
    candidate["data"]["submitted"] = NOT_REACHED
    expect_error([ctx, candidate], field=("admission", "outcome"))

    candidate = deepcopy(records["partial_attempt"])
    candidate["data"]["validation_finished"] = NOT_EXPOSED
    candidate["data"]["receipt"] = NOT_EXPOSED
    assert check_readiness_sequence([ctx, records["partial_receipt"], candidate]) == {
        **RESOLVED, "missing_receipt_ids": 1,
    }
    candidate["data"]["validation_finished"] = NOT_REACHED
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
    check_shared_observation(records)
    check_partial_claims(records)
    processing_order_negatives = check_processing_order(records)
    holding_store_negatives = check_holding_store(records)
    serialized_validation_negatives = check_serialized_validation(records)
    return {
        "roundtrip_records": len(records),
        "negative_cases_rejected": 9 + processing_order_negatives + holding_store_negatives + serialized_validation_negatives,
        "lifecycle_and_unresolved_joins": "passed",
        "holding_store_and_serialized_validation": "passed",
        "publication_order_and_stage_context_change": "passed",
        "closure_delivery_and_partial_identity_decisions": "passed",
    }


if __name__ == "__main__":
    print(json.dumps(validate_cl_lifecycle(), indent=2))
