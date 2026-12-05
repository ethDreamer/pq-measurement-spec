"""Project bandwidth context attributes; JSON Schema defines nested structures. Metrics are in bandwidth_metrics.yaml."""
import argparse
import json
from pathlib import Path
import yaml
from build_registry import COMMON

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / 'schemas/bandwidth.schema.json').read_text())


def model():
    fields, groups = {}, []
    briefs = {
        'eth.cl.traffic_context': 'Immutable traffic coverage, hook and encoding context for the bandwidth profile.',
        'eth.cl.traffic_object_bytes': 'Indexed native object byte batch or coverage seal for one bounded I/O window.',
    }
    for event in SCHEMA['properties']['event_name']['enum']:
        attrs = [dict(ref=k, requirement_level='required') for k in COMMON]
        context = SCHEMA['$defs'][event.removeprefix('eth.cl.')]
        for key, shape in context['properties'].items():
            description = shape.get('description')
            while '$ref' in shape:
                shape = SCHEMA['$defs'][shape['$ref'].split('/')[-1]]
            name = 'eth.cl.traffic.' + key
            typ = 'string' if shape.get('type') == 'string' or isinstance(shape.get('const'), str) else 'any'
            brief = description or shape.get('description') or (
                key.replace('_', ' ').capitalize()
                + '; exact nested constraints and accounting semantics are defined in spec/bandwidth.md and schemas/bandwidth.schema.json.'
            )
            fields[name] = dict(id=name, type=typ, brief=brief, stability='development')
            if typ == 'string':
                fields[name]['examples'] = [shape.get('const', 'example')]
            requirement = 'required' if key in context['required'] else 'opt_in'
            attrs.append(dict(ref=name, requirement_level=requirement))
        groups.append(dict(id='event.' + event, type='event', name=event,
                           brief=briefs[event],
                           stability='development', attributes=attrs,
                           note='Optional bandwidth selector. JSON Schema and semantic validation remain required.'))
    return {'groups': [dict(id='registry.eth_cl_traffic', type='attribute_group', brief='Bounded bandwidth event attributes.', stability='development', attributes=list(fields.values()))] + groups}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    output = yaml.safe_dump(model(), sort_keys=False, width=110)
    path = ROOT / 'registry/bandwidth.yaml'
    if args.check:
        if path.read_text() != output:
            raise SystemExit('Bandwidth registry drift: run tools/build_bandwidth_registry.py')
    else:
        path.write_text(output)


if __name__ == '__main__':
    main()
