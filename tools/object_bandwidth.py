"""Reference validation and joins for bounded native-object byte windows."""
from collections import defaultdict

from bandwidth import DIRECTIONS, OBJECT_PATHS, SIGNED_MAX, VALIDATOR, WOOF_ID_RULE, check_sequence, require

EVENT = 'eth.cl.traffic_object_bytes'
DA_KINDS = {'data_column_full', 'data_column_partial'}
DA_RULE = 'da-column-v1'
BYTE_COMPONENTS = ('data_bytes', 'control_bytes', 'framing_bytes', 'reference_bytes')
DIRECTION_KEYS = {direction: key for key, direction in DIRECTIONS.items()}


def chain_key(context):
    data = context['data']
    return data['network'], data['genesis_validators_root'], data['genesis_time_unix_ns']


def native_key(context, protocol, row, coverage):
    scope = context['process_id'] if coverage['id_scope'] == 'process' else None
    return (*chain_key(context), protocol, row['kind'], row['topic'], coverage['id_rule'], scope, row['native_id'])


def semantic_key(chain, row):
    alias = row['alias']
    kind = 'data_column' if row['kind'] in DA_KINDS else row['kind']
    return (*chain, kind, alias['rule'], alias['slot'], alias['commitment'], alias.get('column_index'))


def check_object_record(record):
    VALIDATOR.validate(record)
    require(record['event_name'] == EVENT, 'Expected object byte event')
    data = record['data']
    start, end = (int(data[f'window_{bound}_unix_ns']) for bound in ('start', 'end'))
    timestamp = int(record['timestamp_unix_ns'])
    require(0 < start < end <= SIGNED_MAX and 0 < timestamp <= SIGNED_MAX, 'Invalid object window timestamps')
    if 'clock_uncertain_since_unix_ns' in data:
        since = int(data['clock_uncertain_since_unix_ns'])
        require(since <= min(start, timestamp), 'Invalid clock uncertainty bound')
        require(data.get('seal', {}).get('status') != 'complete', 'Clock-uncertain seal must be partial')
    else:
        require(end <= timestamp, 'Object window ends after source timestamp without clock uncertainty')
    if 'seal' in data:
        seal = data['seal']
        if seal['status'] == 'complete':
            require(seal.get('capture_lost_bytes') == 0, 'Complete seal requires known zero capture loss')
        return
    for row in data['batch']['rows']:
        if 'bytes' in row:
            total = sum(row['bytes'].values())
            require(0 < total <= SIGNED_MAX, 'Object byte row requires a positive signed-int64 sum')
        if 'alias' in row:
            alias = row['alias']
            is_column = row['kind'] in DA_KINDS
            require((alias['rule'] == DA_RULE) == is_column and ('column_index' in alias) == is_column,
                    'DA aliases require a verified block root and column index')
            if row['kind'] == 'data_column_partial' or data['protocol'] == 'waggle':
                require(alias['evidence'] == 'verified_native_binding', 'Alias needs verified native binding')


def check_object_row(context, protocol, row, kind):
    require(any(kind.get(path) == 'observed' for path in OBJECT_PATHS), 'Undeclared object kind')
    if 'bytes' in row:
        counts = row['bytes']
        require((kind.get('owned_frames') == 'observed') == ('data_bytes' in counts),
                'Owned-frame byte fields must match declared coverage')
        require((kind.get('reference_control') == 'observed') == ('reference_bytes' in counts),
                'Reference-control byte field must match declared coverage')
    if kind['id_rule'] == WOOF_ID_RULE:
        native_id = bytes.fromhex(row['native_id'][2:])
        require(len(native_id) == 48, 'Invalid WOOF native ID length')
        if 'alias' in row:
            require(row['alias']['slot'] == int.from_bytes(native_id[:8], 'little'), 'WOOF alias slot mismatch')
    return native_key(context, protocol, row, kind)


def read_object_windows(records, contexts):
    """Resolve a capture. Keep missing contexts, missing batches and conflicts visible."""
    contexts = tuple(contexts)
    check_sequence(contexts)
    by_context = {(r['process_id'], r['context_id']): r for r in contexts}
    unique = {(r['process_id'], r['event_seq']): r for r in contexts}
    windows = {}
    clock_uncertainty = defaultdict(list)
    for record in records:
        check_object_record(record)
        identity = (record['process_id'], record['event_seq'])
        if identity in unique:
            require(record == unique[identity], 'Conflicting event retry')
            continue
        unique[identity] = record
        data = record['data']
        process, context_id = record['process_id'], record['context_id']
        protocol, direction = data['protocol'], data['direction']
        start, end = (int(data[f'window_{bound}_unix_ns']) for bound in ('start', 'end'))
        if 'clock_uncertain_since_unix_ns' in data:
            since = int(data['clock_uncertain_since_unix_ns'])
            clock_uncertainty[process, protocol, direction].append((since, end))
        key = (process, context_id, protocol, direction, start, end)
        window = windows.setdefault(key, {
            'batches': {}, 'seal': None, 'rows': {}, 'kinds': {}, 'chain': None, 'complete': False,
        })
        context = by_context.get((process, context_id))
        if context is not None:
            limits = check_window_context(record, context, protocol, direction, end - start)
            window['kinds'] = limits['kinds']
            window['chain'] = chain_key(context)
        if 'seal' in data:
            require(window['seal'] is None, 'Repeated seal with different event identity')
            window['seal'] = data['seal']
        else:
            batch = data['batch']
            require(batch['index'] not in window['batches'], 'Repeated batch index with different event identity')
            window['batches'][batch['index']] = batch['rows']
        if context is not None and 'batch' in data:
            for row in batch['rows']:
                read_object_row(window, context, protocol, row, limits)
    validate_windows(windows, by_context, clock_uncertainty)
    return windows


def check_window_context(record, context, protocol, direction, duration):
    require(all(record[key] == context[key] for key in ('node_id', 'service_name', 'mode')),
            'Object window and context identity disagree')
    limits = (context['data'].get('protocol_io', {}).get(protocol, {})
              .get(DIRECTION_KEYS[direction], {}).get('objects', {}))
    require(any(paths.get(path) == 'observed' for paths in limits.get('kinds', {}).values() for path in OBJECT_PATHS),
            'Undeclared directional object coverage')
    require(duration <= int(limits['max_window_ns']), 'Object window exceeds declared duration')
    return limits


def read_object_row(window, context, protocol, row, limits):
    key = check_object_row(context, protocol, row, limits['kinds'].get(row['kind'], {}))
    entry = window['rows'].setdefault(key, {'bytes': None, 'aliases': set()})
    if 'bytes' in row:
        require(entry['bytes'] is None, 'Repeated byte delta for the same native key and window')
        entry['bytes'] = row['bytes']
    if 'alias' in row:
        entry['aliases'].add(semantic_key(window['chain'], row))


def validate_windows(windows, contexts, clock_uncertainty):
    ends = {}
    for key in sorted(windows, key=lambda key: (key[0], *key[2:])):
        window = windows[key]
        process, context_id, protocol, direction, start, end = key
        capture = (process, protocol, direction)
        require(start >= ends.get(capture, 0), 'Overlapping object windows')
        ends[capture] = end
        seal, batches = window['seal'], window['batches']
        if seal is not None:
            require(all(index < seal['batch_count'] for index in batches), 'Batch outside sealed index range')
        context = contexts.get((process, context_id))
        if context is None:
            continue
        limits = context['data']['protocol_io'][protocol][DIRECTION_KEYS[direction]]['objects']
        maximum = limits['max_rows_per_window']
        require(sum(map(len, batches.values())) <= maximum, 'Object window row cap exceeded')
        require(all(index < maximum for index in batches) and (seal is None or seal['batch_count'] <= maximum),
                'Object window batch cap exceeded')
        window['complete'] = bool(
            seal and len(batches) == seal['batch_count']
            and seal['status'] == 'complete' and seal['unresolved_bytes'] == 0
            and not any(start < until and since < end for since, until in clock_uncertainty.get(capture, ()))
        )


def resolved_aliases(windows):
    """Late verified aliases can join earlier bytes. Conflicting aliases stay ambiguous."""
    aliases = defaultdict(set)
    for window in windows.values():
        for key, entry in window['rows'].items():
            aliases[key].update(entry['aliases'])
    return {key: next(iter(values)) if len(values) == 1 else None for key, values in aliases.items()}


def cohort_deadline(context, protocol, direction, last_origin_slot):
    chain = context['data']
    objects = chain['protocol_io'][protocol][DIRECTION_KEYS[direction]]['objects']
    return (int(chain['genesis_time_unix_ns']) + (last_origin_slot + 1) * int(chain['slot_duration_ns'])
            + int(objects['followup_ns']))


def covered_bytes(windows, capture, native, start, end, paths):
    """Left-join one independently identified origin against one declared process segment."""
    require(start < end and paths and set(paths) <= set(OBJECT_PATHS), 'Invalid cohort window or object paths')
    network, genesis_root, genesis_time, protocol, family, _, rule, process_scope, _ = native
    chain = (network, genesis_root, genesis_time)
    cursor, total = start, 0
    for key, window in sorted(windows.items()):
        if key[:4] != capture:
            continue
        window_start, window_end = key[-2:]
        if window_end <= start or window_start >= end:
            continue
        if window_start != cursor or window_end > end or not window['complete']:
            return None
        kind = window['kinds'].get(family, {})
        if any(kind.get(path) != 'observed' for path in paths) or kind.get('id_rule') != rule:
            return None
        expected_scope = capture[0] if kind['id_scope'] == 'process' else None
        if chain != window['chain'] or process_scope != expected_scope or protocol != capture[2]:
            return None
        entry = window['rows'].get(native)
        if entry and entry['bytes']:
            if 'owned_frames' in paths:
                total += sum(entry['bytes'][component] for component in BYTE_COMPONENTS[:3])
            if 'reference_control' in paths:
                total += entry['bytes']['reference_bytes']
        cursor = window_end
    return total if cursor == end else None
