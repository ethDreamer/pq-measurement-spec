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
    PROTOCOLS, PROTOCOL_CATEGORIES, PROTOCOL_REMAINDERS, PROTOCOL_ATTRIBUTE, PROTOCOL_CATEGORY,
    PROTOCOL_REMAINDER, PROTOCOL_METRIC, PROTOCOL_TOPIC_METRIC, PROTOCOL_REMAINDER_METRIC, protocol_series,
)
from object_bandwidth import (
    check_object_record, cohort_deadline, covered_bytes, native_key,
    read_object_windows, resolved_aliases,
)
from otlp import encode, decode, any_value, attributes
from reference.protocol_io import container_owner, reference_topic, replay_prefixes

ROOT = Path(__file__).resolve().parents[1]
METRICS = {
    'eth.cl.gossip.io': 'By', 'eth.cl.gossip.messages': '{message}',
    'eth.cl.gossip.capture.dropped': '{message}', STREAM_METRIC: 'By', RPC_METRIC: 'By',
    WAGGLE_IO: 'By', WAGGLE_MESSAGES: '{message}',
    PROTOCOL_METRIC: 'By', PROTOCOL_TOPIC_METRIC: 'By', PROTOCOL_REMAINDER_METRIC: 'By',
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
    PROTOCOL_METRIC: {PROTOCOL_ATTRIBUTE, DIRECTION_ATTRIBUTE},
    PROTOCOL_TOPIC_METRIC: {PROTOCOL_ATTRIBUTE, DIRECTION_ATTRIBUTE, PROTOCOL_CATEGORY},
    PROTOCOL_REMAINDER_METRIC: {PROTOCOL_ATTRIBUTE, DIRECTION_ATTRIBUTE, PROTOCOL_REMAINDER},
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
    assert members(PROTOCOL_ATTRIBUTE) == PROTOCOLS
    assert members(PROTOCOL_CATEGORY) == PROTOCOL_CATEGORIES
    assert members(PROTOCOL_REMAINDER) == set(PROTOCOL_REMAINDERS)
    metrics = {g['metric_name']: g for g in groups if g['type'] == 'metric'}
    assert {name: g['unit'] for name, g in metrics.items()} == METRICS
    for name, g in metrics.items():
        assert g['instrument'] == 'counter', name
        required = {a['ref'] for a in g['attributes'] if a['requirement_level'] == 'required'}
        assert required == REQUIRED_ATTRIBUTES[name], name
        if name not in {'eth.cl.gossip.io', 'eth.cl.gossip.messages', 'eth.cl.gossip.capture.dropped'}:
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


def protocol_fixture(base):
    fixture = json.loads((ROOT / 'tests/fixtures/bandwidth/protocol.json').read_text())
    context = deepcopy(base)
    identity = fixture['object_records'][0]
    context.update(process_id=identity['process_id'], context_id=identity['context_id'])
    context['data']['protocol_io'] = fixture['protocol_io']
    return context, fixture


def check_protocol_points(context, legacy):
    check(context)
    protocols = context['data']['protocol_io']
    expected = {PROTOCOL_METRIC: 3, PROTOCOL_TOPIC_METRIC: 3, PROTOCOL_REMAINDER_METRIC: 7}
    assert {name: len(series) for name, series in protocol_series(protocols).items()} == expected
    scope = ScopeMetrics()
    add_p2p_fixture_metrics(scope, context, int(context['timestamp_unix_ns']))
    scope = ScopeMetrics.FromString(scope.SerializeToString())
    for index, metric in enumerate(scope.metrics):
        if metric.name not in expected:
            continue
        point = metric.sum.data_points[0]
        check_p2p_metric(metric, context)
        point.as_int = 2**53 + 1
        check_p2p_metric(metric, context)
        roundtrip = ScopeMetrics.FromString(scope.SerializeToString())
        assert roundtrip.metrics[index].sum.data_points[0].as_int == 2**53 + 1
        reject(check_p2p_metric, (metric, legacy), 'Old context cannot authorize new points')
        for key in ('native_id', 'topic', 'peer', 'slot'):
            bad = deepcopy(metric)
            bad.sum.data_points[0].attributes.extend(attributes({key: 'unexpected'}))
            reject(check_p2p_metric, (bad, context), key)
        bad = deepcopy(metric)
        labels = bad.sum.data_points[0].attributes
        direction = next(label.value for label in labels if label.key == DIRECTION_ATTRIBUTE)
        if metric.name != PROTOCOL_METRIC:
            direction.string_value = 'transmit'
            reject(check_p2p_metric, (bad, context), 'Unsupported TX partition')
        else:
            direction.string_value = 'receive'
            next(label.value for label in labels if label.key == PROTOCOL_ATTRIBUTE).string_value = 'waggle'
            bad.sum.data_points[0].as_int = 0
            reject(check_p2p_metric, (bad, context), 'Unsupported total cannot emit zero')

    tx_only = deepcopy(context)
    for legacy_capability in ('stream_io', 'rpc_io', 'waggle_io'):
        del tx_only['data'][legacy_capability]
    for descriptor in tx_only['data']['descriptors']:
        for side in DIRECTIONS:
            descriptor[side]['status'] = 'not_exposed'
    tx_protocols = tx_only['data']['protocol_io']
    del tx_protocols['gossipsub']['rx']
    assert all(not series for name, series in protocol_series(tx_protocols).items() if name != PROTOCOL_METRIC)
    check(tx_only)
    tx = tx_protocols['gossipsub']['tx']
    del tx['total']
    check(tx_only)  # Native object coverage can stand on its own.
    tx['objects']['kinds']['aggregate']['reference_control'] = 'observed'
    reject(check, (tx_only,), 'Referenced controls need bounded evidence')
    tx['id_topic_resolution'] = {'max_entries': 16, 'max_age_ns': '1000', 'evidence': 'scoped native cache'}
    check(tx_only)  # Referenced controls do not require a topic partition.
    tx['id_topic_resolution']['max_entries'] = 2**20 + 1
    reject(check, (tx_only,), 'Bounded ID provenance')

    carrier_only = deepcopy(tx_only)
    waggle = carrier_only['data']['protocol_io']['waggle']
    carrier_only['data']['protocol_io'] = {'waggle': waggle}
    waggle_tx = waggle['tx']
    waggle_tx['partition'] = {**waggle_tx['total'], 'categories': {'aggregate': 'not_exposed'}}
    waggle_tx['objects'] = {'kinds': {'aggregate': {'owned_frames': 'not_exposed'}}}
    check(carrier_only)
    carrier_scope = ScopeMetrics()
    add_p2p_fixture_metrics(carrier_scope, carrier_only, int(context['timestamp_unix_ns']))
    assert [metric.name for metric in carrier_scope.metrics] == [PROTOCOL_METRIC, PROTOCOL_REMAINDER_METRIC]
    assert carrier_scope.metrics[0].sum.data_points[0].as_int == 24
    for metric in carrier_scope.metrics:
        check_p2p_metric(metric, carrier_only)

    invalid = deepcopy(context)
    del invalid['data']['protocol_io']['gossipsub']['rx']['total']
    reject(check, (invalid,), 'An observed partition requires its independently observed total')
    invalid = deepcopy(context)
    invalid['data']['protocol_io']['gossipsub']['negotiated_ids'] = ['/floodsub/1.0.0']
    reject(check, (invalid,), 'Unregistered protocol')
    invalid = deepcopy(context)
    invalid['data']['protocol_io']['gossipsub']['tx']['partition']['categories'] = {'ptc': 'observed'}
    reject(check, (invalid,), 'Unsupported partition may not emit categories')
    invalid = deepcopy(context)
    invalid['data']['protocol_io']['gossipsub']['tx']['objects']['kinds']['unknown'] = {'owned_frames': 'observed'}
    reject(check, (invalid,), 'Unbounded object family')


def check_prefix_replay(fixture):
    owners, objects, snapshots = replay_prefixes(fixture)
    assert owners == {(d, label): n for d, label, n in fixture['expected_owners']}
    assert objects == {(d, label): n for d, label, n in fixture['expected_objects']}
    assert snapshots == fixture['expected_snapshots']
    # An accepted per-peer queue handoff is still unwritten at the stream boundary.
    queued_then_reset = {**fixture, 'operations': [
        {**fixture['operations'][0], 'frame': 0}, fixture['operations'][3],
    ]}
    queue_owners, queue_objects, queue_snapshots = replay_prefixes(queued_then_reset)
    assert not queue_owners and not queue_objects and queue_snapshots == [[0, 0, 0], [0, 0, 0]]
    lost = deepcopy(fixture)
    lost['frames'][0]['spans'][2]['owner'] = ['remainder', 'capture_loss']
    lost['frames'][0]['spans'][3]['owner'] = ['topic', 'outside-observed-category']
    lost_owners, _, lost_snapshots = replay_prefixes(lost)
    assert lost_snapshots == snapshots
    assert lost_owners['transmit', 'capture_loss'] == 10
    assert lost_owners['transmit', 'uncovered_topic'] == 9
    assert not lost_owners['transmit', 'ptc']
    topics = [('topic', 'full-topic-1'), ('topic', 'full-topic-2')]
    assert container_owner(topics) == ('remainder', 'shared_framing')
    assert container_owner(topics[:1] * 2) == topics[0]
    for reason in ('unresolved_topic', 'unknown_field', 'capture_loss'):
        assert container_owner([topics[0], ('remainder', reason)]) == ('remainder', reason)
    evidence = [{'scope': 'rule-peer-a', 'id': 'x', 'seen': 8, 'topic': 'full-topic-1'}]
    assert reference_topic(evidence, 'rule-peer-a', 'x', 9, 10) == 'full-topic-1'
    assert reference_topic(evidence, 'rule-peer-a', 'y', 9, 10) is None
    assert reference_topic(evidence, 'rule-peer-b', 'x', 9, 10) is None
    assert reference_topic(evidence, 'rule-peer-a', 'x', 18, 10) is None
    evidence.append({**evidence[0], 'topic': 'full-topic-2'})
    assert reference_topic(evidence, 'rule-peer-a', 'x', 9, 10) is None


def check_object_windows(context, records, legacy):
    def observed_capture(candidate_records=records, contexts=(context,)):
        return read_object_windows(candidate_records, contexts)

    refresh = deepcopy(context)
    refresh.update(event_seq=100, timestamp_unix_ns=str(int(context['timestamp_unix_ns']) + 30 * 10**9))
    wire = ExportLogsServiceRequest.FromString(encode([context, refresh, *records]).SerializeToString())
    assert decode(wire) == [context, refresh, *records]
    windows = observed_capture([*reversed(records), records[0]], (context, refresh))
    assert windows == observed_capture()
    first = records[0]['data']
    start = int(first['window_start_unix_ns'])
    interval = int(first['window_end_unix_ns']) - start
    capture = (context['process_id'], context['context_id'], 'gossipsub', 'transmit')
    values = first['batch']['rows']
    kinds = context['data']['protocol_io']['gossipsub']['tx']['objects']['kinds']
    aggregate, full, partial = (native_key(context, 'gossipsub', row, kinds[row['kind']]) for row in values)
    zero = (*aggregate[:-1], '0xaa00')
    path = ('owned_frames',)
    exact_bytes = 2**53 + 1 + 16
    head = int(context['data']['genesis_time_unix_ns'])
    slot_duration = int(context['data']['slot_duration_ns'])
    last_slot = (start + interval - head) // slot_duration - 1
    deadline = cohort_deadline(context, 'gossipsub', 'transmit', last_slot)
    assert deadline == start + 3 * interval
    assert covered_bytes(windows, capture, aggregate, start, deadline, path) == exact_bytes
    assert covered_bytes(windows, capture, aggregate, start, deadline + interval, path) == exact_bytes + 9
    assert covered_bytes(windows, capture, zero, start, deadline, path) == 0
    assert covered_bytes(windows, capture, zero, start, deadline, ('reference_control',)) is None
    assert covered_bytes(windows, capture, zero, start, deadline + 2 * interval, path) is None
    assert covered_bytes(windows, capture, zero, start, deadline - 1, path) is None
    assert covered_bytes(observed_capture(records[1:]), capture, zero, start, deadline, path) is None
    assert covered_bytes(observed_capture([*records[:4], *records[5:]]), capture, zero, start, deadline, path) is None
    old_context = {**legacy, 'process_id': context['process_id'], 'context_id': context['context_id']}
    reject(read_object_windows, (records, [old_context]), 'Object logs need observed context capability')
    assert not any(window['complete'] for window in observed_capture(records, ()).values())

    aliases = resolved_aliases(windows)
    assert aliases[aggregate] is not None and aliases[full] == aliases[partial]
    assert resolved_aliases(observed_capture(records[:2]))[partial] is None
    mismatch = deepcopy(records[2])
    mismatch['data']['batch']['rows'][0]['alias']['column_index'] += 1
    assert resolved_aliases(observed_capture([*records[:2], mismatch, *records[3:]]))[partial] != aliases[full]
    conflicting_alias = deepcopy(records[5])
    conflicting_alias['data']['batch']['rows'].append(mismatch['data']['batch']['rows'][0])
    conflicts = observed_capture([*records[:5], conflicting_alias, *records[6:]])
    assert resolved_aliases(conflicts)[partial] is None
    assert covered_bytes(conflicts, capture, partial, start, deadline, path) == 19

    restarted = deepcopy(context)
    restarted['process_id'] = '55555555-5555-4555-8555-555555555558'
    restarted_seal = {**records[4], 'process_id': restarted['process_id']}
    restarted_windows = observed_capture([*records[:4], restarted_seal], (context, restarted))
    assert covered_bytes(restarted_windows, capture, aggregate, start, deadline, path) is None
    assert covered_bytes(restarted_windows, (restarted['process_id'], *capture[1:]),
                         zero, deadline - interval, deadline, path) == 0

    shape_mutations = [
        lambda data: data['batch']['rows'][0]['bytes'].update(data_bytes=2**63),
        lambda data: data['batch']['rows'][0]['bytes'].update(data_bytes=2**63-1),
        lambda data: data['batch']['rows'][0]['bytes'].update(data_bytes=-1),
        lambda data: data['batch']['rows'][0]['bytes'].update(data_bytes=0, framing_bytes=0),
        lambda data: data['batch']['rows'][0].update(native_id='0x' + 'aa'*129),
        lambda data: data['batch']['rows'][1]['alias'].pop('column_index'),
        lambda data: data['batch']['rows'].extend([data['batch']['rows'][0]] * 62),
        lambda data: data.update(window_end_unix_ns=data['window_start_unix_ns']),
        lambda data: data.update(seal=records[1]['data']['seal']),
    ]
    for mutate in shape_mutations:
        variant = deepcopy(records[0])
        mutate(variant['data'])
        reject(check_object_record, (variant,), 'Invalid object record')
    conflict = deepcopy(records[0])
    conflict['data']['batch']['rows'][0]['bytes']['data_bytes'] += 1
    reject(observed_capture, ([*records, conflict],), 'Conflicting event retry')
    conflict['event_seq'] = 101
    reject(observed_capture, ([*records, conflict],), 'Conflicting batch index')
    conflict['data']['batch']['index'] = 1
    reject(observed_capture, ([*records, conflict],), 'Duplicate native delta in a window')
    conflict = deepcopy(records[1])
    conflict['data']['seal']['batch_count'] = 0
    reject(observed_capture, ([records[0], conflict],), 'Sealed batch range')
    conflict['data']['seal']['capture_lost_bytes'] = 1
    reject(check_object_record, (conflict,), 'Complete seal cannot carry known loss')
    conflict['data']['seal'].update(batch_count=1, capture_lost_bytes=0, unresolved_bytes=1)
    assert covered_bytes(observed_capture([records[0], conflict]), capture, zero, start, start + interval, path) is None

    unobserved = deepcopy(records[0])
    for value in (0, 1):
        unobserved['data']['batch']['rows'][0]['bytes']['reference_bytes'] = value
        reject(observed_capture, ([unobserved],), 'Cannot record unsupported referenced control')
    unobserved['data']['batch']['rows'][0]['kind'] = 'ptc'
    reject(observed_capture, ([unobserved],), 'Cannot record unsupported family')
    too_small = deepcopy(context)
    too_small['data']['protocol_io']['gossipsub']['tx']['objects']['max_rows_per_window'] = 2
    reject(observed_capture, (records, (too_small,)), 'Declared row cap')
    wrong_slot = deepcopy(records[-2])
    reference = records[2]['data']['batch']['rows'][1]['alias']
    wrong_slot['data']['batch']['rows'][0]['alias'] = {**reference, 'slot': 5, 'evidence': 'verified_native_binding'}
    reject(observed_capture, ([wrong_slot],), 'WOOF alias binds native slot')
    wrong_slot['data']['batch']['rows'][0]['alias'] = reference
    reject(observed_capture, ([wrong_slot],), 'A WOOF claim requires verified native binding')

    wider = deepcopy(context)
    tx = wider['data']['protocol_io']['gossipsub']['tx']
    tx['id_topic_resolution'] = {'max_entries': 16, 'max_age_ns': '1000', 'evidence': 'scoped native cache'}
    wider_kinds = tx['objects']['kinds']
    wider_kinds['aggregate'] = {**kinds['aggregate'], 'owned_frames': 'not_exposed', 'reference_control': 'observed'}
    for family in ('ptc', 'attestation', 'beacon_block', 'execution_payload_envelope'):
        wider_kinds[family] = kinds['aggregate']
    batch = deepcopy(records[0])
    batch['data']['batch']['rows'][0]['bytes'] = {'reference_bytes': 5}
    for family in ('ptc', 'attestation', 'beacon_block', 'execution_payload_envelope'):
        batch['data']['batch']['rows'].append({
            **values[0], 'kind': family, 'topic': f'/eth2/aabbccdd/{family}/ssz_snappy',
        })
    wider_windows = observed_capture([batch, records[1]], (wider,))
    assert covered_bytes(wider_windows, capture, aggregate, start, start + interval, ('reference_control',)) == 5
    assert covered_bytes(wider_windows, capture, aggregate, start, start + interval, path) is None


def check_object_clock_steps(context, records):
    start = int(records[0]['data']['window_start_unix_ns'])
    interval = int(records[0]['data']['window_end_unix_ns']) - start
    capture = (context['process_id'], context['context_id'], 'gossipsub', 'transmit')
    coverage = context['data']['protocol_io']['gossipsub']['tx']['objects']['kinds']['aggregate']
    unknown_object = {**records[0]['data']['batch']['rows'][0], 'native_id': '0xaabb'}
    native = native_key(context, 'gossipsub', unknown_object, coverage)
    path = ('owned_frames',)
    previous = records[:5]
    previous_cutoff = start + 3 * interval
    assert covered_bytes(read_object_windows(previous, [context]), capture, native,
                         start, previous_cutoff, path) == 0

    backward_batch, backward_seal = deepcopy(records[5:7])
    since = start + 2 * interval
    for record in (backward_batch, backward_seal):
        # A completed capture interval retained its original bounds even though
        # creation of the record happened after the source UTC clock moved back.
        record['timestamp_unix_ns'] = str(since + 5)
        reject(check_object_record, (record,), 'An aligned record cannot precede window end')
        record['data']['clock_uncertain_since_unix_ns'] = str(since)
    reject(check_object_record, (backward_seal,), 'A marked seal cannot claim complete coverage')
    backward_seal['data']['seal']['status'] = 'partial'
    marked = [backward_batch, backward_seal]
    assert decode(ExportLogsServiceRequest.FromString(encode(marked).SerializeToString())) == marked
    for backward_records in ([backward_batch], [backward_seal, backward_batch]):
        windows = read_object_windows([*backward_records, *previous], [context])
        assert covered_bytes(windows, capture, native, start, since, path) == 0
        assert covered_bytes(windows, capture, native, since, previous_cutoff, path) is None
    unbounded = deepcopy(backward_seal)
    unbounded['data']['clock_uncertain_since_unix_ns'] = '0'
    windows = read_object_windows([unbounded, *previous], [context])
    assert covered_bytes(windows, capture, native, start, since, path) is None

    # A forward step skips a UTC interval. A complete idle window can resume
    # after that gap without conferring coverage on the skipped time.
    forward = deepcopy(records[7])
    forward['data']['clock_uncertain_since_unix_ns'] = forward['data']['window_start_unix_ns']
    forward['timestamp_unix_ns'] = str(start + 7 * interval)
    resumed = deepcopy(records[4])
    resumed.update(event_seq=200, timestamp_unix_ns=str(start + 8 * interval))
    resumed['data'].update(window_start_unix_ns=str(start + 7 * interval),
                           window_end_unix_ns=str(start + 8 * interval))
    windows = read_object_windows([*records[:7], forward, resumed], [context])
    assert covered_bytes(windows, capture, native, start + 4 * interval, start + 8 * interval, path) is None
    assert covered_bytes(windows, capture, native, start + 5 * interval, start + 7 * interval, path) is None
    assert covered_bytes(windows, capture, native, start + 7 * interval, start + 8 * interval, path) == 0

    invalid = deepcopy(backward_seal)
    invalid['data']['clock_uncertain_since_unix_ns'] = str(since + 6)
    reject(check_object_record, (invalid,), 'Uncertainty bound cannot follow actual source timestamp')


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
    protocol_context, protocol = protocol_fixture(p2p_example)
    object_records = protocol['object_records']
    for r in [protocol_context, *object_records]:
        assert not pq.is_valid(r) and not cl.is_valid(r)
    check_protocol_points(protocol_context, p2p_example)
    check_prefix_replay(protocol['prefix_replay'])
    check_object_windows(protocol_context, object_records, p2p_example)
    check_object_clock_steps(protocol_context, object_records)
    metrics = check_metric_registry()
    subprocess.run([sys.executable, str(ROOT / 'tools/build_bandwidth_registry.py'), '--check'], check=True)
    return {'examples': len(examples), 'valid_shapes': len(cases['valid']),
            'invalid_shapes_rejected': len(cases['invalid']),
            'valid_sequences': len(cases['valid_sequences']),
            'invalid_sequences_rejected': len(cases['invalid_sequences']),
            'protobuf_roundtrip_records': len(records), 'mixed_transport': 'passed',
            'registered_metrics': metrics, 'waggle': waggle, 'invalid_p2p_contexts_rejected': p2p_contexts_rejected,
            'invalid_p2p_points_rejected': p2p_points_rejected,
            'protocol_io': 'Optional directional coverage, strict labels, accepted prefixes and RX settlement passed',
            'object_byte_records_roundtripped': len(object_records),
            'object_bytes': 'Window coverage, loss, retries, horizon, clock steps, restarts, exact integers and aliased identity passed',
            'note': 'Fixture checks do not certify client hook placement or measured overhead.'}


if __name__ == '__main__':
    print(json.dumps(validate_bandwidth(), indent=2))
