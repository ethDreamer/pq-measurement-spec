"""Reference selector contract checks, not a client CLI implementation."""
import json
from pathlib import Path
from reference.cl_lifecycle import ATTESTATION_SUBSCRIPTION, PTC_VOTE, SINGLE_ATTESTATION

ROOT = Path(__file__).resolve().parents[1]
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
            if item not in {"pq", "cl", "cl-ptc", "cl-attestation", "bandwidth"}:
                raise ValueError("Unknown or empty selector")
            selected.add(item)
    return selected


def select_events(occurrences):
    """Return candidate event names; CL coverage and kind still filter records."""
    families = {"pq": registered_events("schemas/pq.schema.json"),
                "cl": registered_events("schemas/cl.schema.json") - {ATTESTATION_SUBSCRIPTION},
                "cl-ptc": PTC_EVENTS, "cl-attestation": ATTESTATION_EVENTS,
                "bandwidth": registered_events("schemas/bandwidth.schema.json")}
    return set().union(*(families[s] for s in parse_selectors(occurrences)))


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


def validate_selection():
    pq = registered_events("schemas/pq.schema.json")
    cl = registered_events("schemas/cl.schema.json") - {ATTESTATION_SUBSCRIPTION}
    bandwidth = registered_events("schemas/bandwidth.schema.json")
    assert bandwidth == {"eth.cl.traffic_context", "eth.cl.traffic_object_bytes"}
    assert bandwidth.isdisjoint(pq | cl | ATTESTATION_EVENTS)
    assert registered_events("schemas/cl.schema.json") == cl | ATTESTATION_EVENTS
    assert len(pq) == 11 and len(cl) == 5
    assert "eth.cl.object_stage" in cl and pq.isdisjoint(cl)
    valid = [([], set()), (["pq"], pq), (["cl"], cl), (["pq,cl"], pq | cl),
             (["cl,pq"], pq | cl), (["cl,cl"], cl), (["pq,pq,cl"], pq | cl)]
    valid += [(["bandwidth"], bandwidth), (["pq,cl,bandwidth"], pq | cl | bandwidth),
              (["bandwidth,pq"], bandwidth | pq), (["bandwidth,bandwidth"], bandwidth)]
    valid += [(["cl-ptc"], PTC_EVENTS), (["cl,cl-ptc"], cl),
              (["pq,cl-ptc,bandwidth"], pq | PTC_EVENTS | bandwidth)]
    valid += [(["cl-attestation"], ATTESTATION_EVENTS),
              (["cl,cl-attestation"], cl | ATTESTATION_EVENTS),
              (["pq,cl,cl-ptc,cl-attestation,bandwidth"], pq | cl | ATTESTATION_EVENTS | bandwidth)]
    for occurrences, expected in valid:
        assert select_events(occurrences) == expected, occurrences
    invalid = [[""], [","], ["pq,"], [",cl"], ["pq,,cl"], ["pq, cl"],
               ["cl\n"], ["CL"], ["*"], ["unknown"], ["cl-readiness"],
               ["pq,cl-readiness"], ["pq", "cl"], ["cl", "cl"]]
    invalid += [["Bandwidth"], ["bandwidth,"], ["bandwidth", "pq"], ["cl-attestation", "cl"]]
    for occurrences in invalid:
        try:
            select_events(occurrences)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid selector accepted: {occurrences}")
    return {"valid_cases": len(valid), "invalid_cases_rejected": len(invalid),
            "pq_events": len(pq), "cl_events": len(cl), "bandwidth_events": len(bandwidth),
            "native_stages_selected_by_cl": True, "cl_ptc_event_names": len(PTC_EVENTS),
            "cl_attestation_event_names": len(ATTESTATION_EVENTS)}
