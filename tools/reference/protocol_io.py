"""Executable byte-span rules for negotiated protocol accounting fixtures."""
from collections import Counter


def accepted_spans(spans, offset, count):
    """Intersect a positive I/O prefix with ordered spans of the actual frame."""
    if offset < 0 or count < 0 or offset + count > sum(span['length'] for span in spans):
        raise ValueError('Accepted range outside the frame')
    position = 0
    for span in spans:
        end = position + span['length']
        overlap = min(end, offset + count) - max(position, offset)
        if overlap > 0:
            yield span, overlap
        position = end


def container_owner(owners):
    """Framing follows established full topics before category grouping."""
    topics = {value for kind, value in owners if kind == 'topic'}
    reasons = {value for kind, value in owners if kind == 'remainder'}
    if len(topics) > 1 or (topics and 'protocol_control' in reasons):
        return 'remainder', 'shared_framing'
    if topics and not reasons:
        return 'topic', next(iter(topics))
    for reason in ('capture_loss', 'unclassified_io', 'unknown_field', 'unresolved_topic'):
        if reason in reasons:
            return 'remainder', reason
    return 'remainder', 'shared_framing'


def reference_topic(entries, scope, native_id, now, max_age):
    """Use consistent, unexpired evidence in the reference's actual scope."""
    topics = {entry['topic'] for entry in entries
              if entry['scope'] == scope and entry['id'] == native_id
              and 0 <= now - entry['seen'] < max_age}
    return next(iter(topics)) if len(topics) == 1 else None


def replay_prefixes(fixture):
    """Replay accepted counts with already-classified raw frame spans."""
    totals, owners, objects, write_offsets = Counter(), Counter(), Counter(), Counter()
    frames = fixture['frames']
    categories = fixture['categories']
    snapshots = []
    for operation in fixture['operations']:
        direction, accepted = operation['direction'], operation['accepted']
        action = operation['action']
        if accepted < 0 or ('offered_buffers' in operation and accepted > sum(operation['offered_buffers'])):
            raise ValueError('I/O count outside offered buffers')
        if action == 'read':
            totals[direction] += accepted
        elif action == 'abandon':
            owners[(direction, 'unclassified_io')] += accepted
        elif action in {'write', 'settle'}:
            frame = frames[operation['frame']]
            if sum(span['length'] for span in frame['spans']) != len(bytes.fromhex(frame['wire_hex'])):
                raise ValueError('Spans do not describe the encoded frame')
            if action == 'write':
                transfer = operation['transfer']
                offset = write_offsets[transfer]
                write_offsets[transfer] += accepted
                totals[direction] += accepted
            else:
                offset = 0
            for span, size in accepted_spans(frame['spans'], offset, accepted):
                kind, value = span['owner']
                label = categories.get(value, 'uncovered_topic') if kind == 'topic' else value
                owners[(direction, label)] += size
                if 'object' in span:
                    objects[(direction, span['object'])] += size
        elif accepted or action not in {'queued', 'pending', 'reset'}:
            raise ValueError('Invalid I/O operation')
        settled = sum(n for (side, _), n in owners.items() if side == direction)
        pending = totals[direction] - settled
        if pending < 0 or (direction == 'transmit' and pending != 0):
            raise ValueError('I/O conservation failed')
        snapshots.append([totals[direction], settled, pending])
    return owners, objects, snapshots
