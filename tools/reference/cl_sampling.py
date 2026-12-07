"""Reference slot sampling shared by the optional CL vote profiles."""
import re

from reference.cl_lifecycle import require

MAX_SLOTS_PER_EPOCH = 64


def check_slot_sampling(sampling):
    """Check invariants beyond the context JSON Schema."""
    positions = sampling["slot_positions"]
    require(positions == sorted(positions), "Sampled slot positions must be sorted")
    require(positions[-1] < sampling["slots_per_epoch"], "Sampled slot position exceeds epoch length")


def parse_slot_sampling(occurrences, slots_per_epoch, *, enabled):
    """Return the effective context policy for one profile's flag occurrences."""
    require(len(occurrences) <= 1, "Repeated vote slot sampling option")
    if not enabled:
        require(not occurrences, "Vote slot sampling requires its profile selector")
        return None

    require(1 <= slots_per_epoch <= MAX_SLOTS_PER_EPOCH, "Unsupported slots per epoch")
    if not occurrences:
        return {"slots_per_epoch": slots_per_epoch, "slot_positions": list(range(slots_per_epoch))}

    positions = []
    for item in occurrences[0].split(","):
        require(re.fullmatch(r"[0-9]+", item), "Expected a decimal slot position")
        digits = item.lstrip("0") or "0"
        require(len(digits) <= len(str(MAX_SLOTS_PER_EPOCH)), "Sampled slot position exceeds epoch length")
        positions.append(int(digits))
    require(len(positions) == len(set(positions)), "Duplicate sampled slot position")
    sampling = {"slots_per_epoch": slots_per_epoch, "slot_positions": sorted(positions)}
    check_slot_sampling(sampling)
    return sampling


def measured_slot(slot, sampling):
    """Apply a validated policy to the signed object's slot at each endpoint."""
    return slot % sampling["slots_per_epoch"] in sampling["slot_positions"]
