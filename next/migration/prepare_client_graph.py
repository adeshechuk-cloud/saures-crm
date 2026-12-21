"""Second-stage synthetic client graph binding rehearsal; no database or apply.

The manifest is an explicitly supplied fixture, not a trusted runtime export.
Only counts and digests leave this process. No real data, owner lookup, network,
database write, permission proof, apply, rollback, or gate decision occurs.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from plan_client_graph import (
    MAX_BYTES, MAX_ROWS, PIPELINES, STAGES, TERMINAL, bounded_int, day,
    plan, reject_number, text,
)
from plan_import import PlanError, fields, ref, require, unique_pairs

ENTITIES = ('client', 'company', 'deal')
TYPES = ('text', 'multiline', 'integer', 'number', 'date', 'select',
         'multiselect', 'boolean', 'link')
ID = re.compile(r'[1-9][0-9]{0,18}\Z')
DECIMAL = re.compile(r'-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?\Z')
SHA = re.compile(r'[0-9a-f]{64}\Z')
SYNTHETIC_LINK = re.compile(r'https://demo\.invalid/DEMO-[A-Za-z0-9_-]{1,80}\Z')
MAX_ID = 2**63 - 1
MAX_SAFE_INTEGER = 2**53 - 1


def ident(value):
    require(isinstance(value, str) and ID.fullmatch(value) and
            int(value) <= MAX_ID, 'Invalid manifest identifier')
    return value


def revision(value):
    ident(value)
    require(int(value) < MAX_ID, 'Invalid manifest revision')
    return value


def boolean(value):
    require(type(value) is bool, 'Invalid manifest flag')
    return value


def collection(value, maximum, label):
    require(isinstance(value, list) and len(value) <= maximum,
            label + ': bounded list required')
    return value


def unique_add(target, key, value, label):
    require(key not in target, 'Duplicate ' + label)
    target[key] = value


def graph_candidates(data):
    """Reproduce exclusion after the base planner has validated every edge."""
    excluded_clients = {c['ref'] for c in data['clients'] if c['is_dealer']}
    excluded_deals = {d['ref'] for d in data['deals']
                      if d['client_ref'] in excluded_clients or d['pipeline'] == 'Дилеры'}
    clients = [c for c in data['clients'] if c['ref'] not in excluded_clients]
    deals = [d for d in data['deals'] if d['ref'] not in excluded_deals]
    tasks = [t for t in data['tasks'] if t['client_ref'] not in excluded_clients
             and t['deal_ref'] not in excluded_deals]
    return clients, deals, tasks


def validate_value(definition, value):
    """Conservative synthetic subset of runtime types, never a proof of runtime validation."""
    if value is None:
        return not definition['required']
    kind, options = definition['type'], definition['options']
    try:
        if kind in ('text', 'multiline'):
            text(value, 4096, definition['required'])
            return True
        if kind == 'integer':
            return type(value) is int and -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER
        if kind == 'number':
            return (isinstance(value, str) and bool(DECIMAL.fullmatch(value))
                    and not bool(re.fullmatch(r'-0(?:\.0+)?', value)))
        if kind == 'date':
            day(value, True)
            return True
        if kind == 'boolean':
            return type(value) is bool
        if kind == 'select':
            return isinstance(value, str) and value in options
        if kind == 'multiselect':
            return (isinstance(value, list) and 1 <= len(value) <= 50
                    and all(isinstance(v, str) and v in options for v in value)
                    and len(set(value)) == len(value))
        if kind == 'link':
            return isinstance(value, str) and bool(SYNTHETIC_LINK.fullmatch(value))
    except PlanError:
        return False
    return False


def prepare(data, manifest):
    base = plan(data)
    fields(manifest, ('mode', 'plan_sha256', 'owners', 'stages',
                      'custom_field_entities', 'custom_values'), 'manifest')
    require(manifest['mode'] == 'synthetic-fixture', 'Synthetic manifest only')
    require(isinstance(manifest['plan_sha256'], str) and SHA.fullmatch(manifest['plan_sha256'])
            and manifest['plan_sha256'] == base['plan_sha256'], 'Manifest graph digest mismatch')

    clients, deals, tasks = graph_candidates(data)
    owner_refs = {r['owner_ref'] for r in clients + deals + tasks}
    stage_pairs = {(d['pipeline'], d['stage']) for d in deals}
    record_keys = {('client' if c['kind'] == 'Физлицо' else 'company', c['ref'])
                   for c in clients} | {('deal', d['ref']) for d in deals}
    blockers = set()

    owners = {}
    user_ids = set()
    for row in collection(manifest['owners'], MAX_ROWS, 'owners'):
        fields(row, ('ref', 'user_id', 'role', 'active'), 'owner binding')
        key, user_id = ref(row['ref']), ident(row['user_id'])
        require(key in owner_refs, 'Extraneous owner binding')
        require(user_id not in user_ids, 'Ambiguous owner binding')
        require(row['role'] in ('admin','manager','viewer'), 'Invalid fixture role')
        boolean(row['active'])
        if row['role'] != 'manager' or not row['active']:
            blockers.add('OWNER_NOT_ACTIVE_MANAGER')
        unique_add(owners, key, row, 'owner binding')
        user_ids.add(user_id)
    if set(owners) != owner_refs:
        blockers.add('OWNER_MAPPING_MISSING')

    stages, stage_ids, pipeline_revisions = {}, set(), {}
    for row in collection(manifest['stages'], len(PIPELINES) * len(STAGES), 'stages'):
        fields(row, ('source_pipeline', 'source_stage', 'pipeline_key', 'pipeline_revision',
                     'stage_id', 'stage_revision', 'semantic', 'pipeline_active',
                     'stage_active'), 'stage binding')
        require(isinstance(row['source_pipeline'], str) and isinstance(row['source_stage'], str)
                and row['source_pipeline'] in PIPELINES and row['source_stage'] in STAGES,
                'Invalid source stage binding')
        key = (row['source_pipeline'], row['source_stage'])
        require(key in stage_pairs, 'Extraneous stage binding')
        # No cross-pipeline relabel, no dealer destination and no semantic translation.
        require(row['pipeline_key'] == key[0] and row['pipeline_key'] != 'Дилеры',
                'Unsafe target pipeline binding')
        require(isinstance(row['semantic'], str) and row['semantic'] in STAGES,
                'Invalid target semantic')
        sid = ident(row['stage_id'])
        revision(row['stage_revision'])
        pr = revision(row['pipeline_revision'])
        require(sid not in stage_ids, 'Ambiguous stage binding')
        require(pipeline_revisions.setdefault(row['pipeline_key'], pr) == pr,
                'Inconsistent pipeline revision')
        boolean(row['pipeline_active'])
        boolean(row['stage_active'])
        if not row['pipeline_active'] or not row['stage_active'] or row['semantic'] != key[1]:
            blockers.add('STAGE_BINDING_INACTIVE_OR_MISMATCHED')
        unique_add(stages, key, row, 'stage binding')
        stage_ids.add(sid)
    if set(stages) != stage_pairs:
        blockers.add('STAGE_MAPPING_MISSING')

    entities, definitions = {}, {}
    for item in collection(manifest['custom_field_entities'], len(ENTITIES), 'field entities'):
        fields(item, ('entity', 'fence_revision', 'definitions'), 'field entity')
        entity = item['entity']
        require(isinstance(entity, str) and entity in ENTITIES, 'Unsupported field entity')
        revision(item['fence_revision'])
        unique_add(entities, entity, item, 'field entity')
        for definition in collection(item['definitions'], 100, 'field definitions'):
            fields(definition, ('id','revision','type','active','visible','required','options'),
                   'field definition')
            definition_id = ident(definition['id'])
            revision(definition['revision'])
            require(isinstance(definition['type'], str) and definition['type'] in TYPES,
                    'Unsupported field type')
            for name in ('active','visible','required'):
                boolean(definition[name])
            options = collection(definition['options'], 50, 'options')
            require(bool(options) == (definition['type'] in ('select','multiselect')),
                    'Invalid field options')
            for option in options:
                text(option, 120)
            require(len(set(options)) == len(options), 'Duplicate field option')
            unique_add(definitions, definition_id, (entity, definition), 'field definition id')
    if set(entities) != set(ENTITIES):
        blockers.add('FIELD_MANIFEST_INCOMPLETE')

    values = {}
    for item in collection(manifest['custom_values'], MAX_ROWS, 'custom values'):
        fields(item, ('entity','record_ref','definition_id','definition_revision',
                      'value_revision','value'), 'field value')
        entity, key = item['entity'], ref(item['record_ref'])
        require(isinstance(entity, str) and (entity, key) in record_keys,
                'Field value for unknown or excluded record')
        definition_id = ident(item['definition_id'])
        require(definition_id in definitions, 'Unknown custom definition')
        target_entity, definition = definitions[definition_id]
        require(target_entity == entity and definition['active'] and definition['visible'],
                'Inactive, hidden or wrong-entity definition')
        require(revision(item['definition_revision']) == definition['revision']
                and item['value_revision'] == '0', 'Stale or noncreation field revision')
        if not validate_value(definition, item['value']):
            blockers.add('CUSTOM_FIELD_VALUE_INVALID')
        unique_add(values, (entity, key, definition_id), item, 'field value')

    required = [(e, i) for i, (e, d) in definitions.items()
                if d['active'] and d['visible'] and d['required']]
    missing_count = sum(1 for entity, key in record_keys for e, i in required
                        if e == entity and ((entity,key,i) not in values
                        or values[(entity,key,i)]['value'] is None))
    if missing_count:
        blockers.add('REQUIRED_FIELD_VALUES_MISSING')

    # Existing domain create cannot produce closed historical deals directly.
    # Never silently import the open subset or bypass the terminal-stage guard.
    terminal_count = sum(d['stage'] in TERMINAL for d in deals)
    if terminal_count:
        blockers.add('TERMINAL_DEAL_IMPORT_UNSUPPORTED')
    # Domain create normally creates a next-action task. Reconcile explicitly
    # instead of inventing or duplicating a source task at a future apply.
    action_tasks = {}
    for t in tasks:
        if t['deal_ref'] is not None and t['status'] in ('Открыта','В работе'):
            key = (t['deal_ref'],t['title'],t['due'],t['owner_ref'])
            action_tasks[key] = action_tasks.get(key, 0) + 1
    reconcile_count = sum(action_tasks.get((d['ref'],d['next_action'],d['next_due'],
                                             d['owner_ref']),0) != 1
                          for d in deals if d['stage'] not in TERMINAL)
    if reconcile_count:
        blockers.add('NEXT_ACTION_TASK_RECONCILIATION_REQUIRED')

    # Deterministic identity binds the graph and every explicit fixture value,
    # including revisions. It is not a trusted DB snapshot or authorization.
    payload = {
        'schema':'client-graph-fixture-binding-v1', 'graph_sha256':base['plan_sha256'],
        'owners':[owners[k] for k in sorted(owners)],
        'stages':[stages[k] for k in sorted(stages)],
        'custom_field_entities':[
            {**entities[e], 'definitions':sorted(entities[e]['definitions'],key=lambda x:x['id'])}
            for e in sorted(entities)],
        'custom_values':[values[k] for k in sorted(values)]
    }
    digest = hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,
                                     separators=(',',':'),allow_nan=False).encode('utf-8')).hexdigest()
    return {
        **base, 'binding_plan_sha256':digest, 'fixture_manifest_shape_valid':True,
        'fixture_bindings_complete':not blockers, 'manifest_source_verified':False,
        'fixture_owner_bindings':len(owners), 'fixture_stage_bindings':len(stages),
        'fixture_field_entities':len(entities), 'fixture_definitions':len(definitions),
        'fixture_values':len(values), 'missing_required_values':missing_count,
        'next_action_reconciliation_count':reconcile_count,
        'blocker_codes':sorted(blockers),
        'apply_supported':False, 'rollback_supported':False, 'safe_to_import':False,
        'database_writes':0, 'note':'Fixture bindings only; no runtime owner, pipeline, field or source verification; no apply or rollback.'
    }


def read_fixture(path):
    with Path(path).open('rb') as f:
        raw = f.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, 'Input too large')
    return json.loads(raw.decode('utf-8'),object_pairs_hook=unique_pairs,
                      parse_float=reject_number,parse_constant=reject_number,
                      parse_int=bounded_int), hashlib.sha256(raw).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('graph', type=Path)
    parser.add_argument('manifest', type=Path)
    args = parser.parse_args(argv)
    try:
        data, graph_hash = read_fixture(args.graph)
        manifest, manifest_hash = read_fixture(args.manifest)
        report = prepare(data, manifest)
        print(json.dumps({**report, 'graph_input_sha256':graph_hash,
                          'manifest_input_sha256':manifest_hash},ensure_ascii=False,indent=2))
        return 0 if report['fixture_bindings_complete'] else 2
    except (OSError,ValueError,TypeError,RecursionError,UnicodeError) as error:
        print('BLOCKED: '+(str(error) if isinstance(error,PlanError) else 'Invalid input'),
              file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
