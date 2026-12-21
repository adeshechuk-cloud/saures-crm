"""Read-only normalized client/deal/task rehearsal; synthetic references only.

No database, network, real source connector, or apply path. Output counts and
digests only; runtime custom fields, actual owner and pipeline IDs unverified.
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

from plan_import import PlanError, require, fields, ref, index, unique_pairs

MAX_BYTES = 4 * 1024 * 1024
MAX_ROWS = 10000
MAX_MONEY = 10**13
CLIENT_KINDS = ('Физлицо', 'Организация', 'ИП')
CLIENT_STATUS = ('Потенциальный', 'Активный', 'Неактивный', 'Приостановлен')
TASK_STATUS = ('Открыта', 'В работе', 'Выполнена', 'Отменена')
PIPELINES = ('Розница', 'B2B', 'Дилеры', 'ЖКХ', 'Проекты', 'Экспорт')
STAGES = ('Выявление потребностей', 'Подбор оборудования', 'КП отправлено', 'Переговоры', 'Счёт выставлен', 'Успешна', 'Проиграна', 'Отложена')
TERMINAL = ('Успешна', 'Проиграна')
# Only deliberately synthetic labels, not arbitrary supplied personal details.
SYNTHETIC_TEXT = re.compile(r'DEMO-[A-Za-z0-9_. -]+\Z')
MONEY = re.compile(r'(0|[1-9][0-9]{0,13})\Z')
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}\Z')
ROOT_FIELDS = ('mode', 'source', 'owners', 'clients', 'deals', 'tasks')
CLIENT_FIELDS = ('ref','owner_ref','kind','name','city','status','is_dealer')
DEAL_FIELDS = ('ref','client_ref','owner_ref','title','pipeline','stage','need','amount_kopecks','probability','next_action','next_due','reason')
TASK_FIELDS = ('ref','owner_ref','client_ref','deal_ref','title','due','status','notes')


def text(v, limit, required=True):
    require(isinstance(v, str) and len(v) <= limit and v == v.strip(), 'Invalid synthetic text')
    require((v == '' and not required) or SYNTHETIC_TEXT.fullmatch(v), 'Synthetic DEMO text required')


def choice(v, options):
    require(isinstance(v, str) and v in options, 'Unsupported normalized enum')


def money(v):
    require(isinstance(v, str) and MONEY.fullmatch(v) and int(v) <= MAX_MONEY, 'Invalid exact kopecks string')


def day(v, required=False):
    if not required and v == '':
        return
    require(isinstance(v, str) and DATE.fullmatch(v), 'Invalid normalized date')
    try:
        require(date.fromisoformat(v).isoformat() == v, 'Invalid normalized date')
    except ValueError:
        raise PlanError('Invalid normalized date') from None


def mapped(value, collection, label):
    key = ref(value)
    require(key in collection, 'Unknown ' + label + ' reference')
    return collection[key]


def canonical_digest(data, groups):
    # Source plus typed reference identity; row order is not data identity.
    canonical = {'schema': 'client-graph-v1', 'mode': data['mode'], 'source': data['source']}
    for label, records in groups.items():
        canonical[label] = [records[k] for k in sorted(records)]
    return hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def plan(data):
    fields(data, ROOT_FIELDS, 'root')
    require(data['mode'] == 'synthetic-demo', 'Synthetic rehearsal only')
    choice(data['source'], ('bitrix', 'crm'))  # declared source, not a verified connector
    groups = {'owners': ('ref',), 'clients': CLIENT_FIELDS, 'deals': DEAL_FIELDS, 'tasks': TASK_FIELDS}
    require(all(isinstance(data[k], list) and len(data[k]) <= MAX_ROWS for k in groups), 'Graph row limit exceeded')
    require(sum(len(data[k]) for k in groups) <= MAX_ROWS, 'Graph row limit exceeded')
    records = {k: index(data[k], keys, k) for k, keys in groups.items()}
    owners, clients, deals, tasks = (records[k] for k in groups)

    excluded_clients = set()
    for key, c in clients.items():
        mapped(c['owner_ref'], owners, 'owner')
        choice(c['kind'], CLIENT_KINDS)
        text(c['name'], 250)
        text(c['city'], 250, False)
        choice(c['status'], CLIENT_STATUS)
        require(type(c['is_dealer']) is bool, 'Explicit dealer classification required')
        if c['is_dealer']:
            excluded_clients.add(key)

    excluded_deals = set()
    terminal_deals = 0
    for key, d in deals.items():
        c = mapped(d['client_ref'], clients, 'client')
        mapped(d['owner_ref'], owners, 'owner')
        require(d['owner_ref'] == c['owner_ref'], 'Cross-owner deal blocked')
        text(d['title'], 250)
        choice(d['pipeline'], PIPELINES)
        choice(d['stage'], STAGES)
        text(d['need'], 5000, False)
        money(d['amount_kopecks'])
        probability = d['probability']
        require(type(probability) is int and 0 <= probability <= 100, 'Invalid normalized probability')
        terminal = d['stage'] in TERMINAL
        text(d['next_action'], 250, not terminal)
        day(d['next_due'], not terminal)
        text(d['reason'], 1000, d['stage'] == 'Проиграна')
        require((d['stage'] != 'Успешна' or probability == 100) and (d['stage'] != 'Проиграна' or probability == 0), 'Terminal probability mismatch')
        if d['client_ref'] in excluded_clients or d['pipeline'] == 'Дилеры':
            excluded_deals.add(key)
        elif terminal:
            terminal_deals += 1

    excluded_tasks = set()
    linked_tasks = 0
    for key, t in tasks.items():
        mapped(t['owner_ref'], owners, 'owner')
        c = None if t['client_ref'] is None else mapped(t['client_ref'], clients, 'client')
        d = None if t['deal_ref'] is None else mapped(t['deal_ref'], deals, 'deal')
        if c is not None:
            require(t['owner_ref'] == c['owner_ref'], 'Cross-owner task blocked')
        if d is not None:
            require(c is not None and t['client_ref'] == d['client_ref'] and t['owner_ref'] == d['owner_ref'], 'Task/deal relation mismatch')
        text(t['title'], 250)
        day(t['due'])
        choice(t['status'], TASK_STATUS)
        text(t['notes'], 2000, False)
        if t['client_ref'] in excluded_clients or t['deal_ref'] in excluded_deals:
            excluded_tasks.add(key)
        elif d is not None:
            linked_tasks += 1

    return {
        'mode': 'synthetic-demo', 'source': data['source'], 'source_verified': False,
        'input_counts': {k: len(v) for k, v in records.items()},
        'nondealer_candidate_counts': {'clients': len(clients)-len(excluded_clients), 'deals': len(deals)-len(excluded_deals), 'tasks': len(tasks)-len(excluded_tasks)},
        'excluded_dealer_counts': {'clients': len(excluded_clients), 'deals': len(excluded_deals), 'tasks': len(excluded_tasks)},
        'nondealer_terminal_deals': terminal_deals, 'nondealer_linked_tasks': linked_tasks,
        'plan_sha256': canonical_digest(data, records),
        'base_schema_valid': True, 'runtime_required_fields_verified': False,
        'pipeline_stage_ids_verified': False, 'actual_owner_mappings_verified': False,
        'safe_to_import': False, 'database_writes': 0,
        'note': 'Structural synthetic rehearsal only; no real source, runtime mapping, custom-field or apply verification.'
    }


def reject_number(_):
    raise PlanError('Non-integer JSON number')


def bounded_int(value):
    require(len(value) <= 19, 'JSON integer too long')
    return int(value)


def plan_file(path):
    with Path(path).open('rb') as f:
        raw = f.read(MAX_BYTES + 1)
    require(len(raw) <= MAX_BYTES, 'Input too large')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_pairs,
                      parse_float=reject_number, parse_constant=reject_number, parse_int=bounded_int)
    return {**plan(data), 'input_sha256': hashlib.sha256(raw).hexdigest()}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', type=Path)
    a = p.parse_args(argv)
    try:
        print(json.dumps(plan_file(a.input), ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, RecursionError, UnicodeError) as e:
        # Never include paths or payload excerpts from OS/JSON error messages.
        print('BLOCKED: '+(str(e) if isinstance(e, PlanError) else 'Invalid input'), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
