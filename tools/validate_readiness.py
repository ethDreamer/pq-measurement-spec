"""Readiness stage fixtures and semantic negatives; no live-client claims."""
import copy
import json
from pathlib import Path
from jsonschema import ValidationError
from cl import check
from readiness import check_readiness_sequence
from otlp import encode, decode, error_type
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
ROOT = Path(__file__).resolve().parents[1]


def validate_readiness():
    records = json.loads((ROOT / 'tests/fixtures/cl-readiness/examples.json').read_text())
    for r in records:
        check(r)
    zero = {'unresolved_contexts': 0, 'unresolved_receipts': 0, 'missing_receipt_ids': 0, 'unresolved_stage_receipts': 0, 'unresolved_stage_attempts': 0}
    assert check_readiness_sequence(records) == zero
    assert check_readiness_sequence(list(reversed(records)) + [records[-1]]) == zero
    for body in (None, 'Native CL result'):
        wire = ExportLogsServiceRequest.FromString(encode(records, display_body=body).SerializeToString())
        assert decode(wire) == records
    # Late EL result is >two slot durations beyond the terminated validation attempt.
    attempt = records[7]['data']
    late = records[-2]['data']
    assert int(late['observed']['mono_ns']) - int(attempt['closed']['at']['mono_ns']) > 24000000000
    assert attempt['readiness_gaps']['execution'] == 'not_exposed'
    # DA can finish before gossip validation terminal; don't impose a global stage order.
    assert int(records[9]['data']['observed']['mono_ns']) < int(attempt['closed']['at']['mono_ns'])
    only_stage = [records[-2]]
    assert check_readiness_sequence(only_stage) == {**zero, 'unresolved_contexts':1, 'unresolved_stage_receipts':1, 'unresolved_stage_attempts':1}
    cases = []
    def case(name, mutate):
        candidate = copy.deepcopy(records)
        mutate(candidate)
        cases.append((name, candidate))
    case('invalid stage/outcome combination', lambda r: r[8]['data'].update(outcome='valid'))
    case('block cannot claim envelope DA', lambda r: r[8]['data'].update(stage='data_availability'))
    case('UTC occurrence mismatch', lambda r: r[-2].update(timestamp_unix_ns='1'))
    case('foreign source clock', lambda r: r[-2]['data']['observed'].update(process_id=records[0]['process_id']))
    case('foreign local reference', lambda r: r[-2]['data']['related_attempt'].update(process_id=records[0]['process_id']))
    case('decoded identity required', lambda r: r[-2]['data'].update(object={'missing':'not_decoded'}))
    case('wrong cause object', lambda r: r[-2]['data']['object'].update(slot=84))
    case('wrong cause receipt', lambda r: r[-2]['data']['related_receipt'].update(id='recv-0'))
    case('error must not claim none', lambda r: r[-1]['data'].update(reason='none'))
    case('success cannot carry invalid input', lambda r: r[8]['data'].update(reason='invalid_object'))
    case('DA invalid input uses the error outcome', lambda r: r[9]['data'].update(outcome='invalid', reason='invalid_object'))
    case('execution invalid input uses the native invalid outcome',
         lambda r: r[-1]['data'].update(outcome='error', reason='invalid_object'))
    case('invalid block hash requires an execution status',
         lambda r: r[8]['data'].update(outcome='error', reason='invalid_block_hash'))
    case('known message conflict', lambda r: r[-2]['data']['message'].update(gossip_id='0xabab'))
    case('duplicate stage identity', lambda r: r[-1]['data'].update(stage_id=r[-2]['data']['stage_id']))
    case('unavailable hook cannot emit stage', lambda r: r[1]['data']['coverage'][1]['hooks']['execution_validation'].update(status='not_exposed'))
    for name, candidate in cases:
        try:
            check_readiness_sequence(candidate)
        except (ValueError, ValidationError):
            pass
        else:
            raise AssertionError(name)
    # All actual terminal outcomes remain usable, including INVALID and cancellation.
    for outcome, reason in [('invalid','invalid_object'),('invalid','invalid_block_hash'),('accepted','none'),('cancelled','cancelled'),('error','timeout')]:
        r=copy.deepcopy(records[-1]);r['data'].update(outcome=outcome,reason=reason)
        check(r)
        assert decode(ExportLogsServiceRequest.FromString(encode([r]).SerializeToString())) == [r]
    # A later actual EL rejection remains separate from accepted application validation.
    invalid_el = copy.deepcopy(records[-2])
    invalid_el["data"].update(outcome="invalid", reason="invalid_object")
    with_invalid_el = [*records[:-2], invalid_el, records[-1]]
    assert invalid_el["data"]["related_attempt"] == attempt["attempt"]
    assert attempt["outcome"] == "accepted"
    assert check_readiness_sequence(decode(encode(with_invalid_el))) == zero
    # The actual self-build sentinel must remain a decimal string through OTLP.
    r=copy.deepcopy(records[-1]);r['data']['object']['builder_index']='18446744073709551615';check(r)
    assert decode(ExportLogsServiceRequest.FromString(encode([r]).SerializeToString())) == [r]
    # Keep invalid input distinct from operational failures on either side of gossip acceptance.
    for index, stage, other_error in [(8, 'import', 'storage_error'), (9, 'data_availability', 'rpc_error')]:
        for reason in ('invalid_object', other_error):
            candidate = copy.deepcopy(records)
            result = candidate[index]
            assert result['data']['stage'] == stage
            result['data'].update(outcome='error', reason=reason)
            assert error_type(result) == reason
            wire = ExportLogsServiceRequest.FromString(encode(candidate).SerializeToString())
            assert decode(wire) == candidate
            assert check_readiness_sequence(candidate) == zero
    return {'records':len(records),'stage_records':6,'negative_cases':len(cases),'late_and_parallel_stages':'passed','reordering_retry_unresolved_refs':'passed','protobuf_roundtrip':'passed'}

if __name__ == '__main__':
    print(json.dumps(validate_readiness(), indent=2))
