"""Check Orbit shapes, timing, attempt joins and typed protobuf round trips."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from otlp import ORBIT_EVENTS, VERSION, any_value, decode, encode, error_type

ROOT = Path(__file__).resolve().parents[1]
NAMESPACE = 'eth.orbit.'
FIXTURES = ROOT / 'tests/fixtures/orbit'


def require(condition, description):
    if not condition:
        raise ValueError(description)


def is_known(value):
    return not isinstance(value, dict) or 'missing' not in value


def reference(value):
    return (value['process_id'], value['id']) if is_known(value) else None


def duty_key(data):
    return (*reference(data['duty']), data['revision'])


def ordered(points):
    clock_points = {}
    for point in points:
        if is_known(point):
            process = point['process_id']
            mono_ns = int(point['mono_ns'])
            require(mono_ns >= clock_points.get(process, 0), 'Reversed process-local interval')
            clock_points[process] = mono_ns


def check_record(record):
    name, data = record['event_name'].removeprefix(NAMESPACE), record['data']
    process = record['process_id']
    if name == 'context':
        require(data['clock']['source_process_id'] == process, 'Context clock does not belong to emitter')
        limits = data['signature_limits']
        require(0 < limits['total'] and max(limits['orbit'], limits['attester_slashing']) <= limits['total'],
                'Inconsistent effective signature limits')
        return
    if name == 'duty_scheduled':
        require(data['duty']['process_id'] == process, 'Schedule must be owned by the duty authority')
        occurred = data['known']
    else:
        occurred = data['closed']['at']
    require(occurred['process_id'] == process and occurred['unix_ns'] == record['timestamp_unix_ns'],
            'Occurrence must be the local source point')

    if name == 'duty_completed':
        ordered((data['published_at'], occurred))
        return
    if name == 'duty_scheduled':
        return
    require(data['attempt']['process_id'] == process, 'Attempt does not belong to emitter')

    if name == 'proposal_attempt':
        pack = data['packing']
        for field in ('selection_cut', 'started', 'finished'):
            point = pack[field]
            require(not is_known(point) or point['process_id'] == process, 'Pack point has a foreign clock')
        ordered((pack['started'], pack['finished'], occurred))
        ordered((pack['selection_cut'], pack['finished'], occurred))
        for role in ('core', 'orbit'):
            selected, eligible = pack['selected'][role], pack['eligible'][role]
            if is_known(selected) and is_known(eligible):
                require(selected <= eligible, 'Selected signatures exceed the assessed eligible population')
        return

    start, finish = data['started'], data['finished']
    for point in (start, finish):
        require(not is_known(point) or point['process_id'] == process, 'Verification point has a foreign clock')
    require(not is_known(finish) or start.get('missing') != 'not_reached',
            'Verification finished before work was reached')
    ordered((start, finish, occurred))
    counters = (data['fresh_verifications'], data['cache_hits'])
    if is_known(data['input_signatures']):
        reached = sum(count for count in counters if is_known(count))
        require(reached <= data['input_signatures'], 'Verification accounts for more signatures than the block carries')
        if data['outcome'] == 'valid' and data['counts_coverage'] == 'complete':
            require(reached == data['input_signatures'], 'Valid complete result leaves signature positions unaccounted')


def check_sequence(records):
    seen, contexts, records_by_id = {}, {}, {}
    for record in records:
        emitter = record['process_id']
        retry_key = (emitter, record['event_seq'])
        if retry_key in seen:
            require(seen[retry_key] == record, 'Conflicting export retry')
            continue
        seen[retry_key] = record
        name, data = record['event_name'], record['data']
        if name in (NAMESPACE + 'context', 'eth.cl.context'):
            key = (name, emitter, record['context_id'])
            require(key not in contexts or contexts[key] == data, 'Mutated immutable context')
            contexts[key] = data
        key = None
        if name in (NAMESPACE + 'duty_scheduled', NAMESPACE + 'duty_completed'):
            key = duty_key(data)
        elif name in (NAMESPACE + 'proposal_attempt', NAMESPACE + 'block_verification', 'eth.cl.object_processed'):
            key = reference(data['attempt'])
        elif name == 'eth.cl.object_publication':
            key = reference(data['publication'])
        if key is not None:
            require((name, key) not in records_by_id, 'Duplicate occurrence with a distinct export identity')
            records_by_id[name, key] = record

    unresolved_contexts = 0
    unresolved_schedules = 0
    missing_terminals = 0
    offsets, matched_attempts, matched_cl = {}, 0, 0
    unresolved_attempts, unresolved_cl = 0, 0

    def lookup(name, key):
        return records_by_id.get((name, key))

    def context(record):
        family = record['event_name'].rsplit('.', 1)[0]
        return contexts.get((family + '.context', record['process_id'], record['context_id']))

    def check_related(source, target, source_root=None, target_root=None, *, allow_remote_bn=False):
        left, right = source['data'], target['data']
        source_context, target_context = context(source), context(target)
        if source_context is not None and target_context is not None:
            require(source_context['chain'] == target_context['chain'], 'Related records have incompatible chains')
            if 'fork_digest' in source_context and 'fork_digest' in target_context:
                require(source_context['fork_digest'] == target_context['fork_digest'],
                        'Related records have incompatible fork digests')
        require(source['mode'] == target['mode'], 'Related records have incompatible modes')
        if not allow_remote_bn or source['process_id'] == target['process_id']:
            require(source['node_id'] == target['node_id'], 'Related records have incompatible nodes')
        for field in ('slot', 'proposer_index'):
            require(field not in left or field not in right or left[field] == right[field],
                    f'Related records disagree on {field}')
        if source_root is not None and target_root is not None and is_known(source_root) and is_known(target_root):
            require(source_root == target_root, 'Related records disagree on block root')

    for record in seen.values():
        name, data = record['event_name'], record['data']
        if not name.startswith(NAMESPACE) or name == NAMESPACE + 'context':
            continue
        unresolved_contexts += context(record) is None
        if name == NAMESPACE + 'duty_scheduled':
            key = duty_key(data)
            missing_terminals += lookup(NAMESPACE + 'duty_completed', key) is None
            if data['revision'] > 0:
                prior = lookup(NAMESPACE + 'duty_completed', (*key[:-1], key[-1] - 1))
                if prior is not None:
                    check_related(record, prior)
                    require(prior['data']['outcome'] == 'superseded', 'Observed predecessor was not superseded')
                    ordered((prior['data']['closed']['at'], data['known']))
        elif name == NAMESPACE + 'duty_completed':
            key = duty_key(data)
            schedule = lookup(NAMESPACE + 'duty_scheduled', key)
            unresolved_schedules += schedule is None
            if schedule is not None:
                check_related(record, schedule)
                ordered((schedule['data']['known'], data['closed']['at']))
                if data['outcome'] == 'published' and is_known(data['published_at']):
                    offsets[key] = (
                        int(data['published_at']['unix_ns']) - int(schedule['data']['scheduled_publish_unix_ns'])
                    )
            pack_ref = reference(data['proposal_attempt'])
            pack = lookup(NAMESPACE + 'proposal_attempt', pack_ref)
            unresolved_attempts += pack_ref is not None and pack is None
            if pack is not None:
                check_related(record, pack, data['block_root'], pack['data']['candidate_root'], allow_remote_bn=True)
                if is_known(pack['data']['duty']):
                    require(duty_key(pack['data']['duty']) == key, 'Pack points to a different duty revision')
                matched_attempts += 1
            cl_ref = reference(data['cl_publication'])
            cl_name = 'eth.cl.object_publication'
        elif name == NAMESPACE + 'proposal_attempt':
            if is_known(data['duty']):
                schedule = lookup(NAMESPACE + 'duty_scheduled', duty_key(data['duty']))
                if schedule is not None:
                    check_related(record, schedule, allow_remote_bn=True)
            continue
        elif name == NAMESPACE + 'block_verification':
            cl_ref = reference(data['cl_processing'])
            cl_name = 'eth.cl.object_processed'
        else:
            continue

        if name == NAMESPACE + 'duty_scheduled':
            continue
        cl_record = lookup(cl_name, cl_ref)
        unresolved_cl += cl_ref is not None and cl_record is None
        if cl_record is not None:
            cl_data = cl_record['data']
            require(cl_data['object_kind'] == 'beacon_block', 'Orbit link targets a nonblock CL event')
            cl_object = cl_data['object']
            check_related(record, {**cl_record, 'data': cl_object},
                          data['block_root'], cl_object.get('beacon_block_root'),
                          allow_remote_bn=cl_name == 'eth.cl.object_publication')
            if name == NAMESPACE + 'duty_completed' and data['outcome'] == 'published':
                if is_known(data['published_at']) and is_known(cl_data['invoked']):
                    require(data['published_at'] == cl_data['invoked'], 'Linked publication invocation differs')
                result = cl_data['result']
                require(result['outcome'] in ('accepted', 'unknown', 'pending')
                        and result.get('reason') != 'accepted_zero_recipients',
                        'Published duty contradicts its CL result')
            matched_cl += 1
    return dict(unresolved_contexts=unresolved_contexts, unresolved_schedules=unresolved_schedules,
                missing_terminals=missing_terminals, offsets=offsets, matched_attempts=matched_attempts,
                matched_cl=matched_cl, unresolved_attempts=unresolved_attempts, unresolved_cl=unresolved_cl)


def load_examples():
    return json.loads((FIXTURES / 'examples.json').read_text())


def mutate(records, edits):
    copies = deepcopy(records)
    for name, change in edits.items():
        for location, value in change.items():
            target = copies[name]
            fields = location.split('.')
            for field in fields[:-1]:
                target = target[field]
            if value is None:
                del target[fields[-1]]
            else:
                target[fields[-1]] = value
    return copies


def validate_orbit():
    schema = json.loads((ROOT / 'schemas/orbit.schema.json').read_text())
    envelope = json.loads((ROOT / 'schemas/envelope.schema.json').read_text())
    cl = json.loads((ROOT / 'schemas/cl.schema.json').read_text())
    Draft202012Validator.check_schema(schema)
    assert set(schema['properties']['event_name']['enum']) == ORBIT_EVENTS
    assert {**schema['properties'], 'event_name': envelope['properties']['event_name']} == envelope['properties']
    assert schema['required'] == envelope['required']
    for primitive in ('count', 'ns', 'ref', 'time', 'point', 'observed_point', 'closed', 'hook'):
        assert schema['$defs'][primitive] == cl['$defs'][primitive], primitive
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    cl_validator = Draft202012Validator(cl, format_checker=FormatChecker())
    examples = load_examples()
    records = list(examples.values())
    for record in records:
        if record['event_name'] in ORBIT_EVENTS:
            validator.validate(record)
            check_record(record)
        else:
            cl_validator.validate(record)
    for display_body in (None, 'Orbit contract fixture'):
        wire = encode(records, display_body=display_body)
        parsed = ExportLogsServiceRequest.FromString(wire.SerializeToString())
        assert decode(parsed) == records

    cases = json.loads((FIXTURES / 'conformance.json').read_text())
    assert cases['schema_version'] == VERSION
    joined = check_sequence([*reversed(records), records[0]])
    expected = cases['joined']
    assert joined == {
        **expected, 'offsets': {(process, duty, revision): offset
                                for process, duty, revision, offset in expected['offsets']},
    }
    remote_bn = deepcopy(records)
    for record in remote_bn:
        if record['process_id'] == examples['bn_context']['process_id']:
            record['node_id'] = 'separate-beacon-node'
    assert check_sequence(remote_bn) == joined
    for target, expected_offset in cases['publish_offsets']:
        modified = mutate(examples, {'success_schedule': {'data.scheduled_publish_unix_ns': target}})
        schedule = modified['success_schedule']
        validator.validate(schedule)
        check_record(schedule)
        actual = check_sequence(list(modified.values()))['offsets']
        assert actual[duty_key(schedule['data'])] == expected_offset
    for name, reason in cases['errors'].items():
        assert error_type(examples[name]) == reason, name
    for case in cases['invalid']:
        modified = mutate(examples, case['edits'])
        try:
            for name in case['edits']:
                record = modified[name]
                if record['event_name'] in ORBIT_EVENTS:
                    validator.validate(record)
                    check_record(record)
                else:
                    cl_validator.validate(record)
            check_sequence(list(modified.values()))
        except (ValueError, ValidationError):
            pass
        else:
            raise AssertionError(f"Invalid Orbit observation accepted: {case['name']}")
    # Structured values, foreign-family attributes and unknown event names must
    # not survive the lossless reference OTLP mapping.
    sample = examples['packed']
    for key, value, should_decode in (
        ('eth.orbit.packing', json.dumps(sample['data']['packing']), True),
        ('pq.duty', sample['data']['duty'], False),
        ('eth.cl.attempt', sample['data']['attempt'], False),
    ):
        log_request = encode([sample])
        log = log_request.resource_logs[0].scope_logs[0].log_records[0]
        attr = next((attr for attr in log.attributes if attr.key == key), None)
        if attr is None:
            attr = log.attributes.add(key=key)
        attr.value.CopyFrom(any_value(value))
        if should_decode:
            assert not validator.is_valid(decode(log_request)[0])
        else:
            try:
                decode(log_request)
            except ValueError:
                pass
            else:
                raise AssertionError(f'Wrong family attribute survived: {key}')
    subprocess.run([sys.executable, str(ROOT / 'tools/build_orbit_registry.py'), '--check'], check=True)
    return {'orbit_and_cl_fixture_records': len(records), 'protobuf_roundtrip_records': len(records),
            'invalid_cases_rejected': len(cases['invalid']), 'matched_attempts': joined['matched_attempts'],
            'matched_cl': joined['matched_cl'], 'out_of_order_and_explicit_gaps': 'passed'}


if __name__ == '__main__':
    print(json.dumps(validate_orbit(), indent=2))
