"""Reference rules for CL publication closure, first observation and partial identity."""

from collections import defaultdict
from collections.abc import Mapping
from typing import Literal, NamedTuple


class Point(NamedTuple):
    process_id: str
    unix_ns: str
    mono_ns: str


MissingPoint = Literal["not_reached", "not_exposed", "not_applicable"]
Boundary = Point | MissingPoint
PublicationFailure = Literal["no_peers", "queue_full", "encode_error", "invalid", "cancelled", "timeout", "other"]
MessageKey = tuple[str, str, str]


class PublicationResult(NamedTuple):
    kind: Literal["success", "duplicate", "failure"]
    returned: Point | None = None
    failure_reason: PublicationFailure | None = None


class ClosedPublication(NamedTuple):
    invoked: Boundary
    returned: Boundary
    outcome: str
    reason: str
    terminal: Point


PublicationDecision = ClosedPublication | Literal["unsupported"]


def publication_at_opportunity(
    handoff: Point,
    now: Point,
    slot_duration_ns: int,
    invoked: Boundary,
    result: PublicationResult | None = None,
    *,
    result_observation_timed_out: bool = False,
    closed: PublicationDecision | None = None,
) -> PublicationDecision | None:
    """Close once from facts available at this actual source opportunity.

    All points use the handoff process clock. A confirmed non-invocation by
    this opportunity is 'not_reached'; absent knowledge is 'not_exposed'.
    A result is a definitive protocol disposition, including a pre-call
    failure or actual operation timeout. Absence alone is not a failure.
    None leaves observation pending. 'unsupported' means known success
    lacks required source points and its path must be declared incomplete.
    """
    if closed is not None:
        return closed

    observed = [handoff]
    if isinstance(invoked, Point):
        observed.append(invoked)
    if result is not None and result.returned is not None:
        observed.append(result.returned)
    observed.append(now)
    mono_points = [int(point.mono_ns) for point in observed]
    require(all(point.process_id == handoff.process_id for point in observed), "Mixed publication clock origins")
    require(mono_points == sorted(mono_points), "Reversed monotonic publication points")

    if result is None:
        expired = mono_points[-1] - mono_points[0] >= 2 * slot_duration_ns
        if expired or result_observation_timed_out:
            return ClosedPublication(invoked, "not_exposed", "not_observed", "timeout", now)
        return None

    returned = result.returned
    if invoked == "not_reached":
        require(
            result.kind == "failure" and returned is None,
            "A definitive pre-invocation result requires a local failure without a library return",
        )
    if invoked == "not_applicable":
        require(returned is None, "Library return cannot occur on an inapplicable path")
    if result.kind == "success":
        if not isinstance(invoked, Point) or returned is None:
            return "unsupported"
        outcome, reason = "accepted", "none"
    elif result.kind == "duplicate":
        outcome, reason = "duplicate_suppressed", "duplicate"
    else:
        outcome, reason = "failed", result.failure_reason or "other"
    if returned is None:
        returned = invoked if invoked in ("not_reached", "not_applicable") else "not_exposed"
    return ClosedPublication(invoked, returned, outcome, reason, now)


OBSERVATION_WINDOW_SLOTS = 64
OBSERVATION_KEY_LIMIT = 4_096


class ObservationScope(NamedTuple):
    chain: tuple[str, int, str]  # Genesis root, genesis time, slot duration.
    protocol: str
    protocol_variant: str
    gossip_id_rule: str
    mode: str
    source: str
    hooks: str  # Local equivalence class of declared boundaries and clock semantics.


class Observation(NamedTuple):
    process_id: str
    receipt_id: str
    context_id: str
    scope: ObservationScope
    first_slot: int

    @property
    def expires_at_slot(self) -> int:
        return self.first_slot + OBSERVATION_WINDOW_SLOTS

    def receipt(self):
        return {"process_id": self.process_id, "id": self.receipt_id}


class SuppressedObservation(NamedTuple):
    expires_at_slot: int


ObservationKey = tuple[str, ObservationScope, MessageKey]
ObservationEntry = Observation | SuppressedObservation


class ObservationDecision(NamedTuple):
    entry: ObservationEntry | None
    emit_receipt: bool
    incomplete_until_slot: int | None
    tracking_lost: bool = False

    @property
    def binding(self) -> Observation | None:
        return self.entry if isinstance(self.entry, Observation) else None


def observation_key(
    process_id: str, scope: ObservationScope, object_kind: str, message: dict,
) -> ObservationKey | None:
    key = message_key(object_kind, message)
    if key is None:
        return None
    return (process_id, scope, key)


def observation_loss_until(previous_until: int | None, untracked_expiry: int) -> int:
    """Combine the expiry of lost key evidence with any existing loss horizon."""
    return untracked_expiry if previous_until is None else max(previous_until, untracked_expiry)


def observe_delivery(
    process_id: str,
    new_receipt_id: str,
    context_id: str,
    scope: ObservationScope,
    observed_slot: int,
    object_kind: str,
    message: dict,
    retained: Mapping[ObservationKey, ObservationEntry] | None,
    *,
    incomplete_until_slot: int | None = None,
    known_duplicate_in_window: bool = False,
) -> ObservationDecision:
    """Choose the actual first observation to carry, and whether it is new.

    Slots are nondecreasing observed slot numbers, never parsed from objects.
    Supply the process's retained keys and the applicable loss horizon. Pass
    None for retained when a lookup or reservation cannot be made nonblocking.
    Retire expired entries and account for early eviction with observation_loss_until.
    Commit returned keyed entries and loss updates atomically with competing copies,
    before export. A suppressed entry carries evidence for its key without a receipt.
    Use a context-specific hook scope if equivalence with other contexts is unknown.
    """
    key = observation_key(process_id, scope, object_kind, message)
    if key is not None:
        prior = retained.get(key) if retained is not None else None
        if isinstance(prior, Observation):
            require(
                prior.process_id == process_id and prior.scope == scope,
                "Retained observation outside lookup scope",
            )
            require(observed_slot >= prior.first_slot, "Observation slots moved backwards")
            if observed_slot < prior.expires_at_slot:
                return ObservationDecision(prior, False, incomplete_until_slot)

        suppressed = isinstance(prior, SuppressedObservation) and observed_slot < prior.expires_at_slot
        if suppressed and known_duplicate_in_window:
            return ObservationDecision(prior, False, incomplete_until_slot)

        expires_at_slot = observed_slot + OBSERVATION_WINDOW_SLOTS
        if retained is None or (prior is None and len(retained) >= OBSERVATION_KEY_LIMIT):
            until = observation_loss_until(incomplete_until_slot, expires_at_slot)
            return ObservationDecision(None, False, until, tracking_lost=True)

        incomplete = incomplete_until_slot is not None and observed_slot < incomplete_until_slot
        if incomplete or suppressed or known_duplicate_in_window:
            # An uncertain copy could start a later window for this key alone.
            entry = SuppressedObservation(expires_at_slot)
            return ObservationDecision(entry, False, incomplete_until_slot)
    elif known_duplicate_in_window:
        return ObservationDecision(None, False, incomplete_until_slot)

    binding = Observation(process_id, new_receipt_id, context_id, scope, observed_slot)
    return ObservationDecision(binding, True, incomplete_until_slot)


def bind_attempt(observation: Observation | None, scope: ObservationScope, attempt_id: str, admitted: Point):
    """Bind a real attempt to a carried first observation under compatible hooks."""
    if observation is None or observation.scope != scope:
        return None
    require(admitted.process_id == observation.process_id, "Admission uses a foreign source clock")
    return {
        "context_id": observation.context_id,
        "attempt": {"process_id": observation.process_id, "id": attempt_id},
        "receipt": observation.receipt(),
        "admitted": admitted._asdict(),
    }


def require(ok, message):
    if not ok:
        raise ValueError(message)


def message_key(object_kind: str, message: dict) -> MessageKey | None:
    if "gossip_id" in message:
        return (object_kind, message["topic"], message["gossip_id"])
    return None


def ref_key(ref):
    if "id" in ref:
        return (ref["process_id"], ref["id"])
    return None


def merge_object_claims(known, observed, conflict):
    for field, value in observed.items():
        if isinstance(value, dict) or field == "missing":
            continue  # Explicit gaps supply no known object field.
        require(field not in known or known[field] == value, conflict)
        known[field] = value


def check_causal_identity(records, contexts):
    """Check identities sharing a receipt or attempt even if causal rows are missing."""
    kind, node, network = None, None, None
    receipt_context, receipt_message, message_id = None, None, None
    attempt_messages = set()
    object_fields = {}
    for record in records:
        data = record["data"]
        name = record["event_name"]
        context_id = record["context_id"]
        context = contexts.get((record["process_id"], context_id))
        if kind is None:
            kind, node = data["object_kind"], record["node_id"]
        require(kind == data["object_kind"], "Receipt or attempt kind mismatch")
        require(node == record["node_id"], "Receipt or attempt node mismatch")
        if context is not None:
            chain = context["data"]["chain"]
            require(network is None or network == chain, "Stage reference network conflict")
            network = chain
        message = message_key(kind, data["message"])
        if message is not None:
            require(message_id is None or message_id == message, "Conflicting IDs for one receipt or attempt")
            message_id = message
        merge_object_claims(object_fields, data.get("object", {}), "Conflicting causal object identity")

        if name != "eth.cl.object_stage":
            require(receipt_context is None or receipt_context == context_id, "Receipt context changed")
            receipt_context = context_id
            claim = message if message is not None else data["message"]["missing"]
            if name == "eth.cl.object_received":
                receipt_message = claim
            else:
                attempt_messages.add(claim)

    if receipt_message is not None:
        for claim in attempt_messages:
            resolves_gap = receipt_message == "not_exposed" and isinstance(claim, tuple)
            require(claim == receipt_message or resolves_gap, "Known receipt message changed")
    # Without a receipt row, the attempts must still admit a possible original.
    require(
        "not_applicable" not in attempt_messages or attempt_messages == {"not_applicable"},
        "Incompatible message markers for one receipt",
    )


def check_partial_identity(records, contexts):
    """Check same-context messages and carried causal refs without arrival order."""
    by_receipt = defaultdict(list)
    by_attempt = defaultdict(list)
    receipts_by_attempt = {}
    by_context_message = {}
    for record in records:
        data = record["data"]
        name = record["event_name"]
        if name == "eth.cl.context":
            continue

        message = message_key(data["object_kind"], data["message"])
        if message is not None and "object" in data:
            key = (record["process_id"], record["context_id"], message)
            known = by_context_message.setdefault(key, {})
            merge_object_claims(known, data["object"], "Conflicting object identity in one context")

        receipt = ref_key(data["receipt"]) if "receipt" in data else None
        attempt = ref_key(data["attempt"]) if "attempt" in data else None
        if name == "eth.cl.object_stage":
            receipt = ref_key(data["related_receipt"])
            attempt = ref_key(data["related_attempt"])
        if attempt is not None:
            by_attempt[attempt].append(record)
            if receipt is not None:
                known_receipt = receipts_by_attempt.setdefault(attempt, receipt)
                require(known_receipt == receipt, "Stage receipt and attempt disagree")
        elif receipt is not None:
            by_receipt[receipt].append(record)

    # Receipt associations can be carried by a different row from the claim.
    for attempt, claims in by_attempt.items():
        receipt = receipts_by_attempt.get(attempt)
        if receipt is None:
            check_causal_identity(claims, contexts)
        else:
            by_receipt[receipt].extend(claims)
    for claims in by_receipt.values():
        check_causal_identity(claims, contexts)
