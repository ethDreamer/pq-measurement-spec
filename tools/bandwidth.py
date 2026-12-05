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
PROTOCOLS = set(SCHEMA['$defs']['protocol']['enum'])
PROTOCOL_CATEGORIES = set(SCHEMA['$defs']['protocol_category']['enum'])
PROTOCOL_REMAINDERS = (
    'shared_framing', 'unresolved_topic', 'uncovered_topic', 'protocol_control',
    'unknown_field', 'unclassified_io', 'capture_loss',
)
PROTOCOL_ATTRIBUTE = 'eth.cl.p2p.protocol.family'
PROTOCOL_CATEGORY = 'eth.cl.p2p.protocol.category'
PROTOCOL_REMAINDER = 'eth.cl.p2p.protocol.remainder'
PROTOCOL_METRIC = 'eth.cl.p2p.protocol.io'
PROTOCOL_TOPIC_METRIC = 'eth.cl.p2p.protocol.topic.io'
PROTOCOL_REMAINDER_METRIC = 'eth.cl.p2p.protocol.remainder.io'
OBJECT_PATHS = ('owned_frames', 'reference_control')
OBJECT_BOUNDS = ('hook', 'followup_ns', 'max_window_ns', 'max_rows_per_window', 'max_pending_windows')
WOOF_ID_RULE = 'woof-aggregate-id-v1'
SIGNED_MAX = 2**63 - 1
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
    require(record['event_name'] == 'eth.cl.traffic_context', 'Expected traffic context')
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
    check_protocol_coverage(data.get('protocol_io', {}))
    return record


def check_protocol_coverage(protocols):
    for protocol, coverage in protocols.items():
        expected_prefix = '/meshsub/' if protocol == 'gossipsub' else '/waggle/'
        require(all(version.startswith(expected_prefix) for version in coverage['negotiated_ids']),
                'Negotiated ID does not belong to protocol')
        for key in DIRECTIONS:
            directional = coverage.get(key, {})
            total = directional.get('total', {}).get('status')
            partition = directional.get('partition', {})
            partition_observed = partition.get('status') == 'observed'
            require(not partition_observed or total == 'observed', 'Observed partition requires same-direction total')
            categories = partition.get('categories', {})
            if protocol == 'waggle':
                require(categories.keys() <= {'aggregate'}, 'Unsupported Waggle topic category')
            require(partition_observed or 'observed' not in categories.values(),
                    'Observed category requires an observed partition')
            resolver = directional.get('id_topic_resolution')
            if resolver is not None:
                require(protocol == 'gossipsub' and 0 < int(resolver['max_age_ns']) <= SIGNED_MAX,
                        'Invalid bounded topic resolution policy')
            objects = directional.get('objects', {})
            kinds = objects.get('kinds', {})
            if protocol == 'waggle':
                require(kinds.keys() <= {'aggregate'}, 'Unsupported Waggle object kind')
            for paths in kinds.values():
                check_object_coverage(protocol, paths, objects, total, resolver)


def check_object_coverage(protocol, paths, objects, total, resolver):
    if not any(paths.get(path) == 'observed' for path in OBJECT_PATHS):
        return
    require(total != 'not_applicable', 'Owned bytes on an inactive direction')
    require({'id_rule', 'id_scope'} <= paths.keys(), 'Observed object path requires native identity scope')
    require(all(key in objects for key in OBJECT_BOUNDS), 'Observed object path requires window and capture bounds')
    require(all(0 < int(objects[key]) <= SIGNED_MAX for key in ('followup_ns', 'max_window_ns')),
            'Invalid object capture window or follow-up')
    if protocol == 'waggle':
        require(paths['id_rule'] == WOOF_ID_RULE, 'Registered Waggle object coverage requires the WOOF aggregate ID rule')
    else:
        require(paths['id_rule'] != WOOF_ID_RULE, 'WOOF ID rule cannot identify GossipSub')
    if paths.get('reference_control') == 'observed':
        require(protocol == 'gossipsub' and resolver is not None,
                'Observed GossipSub reference controls require bounded topic evidence')


def protocol_series(protocols):
    series = {PROTOCOL_METRIC: [], PROTOCOL_TOPIC_METRIC: [], PROTOCOL_REMAINDER_METRIC: []}
    for protocol, coverage in protocols.items():
        for key, direction in DIRECTIONS.items():
            directional = coverage.get(key, {})
            labels = {PROTOCOL_ATTRIBUTE: protocol, DIRECTION_ATTRIBUTE: direction}
            if directional.get('total', {}).get('status') == 'observed':
                series[PROTOCOL_METRIC].append(labels)
            partition = directional.get('partition', {})
            if partition.get('status') == 'observed':
                series[PROTOCOL_TOPIC_METRIC].extend(
                    {**labels, PROTOCOL_CATEGORY: category}
                    for category, status in partition.get('categories', {}).items() if status == 'observed'
                )
                series[PROTOCOL_REMAINDER_METRIC].extend(
                    {**labels, PROTOCOL_REMAINDER: reason} for reason in PROTOCOL_REMAINDERS
                )
    return series


def p2p_series(record):
    data = record['data']
    stream = data.get('stream_io', {})
    rpc = data.get('rpc_io', {}).get('methods', [])
    return {
        **protocol_series(data.get('protocol_io', {})),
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
            value = {
                STREAM_METRIC: 2048, RPC_METRIC: 24, PROTOCOL_METRIC: 24,
                PROTOCOL_TOPIC_METRIC: 0,
                PROTOCOL_REMAINDER_METRIC: 24 if labels.get(PROTOCOL_REMAINDER) == 'shared_framing' else 0,
            }[name]
            point = metric.sum.data_points.add(
                start_time_unix_nano=start, time_unix_nano=start + 100_000_000, as_int=value,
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
