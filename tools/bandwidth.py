"""Reference checks for bandwidth contexts and optional P2P byte points."""
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker
from opentelemetry.proto.metrics.v1.metrics_pb2 import (
    AGGREGATION_TEMPORALITY_CUMULATIVE,
    DATA_POINT_FLAGS_NO_RECORDED_VALUE_MASK,
)
from otlp import attribute_map, attributes

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas/bandwidth.schema.json').read_text())
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
CATEGORIES = {'attestation', 'aggregate', 'beacon_block', 'execution_payload_envelope',
              'data_availability', 'other_cl_gossip'}
RPC_METHODS = set(SCHEMA['$defs']['rpc_method']['enum'])
DIRECTIONS = {'rx': 'receive', 'tx': 'transmit'}
DIRECTION_ATTRIBUTE = 'network.io.direction'
METHOD_ATTRIBUTE = 'eth.cl.p2p.rpc.method'
STREAM_METRIC = 'eth.cl.p2p.stream.io'
RPC_METRIC = 'eth.cl.p2p.rpc.io'
WAGGLE_IO = 'eth.cl.waggle.io'
WAGGLE_MESSAGES = 'eth.cl.waggle.messages'
WAGGLE_CATEGORY = 'eth.cl.waggle.category'
WAGGLE_COMPONENT = 'eth.cl.waggle.component'
WAGGLE_COMPONENTS = ('pieces', 'pieces_metadata', 'object_id')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(record):
    VALIDATOR.validate(record)
    data = record['data']
    require(int(data['slot_duration_ns']) > 0, 'Zero slot duration')
    descriptors = data['descriptors']
    require([d['id'] for d in descriptors] == list(range(len(descriptors))), 'Descriptor IDs/order must be contiguous')
    keys = [(d['category'], d['representation']) for d in descriptors]
    require(len(set(keys)) == len(keys), 'Overlapping descriptor')
    require({d['category'] for d in descriptors if d['representation'] == 'complete_payload'} == CATEGORIES, 'Six complete categories required')
    for d in descriptors:
        if d['representation'] == 'complete_payload':
            require(d['encoding'] in {'snappy', 'uncompressed'}, 'Complete payload encoding')
        else:
            require(d['category'] == 'data_availability' and d['encoding'] == 'opaque', 'Partial scope/encoding')
    partials = {d['representation'] for d in descriptors if d['representation'] != 'complete_payload'}
    require(not partials or partials == {'partial_body', 'partial_metadata'}, 'Partial body and metadata declared together')
    methods = [entry['method'] for entry in data.get('rpc_io', {}).get('methods', [])]
    require(len(set(methods)) == len(methods), 'Duplicate RPC method coverage')
    return record


def p2p_series(record):
    data = record['data']
    stream = data.get('stream_io', {})
    rpc = data.get('rpc_io', {}).get('methods', [])
    return {
        STREAM_METRIC: [
            {DIRECTION_ATTRIBUTE: direction} for key, direction in DIRECTIONS.items()
            if stream.get(key, {}).get('status') == 'observed'
        ],
        RPC_METRIC: [
            {METHOD_ATTRIBUTE: entry['method'], DIRECTION_ATTRIBUTE: direction}
            for entry in rpc for key, direction in DIRECTIONS.items() if entry[key] == 'observed'
        ],
    }


def check_p2p_metric(metric, record):
    """Check recorded byte points against their resolved traffic context."""
    series = p2p_series(record)
    require(metric.name in series, 'Unknown P2P metric')
    check_counter(metric, series[metric.name], 'By')


def check_counter(metric, series, unit):
    require(metric.unit == unit and metric.WhichOneof('data') == 'sum', 'Invalid cumulative Sum or unit')
    require(metric.sum.is_monotonic and metric.sum.aggregation_temporality == AGGREGATION_TEMPORALITY_CUMULATIVE,
            'Expected monotonic cumulative Sum')
    for point in metric.sum.data_points:
        require(attribute_map(point.attributes) in series, 'Undeclared or invalid metric series')
        require(0 < point.start_time_unix_nano <= point.time_unix_nano, 'Invalid counter timestamps')
        if not point.flags & DATA_POINT_FLAGS_NO_RECORDED_VALUE_MASK:
            require(point.WhichOneof('value') == 'as_int' and point.as_int >= 0, 'Expected nonnegative integer value')


def waggle_series(record):
    capability = record['data'].get('waggle_io', {})
    entries = [
        {WAGGLE_CATEGORY: capability['category'], DIRECTION_ATTRIBUTE: direction}
        for key, direction in DIRECTIONS.items() if capability.get(key, {}).get('status') == 'observed'
    ]
    return {
        WAGGLE_IO: [{**labels, WAGGLE_COMPONENT: component} for labels in entries for component in WAGGLE_COMPONENTS],
        WAGGLE_MESSAGES: entries,
    }


def waggle_entry_increments(fields):
    """Reference for one already decoded RX or accepted per-peer TX ObjectPieces."""
    return ({name: len(fields.get(name) or b'') for name in WAGGLE_COMPONENTS}, 1)


def check_waggle_metric(metric, record):
    series = waggle_series(record)
    require(metric.name in series, 'Unknown Waggle metric')
    check_counter(metric, series[metric.name], 'By' if metric.name == WAGGLE_IO else '{message}')


def add_waggle_fixture_metrics(scope, record, start):
    field_sizes, entry_count = waggle_entry_increments({
        'pieces': b'piece', 'pieces_metadata': b'metadata', 'object_id': bytes(48),
    })
    for name, series in waggle_series(record).items():
        if not series:
            continue
        metric = scope.metrics.add(name=name, unit='By' if name == WAGGLE_IO else '{message}')
        metric.sum.is_monotonic = True
        metric.sum.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
        for labels in series:
            value = field_sizes[labels[WAGGLE_COMPONENT]] if name == WAGGLE_IO else entry_count
            point = metric.sum.data_points.add(start_time_unix_nano=start, time_unix_nano=start + 100_000_000,
                                               as_int=value)
            point.attributes.extend(attributes(labels))


def add_p2p_fixture_metrics(scope, record, start):
    for name, series in p2p_series(record).items():
        if not series:
            continue
        metric = scope.metrics.add(name=name, unit='By')
        metric.sum.is_monotonic = True
        metric.sum.aggregation_temporality = AGGREGATION_TEMPORALITY_CUMULATIVE
        for labels in series:
            point = metric.sum.data_points.add(
                start_time_unix_nano=start, time_unix_nano=start + 100_000_000,
                as_int=2048 if name == STREAM_METRIC else 24,
            )
            point.attributes.extend(attributes(labels))


def check_sequence(records):
    """Order-independent context checks: export-retry identity and immutability."""
    contexts, identities = {}, {}
    for r in records:
        check(r)
        key = (r['process_id'], r['event_seq'])
        if key in identities:
            require(identities[key] == r, 'Conflicting export identity')
            continue
        identities[key] = r
        key = (r['process_id'], r['context_id'])
        require(key not in contexts or all(contexts[key][field] == r[field] for field in ('data', 'node_id', 'service_name', 'mode')), 'Context mutated')
        contexts[key] = r
    return {'contexts': len(contexts)}
