"""Reference selector contract checks, not a client CLI implementation."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def registered_events(schema):
    return set(json.loads((ROOT / schema).read_text())["properties"]["event_name"]["enum"])


def select_events(occurrences):
    """Accept zero or one complete --telemetry-events argument value."""
    families = {"pq": registered_events("schemas/pq.schema.json"), "cl": registered_events("schemas/cl.schema.json"),
                "bandwidth": registered_events("schemas/bandwidth.schema.json")}
    if len(occurrences) > 1:
        raise ValueError("Repeated --telemetry-events option")
    selected = set()
    for value in occurrences:
        for item in value.split(","):
            if item not in families:
                raise ValueError("Unknown or empty selector")
            selected.update(families[item])
    return selected


def validate_selection():
    pq = registered_events("schemas/pq.schema.json")
    cl = registered_events("schemas/cl.schema.json")
    bandwidth = registered_events("schemas/bandwidth.schema.json")
    assert bandwidth == {"eth.cl.traffic_context", "eth.cl.traffic_object_bytes"}
    assert bandwidth.isdisjoint(pq | cl)
    assert len(pq) == 11 and len(cl) == 5
    assert "eth.cl.object_stage" in cl and pq.isdisjoint(cl)
    valid = [([], set()), (["pq"], pq), (["cl"], cl), (["pq,cl"], pq | cl),
             (["cl,pq"], pq | cl), (["cl,cl"], cl), (["pq,pq,cl"], pq | cl)]
    valid += [(["bandwidth"], bandwidth), (["pq,cl,bandwidth"], pq | cl | bandwidth),
              (["bandwidth,pq"], bandwidth | pq), (["bandwidth,bandwidth"], bandwidth)]
    for occurrences, expected in valid:
        assert select_events(occurrences) == expected, occurrences
    invalid = [[""], [","], ["pq,"], [",cl"], ["pq,,cl"], ["pq, cl"],
               ["cl\n"], ["CL"], ["*"], ["unknown"], ["cl-readiness"],
               ["pq,cl-readiness"], ["pq", "cl"], ["cl", "cl"]]
    invalid += [["Bandwidth"], ["bandwidth,"], ["bandwidth", "pq"]]
    for occurrences in invalid:
        try:
            select_events(occurrences)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid selector accepted: {occurrences}")
    return {"valid_cases": len(valid), "invalid_cases_rejected": len(invalid),
            "pq_events": len(pq), "cl_events": len(cl), "bandwidth_events": len(bandwidth),
            "native_stages_selected_by_cl": True}
