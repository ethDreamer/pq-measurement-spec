"""Saved bandwidth shapes, sequence semantics and real OTLP protobuf round trips."""
import json
import subprocess
import sys
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from bandwidth import SCHEMA, check, check_sequence, accepted_copy, canonical_aggregate
from otlp import encode, decode, any_value

ROOT = Path(__file__).resolve().parents[1]


def validate_bandwidth():
    Draft202012Validator.check_schema(SCHEMA)
    envelope = json.loads((ROOT / 'envelope.schema.json').read_text())
    for key, value in envelope['properties'].items():
        if key != 'event_name':
            assert SCHEMA['properties'][key] == value, key
    assert SCHEMA['required'] == envelope['required']
    examples = json.loads((ROOT / 'bandwidth.examples.json').read_text())
    cases = json.loads((ROOT / 'bandwidth.conformance.json').read_text())
    pq = Draft202012Validator(json.loads((ROOT / 'schema.json').read_text()), format_checker=FormatChecker())
    cl = Draft202012Validator(json.loads((ROOT / 'cl.schema.json').read_text()), format_checker=FormatChecker())
    records = examples + [c['record'] for c in cases['valid']]
    for r in records:
        check(r)
        assert not pq.is_valid(r) and not cl.is_valid(r), 'Traffic is a separately dispatched profile'
        for body in (None, 'Traffic measurement'):
            wire = ExportLogsServiceRequest.FromString(encode([r], display_body=body).SerializeToString())
            assert decode(wire) == [r]
    for c in cases['invalid']:
        try:
            check(c['record'])
        except (ValidationError, ValueError):
            pass
        else:
            raise AssertionError(c['name'])
    for group in ('valid_sequences', 'invalid_sequences'):
        for c in cases[group]:
            for r in c['records']:
                check(r)
            try:
                result = check_sequence(c['records'])
            except ValueError:
                assert group == 'invalid_sequences', c['name']
            else:
                assert group == 'valid_sequences', c['name']
                assert result == c['expected'], c['name']
    assert check_sequence(examples) == {'unresolved_contexts': 0, 'traffic_windows': 1}
    for c in cases['accounting']:
        assert accepted_copy(c['before'], c['payload_bytes'], c['accepted']) == c['expected'], c['name']
    for c in cases['source_selection']:
        assert canonical_aggregate(c['new'], c['legacy'], c['comparable']) == c['expected'], c['name']
    for c in cases['source_conflicts']:
        try:
            canonical_aggregate(c['new'], c['legacy'], c['comparable'])
        except ValueError:
            pass
        else:
            raise AssertionError(c['name'])
    for c in cases['bucket_assignment']:
        delta = int(c['callback_mono_ns']) - int(c['origin_mono_ns'])
        window, remainder = divmod(delta, 1_000_000_000)
        assert (window, remainder // 100_000_000) == (c['expected_window'], c['expected_bucket'])
    # True round trip at uint64 maximum; no signed AnyValue or double conversion.
    sentinel = next(c['record'] for c in cases['valid'] if c['name'] == 'uint64 max')
    assert decode(ExportLogsServiceRequest.FromString(encode([sentinel]).SerializeToString()))[0]['data']['series'][0]['buckets'][0]['rx']['payload_bytes'] == '18446744073709551615'
    for variant in ('structured_body', 'duplicate_attribute', 'wrong_namespace', 'json_nested', 'wrong_error', 'unknown_event'):
        wire = encode([examples[1]])
        log = wire.resource_logs[0].scope_logs[0].log_records[0]
        if variant == 'structured_body':
            log.body.CopyFrom(any_value({'bad': 'body'}))
        elif variant == 'duplicate_attribute':
            log.attributes.add().CopyFrom(log.attributes[0])
        elif variant == 'wrong_namespace':
            next(a for a in log.attributes if a.key == 'eth.cl.traffic.series').key = 'eth.cl.series'
        elif variant == 'json_nested':
            a = next(a for a in log.attributes if a.key == 'eth.cl.traffic.series')
            a.value.CopyFrom(any_value(json.dumps(examples[1]['data']['series'])))
        elif variant == 'wrong_error':
            log.attributes.add(key='error.type', value=any_value('fake_failure'))
        else:
            log.event_name = 'eth.cl.unknown_traffic'
        try:
            for r in decode(wire):
                check(r)
        except (ValidationError, ValueError, KeyError):
            pass
        else:
            raise AssertionError(variant)
    old = json.loads((ROOT / 'examples.json').read_text())
    lifecycle = json.loads((ROOT / 'cl.examples.json').read_text())
    mixed = [old[0], lifecycle[0], *examples]
    assert decode(ExportLogsServiceRequest.FromString(encode(mixed).SerializeToString())) == mixed
    subprocess.run([sys.executable, str(ROOT / 'tools/build_bandwidth_registry.py'), '--check'], check=True)
    return {'examples': len(examples), 'valid_shapes': len(cases['valid']),
            'invalid_shapes_rejected': len(cases['invalid']),
            'valid_sequences': len(cases['valid_sequences']),
            'invalid_sequences_rejected': len(cases['invalid_sequences']),
            'accounting_cases': len(cases['accounting']),
            'canonical_source_cases': len(cases['source_selection']),
            'source_conflicts_rejected': len(cases['source_conflicts']),
            'bucket_assignment_cases': len(cases['bucket_assignment']),
            'protobuf_roundtrip_records': len(records), 'uint64_and_mixed_transport': 'passed',
            'note': 'Fixture checks do not certify client hook placement or measured overhead.'}


if __name__ == '__main__':
    print(json.dumps(validate_bandwidth(), indent=2))
