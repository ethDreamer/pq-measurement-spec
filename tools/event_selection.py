"""Reference selector contract checks, not a client CLI implementation."""
import json
from pathlib import Path
from reference.cl_lifecycle import ATTESTATION_SUBSCRIPTION, PTC_VOTE, SINGLE_ATTESTATION
from reference.cl_sampling import measured_slot, parse_slot_sampling

ROOT = Path(__file__).resolve().parents[1]
WAP_EVENTS = {"pq.wap_service"}
PTC_EVENTS = {"eth.cl.context", "eth.cl.object_publication", "eth.cl.object_received"}
ATTESTATION_EVENTS = PTC_EVENTS | {ATTESTATION_SUBSCRIPTION}


def registered_events(schema):
    return set(json.loads((ROOT / schema).read_text())["properties"]["event_name"]["enum"])


def parse_selectors(occurrences):
    if len(occurrences) > 1:
        raise ValueError("Repeated --telemetry-events option")
    selected = set()
    for value in occurrences:
        for item in value.split(","):
            if item not in {"pq", "wap", "orbit", "cl", "cl-ptc", "cl-attestation", "bandwidth"}:
                raise ValueError("Unknown or empty selector")
            selected.add(item)
    if "wap" in selected and "pq" not in selected:
        raise ValueError("wap extends pq")
    return selected


def select_events(occurrences):
    """Return candidate event names. Apply profile predicates to shared events."""
    families = {"pq": registered_events("schemas/pq.schema.json") - WAP_EVENTS, "wap": WAP_EVENTS,
                "cl": registered_events("schemas/cl.schema.json") - {ATTESTATION_SUBSCRIPTION},
                "cl-ptc": PTC_EVENTS, "cl-attestation": ATTESTATION_EVENTS,
                "orbit": registered_events("schemas/orbit.schema.json"),
                "bandwidth": registered_events("schemas/bandwidth.schema.json")}
    return set().union(*(families[s] for s in parse_selectors(occurrences)))


def select_pq_record(selectors, record):
    """Profile predicate for normalized records. Disable extension hooks at source."""
    if "pq" not in selectors or record["event_name"] not in registered_events("schemas/pq.schema.json"):
        return False
    extra = record["event_name"] in WAP_EVENTS or any(
        field in record["data"] for field in ("wap", "wap_requests", "wap_acceleration", "wap_suppression_ready",
                                             "wap_suppression"))
    return not extra or "wap" in selectors


def select_cl_record(selectors, record):
    """Apply the selector's profile predicate to an already validated CL record."""
    name, data = record["event_name"], record["data"]
    if name == ATTESTATION_SUBSCRIPTION:
        return "cl-attestation" in selectors
    kind = data["coverage"][0]["object_kind"] if name == "eth.cl.context" else data["object_kind"]
    if kind == PTC_VOTE:
        return "cl-ptc" in selectors and name in PTC_EVENTS
    if kind == SINGLE_ATTESTATION:
        return "cl-attestation" in selectors and name in ATTESTATION_EVENTS
    return "cl" in selectors


def validate_vote_slot_selection():
    selected = parse_selectors(["cl-attestation,cl-ptc"])
    attestation = parse_slot_sampling(["24,04,16,8"], 32, enabled="cl-attestation" in selected)
    assert attestation == parse_slot_sampling(["4,8,16,24"], 32, enabled=True)
    ptc = parse_slot_sampling(["6,10,18,26"], 32, enabled="cl-ptc" in selected)
    overlapping_ptc = parse_slot_sampling(["4,6,10,18,26"], 32, enabled=True)
    assert attestation["slot_positions"] == [4, 8, 16, 24]
    for epoch in range(3):
        for slot in range(epoch * 32, (epoch + 1) * 32):
            assert measured_slot(slot, attestation) == (slot % 32 in (4, 8, 16, 24))
            assert measured_slot(slot, ptc) == (slot % 32 in (6, 10, 18, 26))
            assert not (measured_slot(slot, attestation) and measured_slot(slot, ptc))
            assert (measured_slot(slot, attestation) and measured_slot(slot, overlapping_ptc)) == (slot % 32 == 4)

    for slots_per_epoch in (1, 7, 32, 64):
        default = parse_slot_sampling([], slots_per_epoch, enabled=True)
        explicit = ",".join(str(position) for position in reversed(range(slots_per_epoch)))
        assert default == parse_slot_sampling([explicit], slots_per_epoch, enabled=True)
        assert default == {"slots_per_epoch": slots_per_epoch, "slot_positions": list(range(slots_per_epoch))}
        assert all(measured_slot(slot, default) for slot in range(3 * slots_per_epoch))
    nonstandard = parse_slot_sampling(["0,2,6"], 7, enabled=True)
    assert [slot for slot in range(14) if measured_slot(slot, nonstandard)] == [0, 2, 6, 7, 9, 13]
    assert parse_slot_sampling([], 32, enabled=False) is None

    invalid = [(occurrences, 32, True) for occurrences in (
        [""], [","], ["0,"], [",0"], ["0,,2"], ["0, 2"], [" 0"], ["0\n"],
        ["+1"], ["-1"], ["1.5"], ["1e0"], ["０"], ["32"], ["100"], ["0,0"], ["1,01"],
        ["0", "2"],
    )]
    invalid += [(["4"], 32, False), (["7"], 7, True), ([], 0, True), ([], 65, True)]
    for occurrences, slots_per_epoch, enabled in invalid:
        try:
            parse_slot_sampling(occurrences, slots_per_epoch, enabled=enabled)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid vote slot config accepted: {occurrences}")
    return len(invalid)


def validate_selection():
    pq = registered_events("schemas/pq.schema.json") - WAP_EVENTS
    cl = registered_events("schemas/cl.schema.json") - {ATTESTATION_SUBSCRIPTION}
    bandwidth = registered_events("schemas/bandwidth.schema.json")
    orbit = registered_events("schemas/orbit.schema.json")
    assert len(orbit) == 5 and orbit.isdisjoint(pq | WAP_EVENTS | cl | ATTESTATION_EVENTS | bandwidth)
    assert bandwidth == {"eth.cl.traffic_context", "eth.cl.traffic_object_bytes"}
    assert bandwidth.isdisjoint(pq | cl | ATTESTATION_EVENTS)
    assert registered_events("schemas/cl.schema.json") == cl | ATTESTATION_EVENTS
    assert len(pq) == 11 and len(cl) == 5
    assert "eth.cl.object_stage" in cl and pq.isdisjoint(cl)
    valid = [(["pq,wap"], pq | WAP_EVENTS), (["wap,pq,wap"], pq | WAP_EVENTS),
             ([], set()), (["pq"], pq), (["cl"], cl), (["pq,cl"], pq | cl),
             (["cl,pq"], pq | cl), (["cl,cl"], cl), (["pq,pq,cl"], pq | cl)]
    valid += [(["bandwidth"], bandwidth), (["pq,cl,bandwidth"], pq | cl | bandwidth),
              (["bandwidth,pq"], bandwidth | pq), (["bandwidth,bandwidth"], bandwidth)]
    valid += [(["cl-ptc"], PTC_EVENTS), (["cl,cl-ptc"], cl),
              (["pq,cl-ptc,bandwidth"], pq | PTC_EVENTS | bandwidth)]
    valid += [(["cl-attestation"], ATTESTATION_EVENTS),
              (["cl,cl-attestation"], cl | ATTESTATION_EVENTS),
              (["pq,cl,cl-ptc,cl-attestation,bandwidth"], pq | cl | ATTESTATION_EVENTS | bandwidth)]
    valid += [(["orbit"], orbit), (["cl,orbit"], cl | orbit), (["orbit,pq"], orbit | pq),
              (["orbit,cl-attestation,bandwidth"], orbit | ATTESTATION_EVENTS | bandwidth),
              (["orbit,orbit"], orbit)]
    for occurrences, expected in valid:
        assert select_events(occurrences) == expected, occurrences
    invalid = [["wap"], ["cl,wap"], [""], [","], ["pq,"], [",cl"], ["pq,,cl"], ["pq, cl"],
               ["cl\n"], ["CL"], ["*"], ["unknown"], ["cl-readiness"],
               ["pq,cl-readiness"], ["pq", "cl"], ["cl", "cl"]]
    invalid += [["Orbit"], ["orbit,wap"], ["orbit, cl"], ["orbit", "cl"]]
    invalid += [["Bandwidth"], ["bandwidth,"], ["bandwidth", "pq"], ["cl-attestation", "cl"]]
    for occurrences in invalid:
        try:
            select_events(occurrences)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid selector accepted: {occurrences}")
    return {"valid_cases": len(valid), "invalid_cases_rejected": len(invalid),
            "pq_events": len(pq), "cl_events": len(cl), "bandwidth_events": len(bandwidth), "orbit_events": len(orbit),
            "native_stages_selected_by_cl": True, "cl_ptc_event_names": len(PTC_EVENTS),
            "cl_attestation_event_names": len(ATTESTATION_EVENTS),
            "vote_slot_config_invalid_cases_rejected": validate_vote_slot_selection()}
