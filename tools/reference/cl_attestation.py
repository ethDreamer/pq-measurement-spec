"""Reference sampling and effective subscription history for one attestation scope."""
from hashlib import sha256

from reference.cl_lifecycle import require


def measured_slot(slot, sampling):
    """Apply the same schedule to the object's slot at each endpoint."""
    slots, sampled = sampling["slots_per_epoch"], sampling["slots_sampled"]
    width, remainder = divmod(slots, sampled)
    require(remainder == 0 and width > 0, "Sample count must divide slots per epoch")
    epoch, position = divmod(slot, slots)
    block, phase = divmod(epoch, width)
    stratum, offset = divmod(position, width)
    seed = bytes.fromhex(sampling["seed"][2:])
    digest = sha256(seed + block.to_bytes(8, "little") + stratum.to_bytes(8, "little")).digest()
    shift = int.from_bytes(digest[:8], "little")
    return offset == (phase + shift) % width


def subscription_intervals(history):
    """Return bracketed, known states for one process/context/fork.

    Input data is shape-checked and deduplicated by process/event sequence.
    Boundaries are real source points; consumers compare local monotonic time
    and retain uncertainty around equal or cross-host times.
    """
    members = previous = None
    intervals = []
    for event in sorted(history, key=lambda e: e["subscription_seq"]):
        seq = event["subscription_seq"]
        at = event["observed"]
        operation, subnets = event["operation"], set(event["subnets"])
        require(seq != 0 or operation == "snapshot", "Subscription history must start with a snapshot")
        if previous is not None:
            prior_seq, prior_at = previous
            require(seq > prior_seq, "Reused subscription sequence")
            start, end = int(prior_at["mono_ns"]), int(at["mono_ns"])
            require(end >= start, "Subscription occurrence moved backwards")
            if seq != prior_seq + 1:
                members = None
            elif members is not None and start < end:
                intervals.append((prior_at, at, frozenset(members)))

        if operation == "snapshot":
            require(members is None or members == subnets, "Snapshot conflicts with continuous subscription history")
            members = subnets
        elif members is not None:
            if operation == "subscribe":
                require(not members & subnets, "Subscription did not change effective state")
                members.update(subnets)
            else:
                require(subnets <= members, "Unsubscription did not change effective state")
                members.difference_update(subnets)
        previous = (seq, at)
    return intervals
