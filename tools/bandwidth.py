"""Bandwidth context record/sequence reference checks; not a networking implementation."""
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas/bandwidth.schema.json').read_text())
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
CATEGORIES = {'attestation', 'aggregate', 'beacon_block', 'execution_payload_envelope',
              'data_availability', 'other_cl_gossip'}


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
    return record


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
