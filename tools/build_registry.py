"""Generate the Weaver projection; nested JSON Schema/lifecycle checks remain required."""
import argparse
import json
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "schemas/pq.schema.json").read_text())
EVENTS = SCHEMA["properties"]["event_name"]["enum"]
COMMON = {
    "eth.telemetry.schema_version": ("string", "Wire contract version; selects the normalized record and OTLP mapping.", "eth.telemetry/0.6"),
    "eth.telemetry.event_seq": ("int", "Logical sequence assigned before export admission; unique within the process instance.", 42),
    "eth.telemetry.context_id": ("string", "Immutable context identifier scoped to the emitting process instance.", "context-1"),
    "eth.telemetry.mode": ("string", "Production observations, separate experiments, or replayed workloads.", "production"),
}
RESOURCES = {
    "eth.node.id": ("string", "Stable operator-assigned logical node grouping; shared by associated BN and VC processes.", "lighthouse-1"),
    "service.name": ("string", "Logical service name; reuse the OpenTelemetry service.name convention.", "lighthouse-bn"),
    "service.instance.id": ("string", "Unique process-lifetime service instance UUID, regenerated on restart; reuse the OpenTelemetry service.instance.id convention.", "11111111-1111-4111-8111-111111111111"),
}
BRIEFS = {
    "wap_service": "Provider response to one sampled inbound Waggle piece request.",
    "context": "Immutable chain, implementation, clock/hook and deployment context.",
    "aggregate_received": "First complete aggregate delivery to full-object application processing.",
    "aggregate_receive_incomplete": "Terminal native receive tracking without a complete application delivery.",
    "aggregate_processed": "Terminal observation of a validation attempt and its proposal-pool outcome.",
    "aggregate_publication": "One actual application publication attempt, including local failure.",
    "validation_batch": "Terminal observation of an actual inseparable validation batch; not an export batch.",
    "operation_admitted": "Admission of one actual backend computation request with fixed inputs.",
    "operation_completed": "Terminal observation of one backend call and result installation.",
    "duty_scheduled": "Actual discovery or revised scheduling of a validator duty.",
    "duty_completed": "Terminal observation of one scheduled duty revision.",
    "aggregate_traffic": "Ten complete or explicitly unknown 100 ms payload-copy buckets for one topic.",
}
FIELD_BRIEFS = {
    "wap": "WAP profile coverage, sampling and hook declarations.",
    "wap_requests": "Sampled per-piece availability, request admission, stream write and provider diagnostics.",
    "wap_suppression_ready": "First visibility of newly verified signer coverage to local publication suppression, or explicit gap.",
    "wap_suppression": "Final observed committee publication suppression check and decision.",
    "request_received": "Provider timestamp at inbound request decoding.",
    "requested_indices": "Unique requested native piece indices in ascending order.",
    "response_offsets_us": "First successful response writes relative to inbound request, in requested index order.",
    "request_tag": "Optional opaque shared request correlation tag.",
    "scheduled_publish_unix_ns": "Nominal publication target for this duty revision; not an abandonment cutoff.",
    "deadline_unix_ns": "Actual cutoff causing abandonment; required only for missed_deadline.",
    "published_at": "Actual accepted publication invocation, or explicit timing gap.",
    "metadata_status": "Whether a complete aggregate object was decoded/constructed; decoded claims are not verified votes.",
    "vote": "Required decoded vote fields, bounded SSZ signer bitlist and state-dependent committee context, with explicit field gaps.",
    "sizes": "Exact whole-object SSZ, observed compressed payload and inner proof byte lengths, or explicit unavailable values.",
    "queued": "Captured eligibility/admission boundary, or an explicit missing reason.",
    "started": "Captured execution-start boundary, or an explicit missing reason.",
    "finished": "Captured execution-finish boundary, or an explicit missing reason.",
    "usable": "Actual installation in the production proposal pool, or an explicit missing reason.",
    "received": "First complete aggregate application delivery timestamp.",
    "invoked": "Actual whole-aggregate origin dissemination invocation or explicit gap.",
    "submitted": "Presentation to the validation queue, including refusals.",
    "admission": "Observed queue disposition, or explicit gap.",
    "closed": "Actual summary closure point and cause.",
    "result": "Local or networking publication result, or unresolved observation.",
    "pool_reason": "Bounded reason for the pool disposition.",
    "backend_finished": "Actual backend API return timestamp, including failures.",
    "ready": "Result installation for its consumer, or an explicit missing reason.",
    "terminal": "Actual terminal observation timestamp.",
    "message": "Full topic and typed native aggregate identity, or pre-publication identity absence.",
    "aggregate_transports": "Effective aggregate identity rules, capture hooks and applicable dissemination policy by transport.",
    "origin_dispatch": "First accepted origin peer-queue handoff, or explicit gap.",
    "tracking": "Process-qualified native receive tracker lifetime reference.",
    "reconstruction_ready": "First availability of the retained validated signed header and reconstruction inputs, or explicit gap.",
    "waggle_progress": "Optional sampled per-index validated retention offsets and header readiness.",
    "wap_acceleration": "Optional duty-selected WAP acceleration eligibility, local admission and termination evidence.",
    "handoff_admission": "Observed disposition of the complete-object networking handoff queue.",
    "attempt": "Process-qualified validation attempt reference.",
    "receipt_attempt": "Original first-receipt attempt reference across deferred retries.",
    "publication": "Process-qualified reference to one actual application publication attempt.",
    "operation": "Process-qualified reference to one actual backend call.",
    "duty": "Process-qualified owning/observed validator duty reference.",
    "batch": "Process-qualified reference to an actual inseparable validation batch.",
    "workload": "Actual per-call computation shape, purpose, inputs and preparation-plan identity.",
    "members": "Unique process-qualified member-attempt references for a real validation batch.",
    "member_count": "Number of unique member attempt references in the real batch.",
    "reason": "Bounded reason for the recorded outcome; normal success uses none.",
    "outcome": "Event-specific terminal or publication outcome; interpret using this event's schema.",
    "pool_outcome": "Actual proposal-pool insertion or coverage outcome; rejection is not availability.",
    "decision_stage": "Stage that supplies the application processing decision.",
    "buckets": "Exactly ten ordered 100 ms RX/TX payload byte/copy observations or explicit missing values.",
    "window_start": "Nominal UTC/monotonic window boundary mapped from a fixed clock anchor.",
    "rx_scope": "Actual RX accounting hook, payload encoding and copy basis.",
    "tx_scope": "Actual TX queue-handoff accounting hook, payload encoding and copy basis.",
    "hooks": "Actual code boundaries and timing scopes; unavailable hooks are explicit.",
    "submission_concurrency": "Cheap pre-admission active/queued snapshot excluding this request.",
    "concurrency": "Execution-start pool snapshot with this job included among active jobs.",
    "claims": "Actual input/output/baseline unique-claim counts where exposed.",
    "credited": "Participation-credit comparison with its exact parent/state, units and definition.",
    "proof_verify_ns": "Nested proof-verification elapsed nanoseconds as an exact decimal string; not additive to validation.",
}


def resolve(definition):
    while "$ref" in definition:
        definition = SCHEMA["$defs"][definition["$ref"].rsplit("/", 1)[1]]
    return definition


def attr_type(definition):
    definition = resolve(definition)
    t = definition.get("type")
    if t == "string": return "string"
    if t == "integer": return "int"
    if t == "boolean": return "boolean"
    if t == "array":
        item = attr_type(definition.get("items", {}))
        if item in ("string", "int", "boolean"): return item + "[]"
    if "const" in definition:
        return "string" if isinstance(definition["const"], str) else "int"
    if "enum" in definition and all(isinstance(v, str) for v in definition["enum"]): return "string"
    return "any"


def model():
    groups = []
    definitions = []
    for key, (typ, brief, example) in {**COMMON, **RESOURCES}.items():
        definitions.append(dict(id=key, type=typ, brief=brief, stability="stable" if key.startswith("service.") else "development", examples=[example]))
    definitions.append(dict(id="error.type", type="string", brief="Bounded failure reason or outcome derived by the event contract; standard OpenTelemetry error classification.", stability="stable", examples=["backend_error", "queue_full"]))
    by_field = {}
    for event in EVENTS:
        for key, value in SCHEMA["$defs"][event[3:]]["properties"].items():
            by_field.setdefault(key, []).append(value)
    for key, shapes in sorted(by_field.items()):
        types = {attr_type(shape) for shape in shapes}
        typ = types.pop() if len(types) == 1 else "any"
        item = dict(id="pq." + key, type=typ,
                    brief=FIELD_BRIEFS.get(key, key.replace("_", " ").capitalize() + "; exact meaning is defined per event in the PQ contract."),
                    stability="development",
                    note="The JSON Schema and spec/pq.md define nested structure, enums, ranges and conditional/lifecycle constraints. Weaver's type check alone is insufficient.")
        if typ in ("string", "string[]"):
            example = next((resolve(v).get("const") for v in shapes if "const" in resolve(v)), None)
            if example is None:
                example = next((resolve(v)["enum"][0] for v in shapes if "enum" in resolve(v)), "example")
            item["examples"] = [[example]] if typ == "string[]" else [example]
        definitions.append(item)
    groups.append(dict(id="registry.eth_telemetry", type="attribute_group", brief="Reusable telemetry metadata, resource identity and PQ payload attributes.", stability="development", attributes=definitions))
    groups.append(dict(id="resource.eth_telemetry", type="entity", brief="Process service instance participating in an operator-defined node group.", stability="development", name="eth.telemetry.service", attributes=[dict(ref=key, requirement_level="required") for key in RESOURCES]))
    for event in EVENTS:
        payload = SCHEMA["$defs"][event[3:]]
        attrs = [dict(ref=key, requirement_level="required") for key in COMMON]
        for key in payload["properties"]:
            attrs.append(dict(ref="pq."+key, requirement_level="required" if key in payload.get("required", []) else "opt_in"))
        if event in {"pq.aggregate_processed", "pq.aggregate_receive_incomplete", "pq.aggregate_publication", "pq.validation_batch", "pq.operation_completed", "pq.duty_completed"}:
            attrs.append(dict(ref="error.type", requirement_level={"conditionally_required": "When the event reports a failure outcome defined in spec/pq.md#otlp-payload-mapping; derived from reason or outcome."}))
        groups.append(dict(id="event."+event, type="event", name=event, brief=BRIEFS[event[3:]], stability="development", attributes=attrs,
                           note="See spec/pq.md for occurrence/timing and spec/common.md for severity. No structured Body. Optional/conditional nested attributes require schemas/pq.schema.json validation; conditions are not fully expressed by this registry projection."))
    return {"groups": groups}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Fail if committed registry differs from schema projection")
    args = parser.parse_args()
    output = yaml.safe_dump(model(), sort_keys=False, width=110)
    path = ROOT / "registry" / "events.yaml"
    if args.check:
        if path.read_text() != output:
            raise SystemExit("Registry drift: run python tools/build_registry.py")
    else:
        path.write_text(output)


if __name__ == "__main__":
    main()
