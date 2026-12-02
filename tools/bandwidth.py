"""Bandwidth record/sequence reference checks; not a networking implementation."""
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'bandwidth.schema.json').read_text())
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
CATEGORIES = {'attestation', 'aggregate', 'beacon_block', 'execution_payload_envelope',
              'data_availability', 'other_cl_gossip'}
WINDOW = 1_000_000_000
BUCKET = 100_000_000
MAX_U64 = 2**64 - 1


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(record):
    VALIDATOR.validate(record)
    data = record['data']
    if record['event_name'] == 'eth.cl.traffic_context':
        anchor = data['clock_anchor']
        require(anchor['process_id'] == record['process_id'], 'Foreign clock')
        require(int(data['slot_duration_ns']) > 0, 'Zero slot duration')
        require(int(data['effective_from_mono_ns']) >= int(data['window_origin_mono_ns']), 'Effective before origin')
        require((int(data['effective_from_mono_ns']) - int(data['window_origin_mono_ns'])) % WINDOW == 0, 'Unaligned effective boundary')
        require(int(data['window_origin_mono_ns']) == int(anchor['mono_ns']), 'Origin must be anchor monotonic point')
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
        legacy = data['legacy_aggregate']
        require(len(set(legacy['topics'])) == len(legacy['topics']), 'Duplicate legacy topics')
        if legacy['mode'] == 'mirror':
            require(bool(legacy['topics']) and 'pq_context_id' in legacy, 'Mirror needs exact topics/context')
            agg = next(d for d in descriptors if d['category'] == 'aggregate')
            require(agg['encoding'] == 'snappy', 'Mirror requires legacy byte representation')
        elif legacy['mode'] == 'disabled':
            require(not legacy['topics'] and 'pq_context_id' not in legacy, 'Disabled mirror has no sources')
    else:
        point = data['window_start']
        require(point['process_id'] == record['process_id'], 'Foreign window clock')
        require(int(record['timestamp_unix_ns']) == int(point['unix_ns']) + WINDOW, 'Envelope must label nominal close')
        ids = [s['descriptor_id'] for s in data['series']]
        require(ids == list(range(len(ids))), 'Series IDs/order must be contiguous')
        for s in data['series']:
            for b in s['buckets']:
                for v in b.values():
                    if 'missing' not in v:
                        require(int(v['units']) <= MAX_U64 and int(v['payload_bytes']) <= MAX_U64, 'uint64 overflow')
                        require(int(v['units']) != 0 or int(v['payload_bytes']) == 0, 'Bytes without units')
    return record


def check_sequence(records):
    """Order-independent, bounded-fixture validator. Unknown parents remain gaps."""
    contexts, identities, windows, anchors = {}, {}, {}, {}
    unique = []
    for r in records:
        check(r)
        key = (r['process_id'], r['event_seq'])
        if key in identities:
            require(identities[key] == r, 'Conflicting export identity')
            continue
        identities[key] = r
        unique.append(r)
        if r['event_name'] == 'eth.cl.traffic_context':
            key = (r['process_id'], r['context_id'])
            require(key not in contexts or all(contexts[key][field] == r[field] for field in ('data', 'node_id', 'service_name', 'mode')), 'Context mutated')
            contexts[key] = r
            clock = (r['data']['clock_anchor'], r['data']['window_origin_mono_ns'])
            require(r['process_id'] not in anchors or anchors[r['process_id']] == clock, 'Observer silently reanchored')
            anchors[r['process_id']] = clock
    effective = {}
    for (process, context_id), context in contexts.items():
        key = (process, context['data']['effective_from_mono_ns'])
        require(key not in effective or effective[key] == context_id, 'Competing effective contexts')
        effective[key] = context_id
    unresolved = 0
    for r in unique:
        if r['event_name'] != 'eth.cl.traffic':
            continue
        data = r['data']
        key = (r['process_id'], data['window_start']['mono_ns'])
        require(key not in windows or windows[key] == r, 'Multiple records for same process/window')
        windows[key] = r
        context = contexts.get((r['process_id'], r['context_id']))
        if context is None:
            unresolved += 1
            continue
        require((r['node_id'], r['service_name'], r['mode']) == (context['node_id'], context['service_name'], context['mode']), 'Context identity mismatch')
        c = context['data']
        start = int(data['window_start']['mono_ns'])
        require(start >= int(c['effective_from_mono_ns']), 'Context not effective')
        known_boundaries = [int(m) for (process, m) in effective if process == r['process_id'] and int(m) <= start]
        require(int(c['effective_from_mono_ns']) == max(known_boundaries), 'Superseded context used')
        require((start - int(c['window_origin_mono_ns'])) % WINDOW == 0, 'Misaligned window')
        require(int(data['window_start']['unix_ns']) == int(c['clock_anchor']['unix_ns']) + start - int(c['clock_anchor']['mono_ns']), 'Window clock mapping changed')
        require(len(data['series']) == len(c['descriptors']), 'Missing/extra descriptor series')
        for descriptor, series in zip(c['descriptors'], data['series']):
            for bucket in series['buckets']:
                for direction in ('rx', 'tx'):
                    status = descriptor[direction]['status']
                    value = bucket[direction]
                    if status == 'observed':
                        require('missing' not in value or value['missing'] == 'not_observed', 'Observed hook has wrong missing reason')
                    else:
                        require(value == {'missing': status}, 'Unavailable hook fabricated observations')
    return {'unresolved_contexts': unresolved, 'traffic_windows': len(windows)}


def accepted_copy(bucket, payload_bytes, accepted):
    """Fixture arithmetic: only accepted TX handoffs count; not a client hook."""
    if not accepted:
        return dict(bucket)
    b, n = int(bucket['payload_bytes']) + payload_bytes, int(bucket['units']) + 1
    if max(b, n) > MAX_U64:
        return {'missing': 'not_observed'}
    return {'payload_bytes': str(b), 'units': str(n)}


def canonical_aggregate(new_value, legacy_values, comparable):
    """One direction/bucket, only after caller establishes identical scope/anchor."""
    total = None
    if comparable and legacy_values and all('missing' not in v for v in legacy_values):
        total = {'payload_bytes': str(sum(int(v['payload_bytes']) for v in legacy_values)),
                 'units': str(sum(int(v['message_copies']) for v in legacy_values))}
        if max(map(int, total.values())) > MAX_U64:
            total = None
    if new_value is not None and 'missing' not in new_value:
        require(total is None or total == new_value, 'Complete aggregate mirror disagrees')
        return {'source': 'bandwidth', 'value': new_value}
    if total is not None:
        return {'source': 'legacy', 'value': total}
    return {'source': 'unknown', 'value': {'missing': 'not_observed'}}
