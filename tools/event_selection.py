"""Reference selector contract checks, not a client CLI implementation."""
import json
from pathlib import Path
from el import METRIC_SPECS

ROOT = Path(__file__).resolve().parents[1]


def registered_events(schema):
    return set(json.loads((ROOT / schema).read_text())["properties"]["event_name"]["enum"])


def select_events(occurrences):
    """Accept zero or one complete --telemetry-events argument value."""
    el_metrics = set(METRIC_SPECS.keys())
    families = {"pq": registered_events("schemas/pq.schema.json"), "cl": registered_events("schemas/cl.schema.json"),
                "bandwidth": registered_events("schemas/bandwidth.schema.json"),
                "el_frames": el_metrics, "el_frames_mempool": el_metrics}
    if len(occurrences) > 1:
        raise ValueError("Repeated --telemetry-events option")
    selected = set()
    chosen = set()
    for value in occurrences:
        for item in value.split(","):
            if item not in families:
                raise ValueError("Unknown or empty selector")
            chosen.add(item)
            selected.update(families[item])
    if "el_frames_mempool" in chosen and "el_frames" not in chosen:
        raise ValueError("el_frames_mempool requires el_frames")
    return selected


def validate_selection():
    pq = registered_events("schemas/pq.schema.json")
    cl = registered_events("schemas/cl.schema.json")
    bandwidth = registered_events("schemas/bandwidth.schema.json")
    el_metrics = set(METRIC_SPECS.keys())
    assert bandwidth == {"eth.cl.traffic_context", "eth.cl.traffic_object_bytes"}
    assert bandwidth.isdisjoint(pq | cl | el_metrics)
    assert len(pq) == 11 and len(cl) == 5 and len(el_metrics) == 5
    assert "eth.cl.object_stage" in cl and pq.isdisjoint(cl) and el_metrics.isdisjoint(pq | cl)
    valid = [([], set()), (["pq"], pq), (["cl"], cl), (["pq,cl"], pq | cl),
             (["cl,pq"], pq | cl), (["cl,cl"], cl), (["pq,pq,cl"], pq | cl)]
    valid += [(["bandwidth"], bandwidth), (["pq,cl,bandwidth"], pq | cl | bandwidth),
              (["bandwidth,pq"], bandwidth | pq), (["bandwidth,bandwidth"], bandwidth)]
    valid += [(["el_frames"], el_metrics), (["el_frames,el_frames_mempool"], el_metrics),
              (["el_frames_mempool,el_frames"], el_metrics), (["el_frames,el_frames"], el_metrics),
              (["pq,cl,bandwidth,el_frames"], pq | cl | bandwidth | el_metrics)]
    for occurrences, expected in valid:
        assert select_events(occurrences) == expected, occurrences
    invalid = [[""], [","], ["pq,"], [",cl"], ["pq,,cl"], ["pq, cl"],
               ["cl\n"], ["CL"], ["*"], ["unknown"], ["cl-readiness"],
               ["pq,cl-readiness"], ["pq", "cl"], ["cl", "cl"]]
    invalid += [["Bandwidth"], ["bandwidth,"], ["bandwidth", "pq"]]
    invalid += [["el_frames_mempool"], ["pq,el_frames_mempool"], ["EL_FRAMES"],
                ["el_frames,"], ["el_frames", "el_frames_mempool"]]
    for occurrences in invalid:
        try:
            select_events(occurrences)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid selector accepted: {occurrences}")
    return {"valid_cases": len(valid), "invalid_cases_rejected": len(invalid),
            "pq_events": len(pq), "cl_events": len(cl), "bandwidth_events": len(bandwidth),
            "el_metrics": len(el_metrics), "native_stages_selected_by_cl": True}
