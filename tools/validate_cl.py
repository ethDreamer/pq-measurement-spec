"""CL positive/negative shapes, lifecycle joins and actual OTLP protobuf round trips."""
import copy
import json
import subprocess
import sys
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from cl import SCHEMA, VALIDATOR, check, check_sequence
from otlp import encode, decode, any_value
ROOT=Path(__file__).resolve().parents[1]

def validate_cl():
    Draft202012Validator.check_schema(SCHEMA)
    envelope=json.loads((ROOT/'schemas/envelope.schema.json').read_text())
    pq=Draft202012Validator(json.loads((ROOT/'schemas/pq.schema.json').read_text()),format_checker=FormatChecker())
    for key,value in envelope['properties'].items():
        if key!='event_name':assert SCHEMA['properties'][key]==value,key
    assert SCHEMA['required']==envelope['required']
    examples=json.loads((ROOT/'tests/fixtures/cl/examples.json').read_text())
    cases=json.loads((ROOT/'tests/fixtures/cl/conformance.json').read_text())
    records=examples+[v['record'] for v in cases['valid']]
    for r in records:
        check(r);assert not pq.is_valid(r),'CL must never validate as PQ'
        for body in (None,'CL timing'):
            wire=ExportLogsServiceRequest.FromString(encode([r],display_body=body).SerializeToString())
            assert decode(wire)==[r]
    for case in cases['invalid']:
        try:check(case['record'])
        except (ValueError,ValidationError):pass
        else:raise AssertionError(case['name'])
    for category in ['valid_sequences','invalid_sequences']:
        for case in cases[category]:
            for r in case['records']:check(r)
            try:result=check_sequence(case['records'])
            except ValueError:assert category=='invalid_sequences',case['name']
            else:
                assert category=='valid_sequences',case['name']
                for key,value in result.items():assert value==case['expected_'+key],case['name']
    assert check_sequence(examples)=={'unresolved_contexts':0,'unresolved_receipts':0,'missing_receipt_ids':0}
    # Known matched source UTC difference; unrelated monotonic origins are never subtracted.
    pub,rec,proc=examples[2:5]
    for outcome in ("pending", "not_reached"):
        candidate = copy.deepcopy(proc)
        candidate["data"]["admission"] = {"outcome": outcome}
        assert not VALIDATOR.is_valid(candidate)
    candidate = copy.deepcopy(proc)
    candidate["data"]["admission"] = {"outcome": "unknown"}
    check(candidate)
    early = copy.deepcopy(next(c["record"] for c in cases["valid"] if c["name"] == "decode error retains early receipt"))
    early["data"].update(submitted={"missing": "not_reached"}, admission={"outcome": "not_reached"})
    check(early)
    candidate = copy.deepcopy(proc)
    candidate["data"].update(
        submitted={"missing": "not_exposed"},
        admission={"outcome": "accepted", "at": {
            "process_id": proc["process_id"], "unix_ns": "1", "mono_ns": "1",
        }},
    )
    check(candidate)
    try:
        check_sequence([*examples[:4], candidate, *examples[5:]])
    except ValueError as error:
        assert str(error) == "Processing before receipt"
    else:
        raise AssertionError("Admission before the resolved receipt was accepted")
    assert int(rec['data']['received']['unix_ns'])-int(pub['data']['handoff']['unix_ns'])==300000000
    assert int(proc['data']['decode_started']['mono_ns']) - int(proc['data']['submitted']['mono_ns']) == 500000
    sentinel = next(c['record'] for c in cases['valid'] if c['name'] == 'self-built envelope uint64 max sentinel')
    assert decode(ExportLogsServiceRequest.FromString(encode([sentinel]).SerializeToString()))[0]['data']['object']['builder_index'] == '18446744073709551615'
    assert int(proc['data']['validation_finished']['mono_ns'])-int(proc['data']['validation_started']['mono_ns'])==20000000
    for variant in ['wrong_prefix','duplicate_nested','structured_body','wrong_error','unknown_event']:
        wire=encode([examples[3]]);log=wire.resource_logs[0].scope_logs[0].log_records[0]
        if variant=='wrong_prefix':log.attributes.add().CopyFrom(next(a for a in encode([examples[2]]).resource_logs[0].scope_logs[0].log_records[0].attributes if a.key=='eth.cl.object'));log.attributes[-1].key='pq.object'
        elif variant=='duplicate_nested':
            a=next(a for a in log.attributes if a.key=='eth.cl.message');a.value.kvlist_value.values.add().CopyFrom(a.value.kvlist_value.values[0])
        elif variant=='structured_body':log.body.CopyFrom(any_value({'bad':'body'}))
        elif variant=='wrong_error':log.attributes.add(key='error.type',value=any_value('invented_failure'))
        else:log.event_name='eth.cl.unregistered'
        try:decode(wire)
        except (ValueError,KeyError):pass
        else:raise AssertionError(variant)
    # A JSON string cannot masquerade as a structured CL message.
    wire=encode([examples[3]]);log=wire.resource_logs[0].scope_logs[0].log_records[0]
    next(a for a in log.attributes if a.key=='eth.cl.message').value.CopyFrom(any_value(json.dumps(examples[3]['data']['message'])))
    try:check(decode(wire)[0])
    except (ValueError,ValidationError):pass
    else:raise AssertionError('Stringified nested object accepted')
    # Mixed PQ+CL transport preserves each family's independent namespace.
    old=json.loads((ROOT/'tests/fixtures/pq/examples.json').read_text())
    mixed=[old[0],examples[0],old[1],examples[3]]
    assert decode(ExportLogsServiceRequest.FromString(encode(mixed).SerializeToString()))==mixed
    same_process = copy.deepcopy(examples[0])
    same_process['process_id'] = old[0]['process_id']
    same_process['node_id'] = old[0]['node_id']
    same_process['event_seq'] = 10000
    same_process['data']['clock']['source_process_id'] = same_process['process_id']
    check(same_process)
    assert same_process['context_id'] != old[0]['context_id']
    mixed = [old[0], same_process]
    assert decode(ExportLogsServiceRequest.FromString(encode(mixed).SerializeToString())) == mixed
    subprocess.run([sys.executable,str(ROOT/'tools/build_cl_registry.py'),'--check'],check=True)
    return {'examples':len(examples),'valid_shapes':len(cases['valid']),'invalid_shapes_rejected':len(cases['invalid']),'valid_sequences':len(cases['valid_sequences']),'invalid_sequences_rejected':len(cases['invalid_sequences']),'protobuf_roundtrip_records':len(records),'mixed_family_and_wire_negatives':'passed'}
if __name__=='__main__':print(json.dumps(validate_cl(),indent=2))
