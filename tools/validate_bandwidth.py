"""Saved bandwidth context shapes, sequence semantics, OTLP round trips and metric registry checks."""
import json
import subprocess
import sys
from pathlib import Path
import yaml
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from bandwidth import SCHEMA, CATEGORIES, check, check_sequence
from otlp import encode, decode, any_value

ROOT = Path(__file__).resolve().parents[1]
METRICS = {'eth.cl.gossip.io': 'By', 'eth.cl.gossip.messages': '{message}', 'eth.cl.gossip.capture.dropped': '{message}'}


def check_metric_registry():
    groups = yaml.safe_load((ROOT / 'registry/bandwidth_metrics.yaml').read_text())['groups']
    attributes = {a['id']: a for g in groups if g['type'] == 'attribute_group' for a in g['attributes']}
    members = lambda name: {m['value'] for m in attributes[name]['type']['members']}
    assert members('eth.cl.gossip.category') == CATEGORIES
    assert members('eth.cl.gossip.representation') == {'complete_payload', 'partial_body', 'partial_metadata'}
    assert members('network.io.direction') == {'receive', 'transmit'}
    metrics = {g['metric_name']: g for g in groups if g['type'] == 'metric'}
    assert {name: g['unit'] for name, g in metrics.items()} == METRICS
    for name, g in metrics.items():
        assert g['instrument'] == 'counter', name
        required = {a['ref'] for a in g['attributes'] if a['requirement_level'] == 'required'}
        expected = {'network.io.direction'} if name.endswith('.dropped') else {'eth.cl.gossip.category', 'eth.cl.gossip.representation', 'network.io.direction'}
        assert required == expected, name
    return len(metrics)


def validate_bandwidth():
    Draft202012Validator.check_schema(SCHEMA)
    envelope = json.loads((ROOT / 'schemas/envelope.schema.json').read_text())
    for key, value in envelope['properties'].items():
        if key != 'event_name':
            assert SCHEMA['properties'][key] == value, key
    assert SCHEMA['required'] == envelope['required']
    examples = json.loads((ROOT / 'tests/fixtures/bandwidth/examples.json').read_text())
    cases = json.loads((ROOT / 'tests/fixtures/bandwidth/conformance.json').read_text())
    pq = Draft202012Validator(json.loads((ROOT / 'schemas/pq.schema.json').read_text()), format_checker=FormatChecker())
    cl = Draft202012Validator(json.loads((ROOT / 'schemas/cl.schema.json').read_text()), format_checker=FormatChecker())
    records = examples + [c['record'] for c in cases['valid']]
    for r in records:
        check(r)
        assert not pq.is_valid(r) and not cl.is_valid(r), 'Traffic context is a separately dispatched profile'
        for body in (None, 'Traffic context'):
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
            try:
                result = check_sequence(c['records'])
            except ValueError:
                assert group == 'invalid_sequences', c['name']
            else:
                assert group == 'valid_sequences', c['name']
                assert result == c['expected'], c['name']
    for variant in ('structured_body', 'duplicate_attribute', 'wrong_namespace', 'json_nested', 'wrong_error', 'removed_bucket_event'):
        wire = encode([examples[0]])
        log = wire.resource_logs[0].scope_logs[0].log_records[0]
        if variant == 'structured_body':
            log.body.CopyFrom(any_value({'bad': 'body'}))
        elif variant == 'duplicate_attribute':
            log.attributes.add().CopyFrom(log.attributes[0])
        elif variant == 'wrong_namespace':
            next(a for a in log.attributes if a.key == 'eth.cl.traffic.descriptors').key = 'eth.cl.descriptors'
        elif variant == 'json_nested':
            a = next(a for a in log.attributes if a.key == 'eth.cl.traffic.descriptors')
            a.value.CopyFrom(any_value(json.dumps(examples[0]['data']['descriptors'])))
        elif variant == 'wrong_error':
            log.attributes.add(key='error.type', value=any_value('fake_failure'))
        else:
            log.event_name = 'eth.cl.traffic'
        try:
            for r in decode(wire):
                check(r)
        except (ValidationError, ValueError, KeyError):
            pass
        else:
            raise AssertionError(variant)
    old = json.loads((ROOT / 'tests/fixtures/pq/examples.json').read_text())
    lifecycle = json.loads((ROOT / 'tests/fixtures/cl/examples.json').read_text())
    mixed = [old[0], lifecycle[0], *examples]
    assert decode(ExportLogsServiceRequest.FromString(encode(mixed).SerializeToString())) == mixed
    metrics = check_metric_registry()
    subprocess.run([sys.executable, str(ROOT / 'tools/build_bandwidth_registry.py'), '--check'], check=True)
    return {'examples': len(examples), 'valid_shapes': len(cases['valid']),
            'invalid_shapes_rejected': len(cases['invalid']),
            'valid_sequences': len(cases['valid_sequences']),
            'invalid_sequences_rejected': len(cases['invalid_sequences']),
            'protobuf_roundtrip_records': len(records), 'mixed_transport': 'passed',
            'registered_metrics': metrics,
            'note': 'Fixture checks do not certify client hook placement or measured overhead.'}


if __name__ == '__main__':
    print(json.dumps(validate_bandwidth(), indent=2))
