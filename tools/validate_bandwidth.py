"""Saved bandwidth context shapes, sequence semantics, OTLP round trips and metric registry checks."""
from copy import deepcopy
import json
import subprocess
import sys
from pathlib import Path
import yaml
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AGGREGATION_TEMPORALITY_DELTA,
    DATA_POINT_FLAGS_NO_RECORDED_VALUE_MASK,
    ScopeMetrics,
)
from bandwidth import (
    SCHEMA, CATEGORIES, RPC_METHODS, DIRECTIONS, DIRECTION_ATTRIBUTE, METHOD_ATTRIBUTE,
    STREAM_METRIC, RPC_METRIC, WAGGLE_CATEGORY, WAGGLE_COMPONENT, WAGGLE_COMPONENTS, WAGGLE_IO,
    WAGGLE_MESSAGES, add_p2p_fixture_metrics, add_waggle_fixture_metrics, check, check_p2p_metric,
    check_sequence, check_waggle_metric, waggle_entry_increments, waggle_series,
)
from otlp import encode, decode, any_value, attributes

ROOT = Path(__file__).resolve().parents[1]
METRICS = {
    'eth.cl.gossip.io': 'By', 'eth.cl.gossip.messages': '{message}',
    'eth.cl.gossip.capture.dropped': '{message}', STREAM_METRIC: 'By', RPC_METRIC: 'By',
    WAGGLE_IO: 'By', WAGGLE_MESSAGES: '{message}',
}
GOSSIP_ATTRIBUTES = {'eth.cl.gossip.category', 'eth.cl.gossip.representation', DIRECTION_ATTRIBUTE}
REQUIRED_ATTRIBUTES = {
    'eth.cl.gossip.io': GOSSIP_ATTRIBUTES,
    'eth.cl.gossip.messages': GOSSIP_ATTRIBUTES,
    'eth.cl.gossip.capture.dropped': {DIRECTION_ATTRIBUTE},
    STREAM_METRIC: {DIRECTION_ATTRIBUTE},
    RPC_METRIC: {METHOD_ATTRIBUTE, DIRECTION_ATTRIBUTE},
    WAGGLE_IO: {WAGGLE_CATEGORY, WAGGLE_COMPONENT, DIRECTION_ATTRIBUTE},
    WAGGLE_MESSAGES: {WAGGLE_CATEGORY, DIRECTION_ATTRIBUTE},
}


def check_metric_registry():
    groups = yaml.safe_load((ROOT / 'registry/bandwidth_metrics.yaml').read_text())['groups']
    attributes = {a['id']: a for g in groups if g['type'] == 'attribute_group' for a in g['attributes']}
    members = lambda name: {m['value'] for m in attributes[name]['type']['members']}
    assert members('eth.cl.gossip.category') == CATEGORIES
    assert members('eth.cl.gossip.representation') == {'complete_payload', 'partial_body', 'partial_metadata'}
    assert members(DIRECTION_ATTRIBUTE) == set(DIRECTIONS.values())
    assert members(METHOD_ATTRIBUTE) == RPC_METHODS
    assert members(WAGGLE_CATEGORY) == {'aggregate'}
    assert members(WAGGLE_COMPONENT) == set(WAGGLE_COMPONENTS)
    metrics = {g['metric_name']: g for g in groups if g['type'] == 'metric'}
    assert {name: g['unit'] for name, g in metrics.items()} == METRICS
    for name, g in metrics.items():
        assert g['instrument'] == 'counter', name
        required = {a['ref'] for a in g['attributes'] if a['requirement_level'] == 'required'}
        assert required == REQUIRED_ATTRIBUTES[name], name
        if name in {STREAM_METRIC, RPC_METRIC, WAGGLE_IO, WAGGLE_MESSAGES}:
            assert {a['ref'] for a in g['attributes']} == required, name
    return len(metrics)


def reject(test, args, name):
    try:
        test(*args)
    except (ValidationError, ValueError):
        return
    raise AssertionError(name)


def check_p2p_contexts(record):
    for field in ('stream_io', 'rpc_io'):
        variant = deepcopy(record)
        del variant['data'][field]
        check(variant)
        assert decode(ExportLogsServiceRequest.FromString(encode([variant]).SerializeToString())) == [variant]

    method = record['data']['rpc_io']['methods'][0]
    invalid = [
        (('stream_io', 'rx', 'status'), 'unsupported'),
        (('stream_io', 'tx'), None),
        (('stream_io', 'rx', 'transport'), 'quic'),
        (('rpc_io', 'rx', 'dispatch_before_hook'), ''),
        (('rpc_io', 'methods', 0, 'method'), 'unknown_rpc'),
        (('rpc_io', 'methods', 0, 'method'), 'data_column_sidecars_by_root/1'),
        (('rpc_io', 'methods', 0, 'rx'), 'unknown'),
        (('rpc_io', 'methods'), []),
        (('rpc_io', 'methods'), [method, {**method, 'rx': 'not_exposed'}]),
        (('rpc_io', 'methods'), [method] * 18),
    ]
    for path, value in invalid:
        variant = deepcopy(record)
        target = variant['data']
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        reject(check, (variant,), (path, value))

    mutated = deepcopy(record)
    mutated['event_seq'] += 1
    mutated['data']['stream_io']['rx']['status'] = 'not_exposed'
    reject(check_sequence, ([record, mutated],), 'P2P context mutation')
    return len(invalid) + 1


def check_p2p_points(record, legacy):
    scope = ScopeMetrics()
    add_p2p_fixture_metrics(scope, record, int(record['timestamp_unix_ns']))
    scope = ScopeMetrics.FromString(scope.SerializeToString())
    stream, rpc = scope.metrics
    assert stream.name == STREAM_METRIC and len(stream.sum.data_points) == 1
    assert rpc.name == RPC_METRIC and len(rpc.sum.data_points) == 2
    for metric in scope.metrics:
        check_p2p_metric(metric, record)
        reject(check_p2p_metric, (metric, legacy), 'No capability declaration')

    sample = rpc.sum.data_points[0]
    sample.as_int = 0
    check_p2p_metric(rpc, record)
    sample.ClearField('as_int')
    sample.flags = DATA_POINT_FLAGS_NO_RECORDED_VALUE_MASK
    check_p2p_metric(rpc, record)
    sample.flags = 0
    reject(check_p2p_metric, (rpc, record), 'No recorded value or flag')
    sample.as_int = 2**53 + 1
    assert ScopeMetrics.FromString(scope.SerializeToString()).metrics[1].sum.data_points[0].as_int == 2**53 + 1
    check_p2p_metric(rpc, record)

    method = {METHOD_ATTRIBUTE: 'data_column_sidecars_by_root'}
    receive = {DIRECTION_ATTRIBUTE: 'receive'}
    malformed_labels = [
        (stream, attributes({DIRECTION_ATTRIBUTE: 'transmit'}), 'unsupported stream direction'),
        (rpc, attributes({**receive, METHOD_ATTRIBUTE: 'light_client_bootstrap'}), 'unsupported RPC direction'),
        (rpc, attributes({METHOD_ATTRIBUTE: 'light_client_bootstrap', DIRECTION_ATTRIBUTE: 'transmit'}), 'inapplicable RPC direction'),
        (rpc, attributes({**receive, METHOD_ATTRIBUTE: 'ping'}), 'undeclared RPC method'),
        (rpc, attributes({**receive, METHOD_ATTRIBUTE: 'custom'}), 'unregistered RPC method'),
        (rpc, attributes({**method, DIRECTION_ATTRIBUTE: 'inbound'}), 'invalid direction'),
        (rpc, attributes({**receive, **method, 'network.transport': 'quic'}), 'extra transport attribute'),
        (rpc, attributes(receive), 'missing method attribute'),
        (rpc, attributes({**receive, **method}) + attributes(method), 'duplicate method attribute'),
    ]
    for base, labels, name in malformed_labels:
        metric = deepcopy(base)
        point = metric.sum.data_points[0]
        point.as_int = 0
        del point.attributes[:]
        point.attributes.extend(labels)
        reject(check_p2p_metric, (metric, record), name)

    malformed_fields = [
        ('unit', '{byte}'),
        ('aggregation_temporality', AGGREGATION_TEMPORALITY_DELTA),
        ('is_monotonic', False),
        ('as_int', -1),
        ('as_double', 1),
        ('start_time_unix_nano', 0),
        ('time_unix_nano', sample.start_time_unix_nano - 1),
    ]
    for field, value in malformed_fields:
        metric = deepcopy(rpc)
        point = metric.sum.data_points[0]
        target = next(message for message in (metric, metric.sum, point) if hasattr(message, field))
        setattr(target, field, value)
        reject(check_p2p_metric, (metric, record), (field, value))

    full = deepcopy(record)
    full['data']['stream_io']['tx']['status'] = 'observed'
    full['data']['rpc_io']['methods'] = [
        {'method': method, 'rx': 'observed', 'tx': 'observed'} for method in sorted(RPC_METHODS)
    ]
    check(full)
    scope = ScopeMetrics()
    add_p2p_fixture_metrics(scope, full, int(full['timestamp_unix_ns']))
    assert [len(metric.sum.data_points) for metric in scope.metrics] == [2, 34]
    for metric in scope.metrics:
        check_p2p_metric(metric, full)
    return len(malformed_labels) + len(malformed_fields) + 3


def check_waggle_points(record, legacy):
    # The inputs are decoder-exposed values, including a malformed inner field.
    identity = {"object_id": b"id"}
    cases = [
        ({**identity, "pieces": b"abc"}, (3, 0, 2)),
        ({**identity, "pieces_metadata": b"de"}, (0, 2, 2)),
        ({**identity, "pieces_metadata": b"de", "pieces": b"abc"}, (3, 2, 2)),
        ({**identity, "pieces_metadata": b"", "pieces": b""}, (0, 0, 2)),
        (identity, (0, 0, 2)),
        ({**identity, "pieces": b"\xff"}, (1, 0, 2)),
        ({}, (0, 0, 0)),
    ]
    counts = [0, 0, 0]
    entries = 0
    for fields, expected in [*cases, cases[2]]:
        lengths, entry_count = waggle_entry_increments(fields)
        assert tuple(lengths.values()) == expected
        counts = [total + value for total, value in zip(counts, lengths.values())]
        entries += entry_count
    assert counts == [10, 6, 14] and entries == 8
    scope = ScopeMetrics()
    add_waggle_fixture_metrics(scope, record, int(record["timestamp_unix_ns"]))
    received = ScopeMetrics.FromString(scope.SerializeToString())
    byte_metric, entry_metric = received.metrics
    assert [len(metric.sum.data_points) for metric in received.metrics] == [6, 2]
    for index, metric in enumerate(received.metrics):
        check_waggle_metric(metric, record)
        reject(check_waggle_metric, (metric, legacy), "Absent capability")
        point = metric.sum.data_points[0]
        point.as_int = 0
        check_waggle_metric(metric, record)
        point.as_int = 2**53 + 1
        roundtrip = ScopeMetrics.FromString(received.SerializeToString()).metrics[index]
        assert roundtrip.sum.data_points[0].as_int == 2**53 + 1
        check_waggle_metric(metric, record)

    inactive = deepcopy(record)
    inactive["data"]["waggle_io"]["rx"]["status"] = "not_applicable"
    inactive["data"]["waggle_io"]["tx"]["status"] = "not_exposed"
    check(inactive)
    assert waggle_series(inactive) == {WAGGLE_IO: [], WAGGLE_MESSAGES: []}
    reject(check_waggle_metric, (byte_metric, inactive), "Unobserved capability")

    for metric, extra in [(byte_metric, {WAGGLE_COMPONENT: "unknown"}),
                          (entry_metric, {WAGGLE_COMPONENT: "pieces"}),
                          (entry_metric, {WAGGLE_CATEGORY: "data_availability"}),
                          (entry_metric, {DIRECTION_ATTRIBUTE: "inbound"})]:
        mutated = deepcopy(metric)
        point = mutated.sum.data_points[0]
        labels = {field.key: field.value.string_value for field in point.attributes}
        del point.attributes[:]
        point.attributes.extend(attributes({**labels, **extra}))
        reject(check_waggle_metric, (mutated, record), extra)
    for field, value in (("as_double", 1), ("as_int", -1), ("start_time_unix_nano", 0)):
        mutated = deepcopy(byte_metric)
        setattr(mutated.sum.data_points[0], field, value)
        reject(check_waggle_metric, (mutated, record), (field, value))

    invalid = deepcopy(record)
    invalid["data"]["waggle_io"]["category"] = "unknown"
    reject(check, (invalid,), "Unknown Waggle category")
    invalid = deepcopy(record)
    del invalid["data"]["waggle_io"]["rx"]
    reject(check, (invalid,), "Undeclared RX capability")
    return "field and entry counts, exact sums, declared coverage and strict labels passed"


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
    p2p_example = next(r for r in examples if 'stream_io' in r['data'] and 'rpc_io' in r['data'])
    p2p_contexts_rejected = check_p2p_contexts(p2p_example)
    p2p_points_rejected = check_p2p_points(p2p_example, examples[0])
    waggle = check_waggle_points(p2p_example, examples[0])
    metrics = check_metric_registry()
    subprocess.run([sys.executable, str(ROOT / 'tools/build_bandwidth_registry.py'), '--check'], check=True)
    return {'examples': len(examples), 'valid_shapes': len(cases['valid']),
            'invalid_shapes_rejected': len(cases['invalid']),
            'valid_sequences': len(cases['valid_sequences']),
            'invalid_sequences_rejected': len(cases['invalid_sequences']),
            'protobuf_roundtrip_records': len(records), 'mixed_transport': 'passed',
            'registered_metrics': metrics, 'waggle': waggle, 'invalid_p2p_contexts_rejected': p2p_contexts_rejected,
            'invalid_p2p_points_rejected': p2p_points_rejected,
            'note': 'Fixture checks do not certify client hook placement or measured overhead.'}


if __name__ == '__main__':
    print(json.dumps(validate_bandwidth(), indent=2))
