"""Project the Orbit JSON Schema into the Weaver event registry."""
import argparse
import json
from pathlib import Path

import yaml
from build_registry import COMMON

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas/orbit.schema.json').read_text())
NAMESPACE = 'eth.orbit.'
BRIEFS = {
    'context': 'Effective chain, limits, clock and Orbit measurement hooks for one process.',
    'duty_scheduled': 'Discovery or revised scheduling of one actual Orbit proposal duty.',
    'duty_completed': 'Terminal closure of a scheduled Orbit proposal duty revision.',
    'proposal_attempt': 'One proposal construction attempt and its actual signature packing observations.',
    'block_verification': 'Ordinary attestation signature verification in one decoded block validation attempt.',
}
FIELDS = {
    'attempt': 'Local reference to one actual construction or block validation attempt.',
    'chain': 'Genesis validators root, genesis UTC time and slot duration.',
    'fork_digest': 'Effective fork digest for this immutable context.',
    'client_revision': 'Revision of the emitting client build.',
    'instrumentation_revision': 'Revision of its Orbit instrumentation.',
    'deployment_ref': 'Operator-provided deployment reference.',
    'clock': 'Source clock identity and UTC and monotonic resolution.',
    'hooks': 'Actual duty, packing and verification boundaries and their availability.',
    'signature_limits': 'Effective signature caps and XMSS bytes per signature.',
    'duty': 'Owning duty reference and, on a construction record, its exact revision.',
    'revision': 'Zero-based revision of the scheduled duty.',
    'slot': 'Slot of the proposal duty or decoded block.',
    'proposer_index': 'Validator index assigned to propose in the recorded slot.',
    'known': 'Actual schedule discovery point.',
    'closed': 'Actual summary closure point and cause.',
    'outcome': 'Event-specific duty, construction or verification outcome.',
    'reason': 'Bounded reason for this outcome.',
    'proposal_attempt': 'Selected or terminal construction attempt reference, when exposed.',
    'started': 'Beginning of the block-specific ordinary signature verification interval, or a gap.',
    'finished': 'Resolution of the block-specific ordinary signature verification interval, or a gap.',
    'parent_root': 'Parent beacon block root chosen for this construction attempt, or a gap.',
    'candidate_root': 'Beacon message root of the constructed unsigned candidate, when exposed.',
    'block_root': 'Beacon message root of the signed or received block, when exposed.',
    'packing': 'Pack timing, eligibility, selected signatures and observed slashing budget.',
    'input_signatures': 'Number of ordinary attestation signature positions in the decoded block, or a gap.',
    'fresh_verifications': 'Actually started fresh XMSS checks, counted by signature position, or a gap.',
    'cache_hits': 'Signature positions satisfied by a known previous valid result, or a gap.',
    'counts_coverage': 'Completeness of attributed verification counters.',
    'cl_processing': 'Causal CL block processing-attempt reference, when exposed.',
    'cl_publication': 'Corresponding CL block publication-attempt reference, when exposed.',
    'scheduled_publish_unix_ns': 'Nominal publication target for this duty revision.',
    'deadline_unix_ns': 'Actual abandonment cutoff for a missed proposal duty.',
    'published_at': 'Whole-object publication invocation with known accepted outcome, or a timing gap.',
}


def resolve(shape):
    while '$ref' in shape:
        shape = SCHEMA['$defs'][shape['$ref'].rsplit('/', 1)[-1]]
    return shape


def model():
    fields, events = {}, []
    for name, brief in BRIEFS.items():
        payload = SCHEMA['$defs'][name]
        attributes = [dict(ref=key, requirement_level='required') for key in COMMON]
        for key, shape in payload['properties'].items():
            ref = NAMESPACE + key
            resolved = resolve(shape)
            enum = resolved.get('enum', [])
            kind = {'integer': 'int', 'string': 'string'}.get(resolved.get('type'), 'any')
            if enum and all(isinstance(value, str) for value in enum):
                kind = 'string'
            prior = fields.get(ref)
            if prior is not None and prior['type'] != kind:
                kind = 'any'
            field = dict(id=ref, type=kind, brief=FIELDS[key], stability='development')
            if kind == 'string':
                field['examples'] = [enum[0] if enum else 'example']
            fields[ref] = field
            presence = 'required' if key in payload['required'] else 'opt_in'
            if key == 'deadline_unix_ns':
                presence = {'conditionally_required': 'When an actual cutoff causes a missed_deadline outcome.'}
            attributes.append(dict(ref=ref, requirement_level=presence))
        if name in ('duty_completed', 'proposal_attempt', 'block_verification'):
            attributes.append(dict(ref='error.type', requirement_level={
                'conditionally_required': 'When the event reports a failure outcome defined in spec/orbit.md.'
            }))
        event = NAMESPACE + name
        events.append(dict(id='event.' + event, type='event', name=event, brief=brief,
                           stability='development', attributes=attributes,
                           note='No structured Body. Validate nested shape with schemas/orbit.schema.json and apply spec/orbit.md.'))
    return {'groups': [dict(id='registry.eth_orbit', type='attribute_group',
                            brief='Orbit telemetry payload attributes.', stability='development',
                            attributes=list(fields.values())), *events]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true', help='Fail if committed registry differs from schema projection')
    args = parser.parse_args()
    output = yaml.safe_dump(model(), sort_keys=False, width=110)
    path = ROOT / 'registry/orbit.yaml'
    if args.check:
        if path.read_text() != output:
            raise SystemExit('Orbit registry drift: run python tools/build_orbit_registry.py')
    else:
        path.write_text(output)


if __name__ == '__main__':
    main()
