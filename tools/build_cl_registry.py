"""Independent CL registry projection; preserves existing PQ projection."""
import argparse
import json
from pathlib import Path
import yaml
from build_registry import COMMON
ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas/cl.schema.json').read_text())

def resolve(shape):
    while '$ref' in shape:
        shape = SCHEMA['$defs'][shape['$ref'].split('/')[-1]]
    return shape

def model():
    fields = {}
    events = SCHEMA['properties']['event_name']['enum']
    groups = []
    for event in events:
        payload = SCHEMA['$defs'][event.removeprefix('eth.cl.')]
        attrs = [dict(ref=k, requirement_level='required') for k in COMMON]
        required = set(payload['required'])
        for key, shape in payload['properties'].items():
            name = 'eth.cl.' + key
            shape = resolve(shape)
            typ = {'string': 'string', 'integer': 'int'}.get(shape.get('type'), 'any')
            attestation_only = key.startswith('attestation_') or (
                event == 'eth.cl.attestation_subscription' and key != 'observed'
            )
            spec = 'spec/cl-attestation.md' if attestation_only else 'spec/cl.md'
            brief = f"{key.replace('_', ' ').capitalize()}; precise occurrence and nested constraints are defined in {spec} and schemas/cl.schema.json."
            if key in ('attestation_sampling', 'ptc_sampling'):
                brief = 'Effective epoch length and sorted sampled slot positions, defined in spec/cl.md and schemas/cl.schema.json.'
            fields[name] = dict(id=name, type=typ, brief=brief, stability='development')
            if typ == 'string':
                fields[name]['examples'] = [shape.get('enum',['example'])[0]]
            presence = 'required' if key in required else 'opt_in'
            if event == 'eth.cl.object_received' and key == 'object':
                presence = {'conditionally_required': 'When the object kind is payload_attestation_message or single_attestation.'}
            if key == 'attestation_subnet':
                presence = {'conditionally_required': 'When the object kind is single_attestation.'}
            if key in ('attestation_sampling', 'attestation_subscriptions'):
                presence = {'conditionally_required': 'For a single_attestation context.'}
            if key == 'ptc_sampling':
                presence = {'conditionally_required': 'For a payload_attestation_message context from a registry 0.16.0 or newer emitter.'}
            attrs.append(dict(ref=name, requirement_level=presence))
        if event.endswith(('publication','processed','stage')):
            attrs.append(dict(ref='error.type', requirement_level={'conditionally_required':'When the event reports a failure outcome defined in spec/cl.md; derived from reason or outcome.'}))
        groups.append(dict(id='event.'+event,type='event',name=event,brief={
            'eth.cl.context':'Immutable consensus-object clock, protocol and hook coverage.',
            'eth.cl.object_publication':'One local signed-object handoff and networking result, including failures.',
            'eth.cl.object_received':'First complete-object application receipt before application validation.',
            'eth.cl.object_processed':'One processing attempt and its available first-observation reference.',
            'eth.cl.object_stage':'Actual native import, data-availability or EL result. Import and data-availability errors can report invalid_object.',
            'eth.cl.attestation_subscription':'Effective local attestation-subnet snapshot or membership change for one fork.'}[event],stability='development',attributes=attrs,note='No structured Body. Validate schemas/cl.schema.json plus lifecycle invariants in spec/cl.md; Weaver does not establish actual hook coverage.'))
    return {'groups':[dict(id='registry.eth_cl',type='attribute_group',brief='Consensus-object payload attributes.',stability='development',attributes=list(fields.values()))]+groups}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check',action='store_true');args=parser.parse_args()
    out=yaml.safe_dump(model(),sort_keys=False,width=110);path=ROOT/'registry/cl.yaml'
    if args.check:
        if path.read_text()!=out:raise SystemExit('CL registry drift: run python tools/build_cl_registry.py')
    else:path.write_text(out)
if __name__=='__main__':main()
