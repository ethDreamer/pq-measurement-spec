"""CL lifecycle semantic checks; neither signature verification nor a production router."""
from collections import defaultdict
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

from lifecycle import check_summary, point
from reference.cl_attestation import subscription_intervals
from reference.cl_lifecycle import (
    ATTESTATION_SUBSCRIPTION, PTC_VOTE, SINGLE_ATTESTATION, check_partial_identity,
    merge_object_claims, ref_key, require, vote_receipt_key,
)
from reference.cl_sampling import check_slot_sampling, measured_slot

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas/cl.schema.json').read_text())
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=FormatChecker())
EVENTS = set(SCHEMA['properties']['event_name']['enum'])
VOTE_LABELS = {PTC_VOTE: 'PTC', SINGLE_ATTESTATION: 'Attestation'}
VOTE_SAMPLING_FIELDS = {PTC_VOTE: 'ptc_sampling', SINGLE_ATTESTATION: 'attestation_sampling'}


def processing_chains(data):
    started, finished = data['validation_started'], data['validation_finished']
    decode = (data['decode_started'], data['decode_finished'])
    if data['outcome'] == 'decode_error':
        # Any validation on this path started on serialized data.
        decode = (started, *decode)
    return (
        (data['submitted'], data['admission'].get('at', {}), started, finished),
        (*decode, finished),
    )


def check(record):
    """Validate exact shape and locally checkable source/identity/order invariants."""
    VALIDATOR.validate(record)
    data = record['data']
    pid = record['process_id']
    name = record['event_name']
    if name == 'eth.cl.context':
        require(data['clock']['source_process_id'] == pid, 'Source clock is not the emitter')
        for v in [data['chain']['slot_duration_ns'], data['clock']['wall_resolution_ns'], data['clock']['monotonic_resolution_ns']]:
            require(int(v) > 0, 'Clock/slot duration must be positive')
        kinds = [c['object_kind'] for c in data['coverage']]
        require(len(kinds) == len(set(kinds)), 'Duplicate coverage kind')
        for coverage in data['coverage']:
            kind = coverage['object_kind']
            if kind in VOTE_LABELS:
                label = VOTE_LABELS[kind]
                require(bool(coverage['receive_sources']) == (coverage['hooks']['receipt']['status'] == 'available'),
                        f'{label} receipt hook and source coverage disagree')
                if coverage['receipt_identity'] == 'gossip_id':
                    require(data['gossip_id_rule'] != 'not_applicable',
                            f'{label} receipt requires a native gossip ID rule')
        for field in VOTE_SAMPLING_FIELDS.values():
            if field in data:
                check_slot_sampling(data[field])
        return
    if name == ATTESTATION_SUBSCRIPTION:
        check_occurrence(record, data['observed'])
        return
    for key in ['publication', 'attempt', 'receipt', 'stage_id', 'related_receipt', 'related_attempt']:
        if key in data and 'process_id' in data[key]:
            require(data[key]['process_id'] == pid, 'Cross-process local reference')
    if name.endswith('received') and data['source'] == 'replay':
        require(record['mode'] == 'replay', 'Replay delivery must be marked replay')
    obj = data.get('object', {})
    if 'builder_index' in obj:
        require(int(obj['builder_index']) <= 18446744073709551615, 'Builder index exceeds uint64')
    for field in ('validator_index', 'attester_index', 'committee_index'):
        if field in obj:
            require(int(obj[field]) <= 18446744073709551615,
                    f"{field.replace('_', ' ').capitalize()} exceeds uint64")
    if 'kind' in obj:
        require(obj['kind'] == data['object_kind'], 'Object kind mismatch')
    if data['object_kind'] in VOTE_LABELS and 'gossip_id' in data['message']:
        label = VOTE_LABELS[data['object_kind']]
        require(isinstance(obj['fork_digest'], str), f'Native {label} message requires the vote fork digest')
    if name.endswith('publication'):
        chains = ((data['handoff'], data['invoked'], data['result'].get('at', {})),)
        require(data['object'] != {'missing':'not_decoded'}, 'Publication already has a signed object')
        if data['role'] != 'originator':
            require(data['origin'] == {'basis':'unknown'}, 'Non-originator must not claim origin evidence')
    elif name.endswith('processed'):
        chains = processing_chains(data)
        if data['outcome'] == 'decode_error':
            require(data['object'] == {'missing':'not_decoded'}, 'Decode failure cannot claim decoded identity')
            started, finished = data['validation_started'], data['validation_finished']
            if started == {'missing': 'not_reached'}:
                require(finished == started, 'Validation finished without starting')
            else:
                require(started != {'missing': 'not_applicable'} and
                        (point(finished) or finished == {'missing': 'not_exposed'}),
                        'Decode failure must preserve the started validation operation')
    else:
        occurrence = data.get('received', data.get('observed'))
        check_occurrence(record, occurrence)
        return
    for chain in chains:
        for boundary in chain:
            if point(boundary):
                require(boundary['process_id'] == pid, 'Mixed source clock origins')
    check_summary(record, *chains)


def check_occurrence(record, occurrence):
    require(occurrence['process_id'] == record['process_id'], 'Mixed source clock origins')
    require(record['timestamp_unix_ns'] == occurrence['unix_ns'], 'Source event time differs from occurrence')


def check_attestation_route(data, protocol):
    if protocol != 'gossipsub':
        return
    native_id = 'gossip_id' in data['message']
    if native_id or data.get('source') == 'gossip':
        subnet = data['attestation_subnet']
        require(isinstance(subnet, int), 'GossipSub attestation route lacks its observed subnet')
        digest = data['object']['fork_digest'][2:]
        topic = f'/eth2/{digest}/beacon_attestation_{subnet}/ssz_snappy'
        if native_id:
            require(data['message']['topic'] == topic, 'Attestation topic, subnet and fork digest disagree')


def check_sequence(records):
    """Allow reordering/retry replay; reject conflicting identity and count unresolved joins."""
    seen, contexts, receipts, attempts, publications, stages = {}, {}, {}, {}, {}, {}
    unique = []
    for record in records:
        check(record)
        key = (record['process_id'], record['event_seq'])
        if key in seen:
            require(seen[key] == record, 'Conflicting export retry')
            continue
        seen[key] = record
        unique.append(record)
        d = record['data']
        name = record['event_name']
        if name == 'eth.cl.context':
            k = (record['process_id'], record['context_id'])
            require(k not in contexts or contexts[k]['data'] == d, 'Mutable CL context')
            contexts[k] = record
        table, field = (receipts, 'receipt') if name.endswith('received') else (attempts, 'attempt') if name.endswith('processed') else (publications,'publication') if name.endswith('publication') else (stages,'stage_id') if name.endswith('object_stage') else (None,None)
        if table is not None:
            k = (d[field]['process_id'], d[field]['id'])
            require(k not in table, 'Reused lifecycle ID')
            table[k] = record
    result = {'unresolved_contexts':0, 'unresolved_receipts':0, 'missing_receipt_ids':0}
    objects_by_message, votes_by_root = {}, {}
    subscriptions = defaultdict(list)
    for r in unique:
        d = r['data']; name = r['event_name']
        ctx = contexts.get((r['process_id'],r['context_id']))
        if ctx is None:
            result['unresolved_contexts'] += 1
        elif name == ATTESTATION_SUBSCRIPTION:
            require(ctx['data'].get('attestation_subscriptions', {}).get('status') == 'available',
                    'Subscription history outside declared coverage')
            require((r['node_id'], r['mode']) == (ctx['node_id'], ctx['mode']),
                    'Attestation scope differs from context')
            scope = (r['process_id'], r['context_id'], d['fork_digest'])
            subscriptions[scope].append(d)
        elif name != 'eth.cl.context':
            kind = d['object_kind']
            coverage = next((c for c in ctx['data']['coverage'] if c['object_kind'] == kind), None)
            require(coverage is not None, 'Object outside declared coverage')
            if kind in VOTE_SAMPLING_FIELDS:
                sampling = ctx['data'].get(VOTE_SAMPLING_FIELDS[kind])
                # Pre-0.16 PTC contexts had no attribute. Resolve provenance in deployment metadata.
                if sampling is not None:
                    require(measured_slot(d['object']['slot'], sampling),
                            f'{VOTE_LABELS[kind]} vote slot outside sampling schedule')
            if (kind == PTC_VOTE and 'gossip_id' in d['message']
                    and ctx['data']['protocol'] == 'gossipsub'):
                topic = f"/eth2/{d['object']['fork_digest'][2:]}/payload_attestation_message/ssz_snappy"
                require(d['message']['topic'] == topic, 'PTC message topic and vote fork digest disagree')
            if kind == SINGLE_ATTESTATION:
                require((r['node_id'], r['mode']) == (ctx['node_id'], ctx['mode']),
                        'Attestation scope differs from context')
                if 'gossip_id' in d['message']:
                    require(ctx['data']['gossip_id_rule'] != 'not_applicable',
                            'Native attestation ID requires a declared ID rule')
                check_attestation_route(d, ctx['data']['protocol'])
            if name.endswith('received'):
                require(d['source'] in coverage['receive_sources'], 'Source outside declared coverage')
                if kind in VOTE_LABELS:
                    require(vote_receipt_key(kind, coverage['receipt_identity'], d['message'], d['object'])
                            is not None, f'{VOTE_LABELS[kind]} receipt lacks its declared identity')
            if name.endswith('publication'):
                require(d['role'] in coverage['publication_roles'], 'Role outside declared coverage')
        if ctx is not None and 'kind' in d.get('object', {}) and 'gossip_id' in d.get('message', {}):
            chain = ctx['data']['chain']; message = d['message']; obj = d['object']
            key = (chain['genesis_validators_root'], chain['genesis_time_unix_seconds'], ctx['data']['protocol'], ctx['data']['gossip_id_rule'], message['topic'], message['gossip_id'])
            known = objects_by_message.setdefault(key, {})
            merge_object_claims(known, obj, 'Conflicting object identity for network message')
        if ctx is not None and d.get('object_kind') in VOTE_LABELS:
            kind = d['object_kind']
            vote_key = vote_receipt_key(kind, 'signed_vote_root', d['message'], d['object'])
            if vote_key is not None:
                chain = ctx['data']['chain']
                key = (chain['genesis_validators_root'], chain['genesis_time_unix_seconds'], vote_key)
                known = votes_by_root.setdefault(key, {})
                merge_object_claims(known, d['object'], f'Conflicting {VOTE_LABELS[kind]} vote identity for signed root')
        if name.endswith('processed'):
            key = ref_key(d['receipt'])
            if key is None:
                result['missing_receipt_ids'] += 1
                continue
            rec = receipts.get(key)
            if rec is None:
                result['unresolved_receipts'] += 1
                continue
            received = int(rec['data']['received']['mono_ns'])
            require(int(d['closed']['at']['mono_ns']) >= received, 'Terminal before receipt')
            for chain in processing_chains(d):
                for boundary in chain:
                    if point(boundary):
                        require(int(boundary['mono_ns']) >= received, 'Processing before receipt')
    for history in subscriptions.values():
        subscription_intervals(history)
    check_partial_identity(unique, contexts)
    return result
