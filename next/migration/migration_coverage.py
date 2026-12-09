"""Inventory of the combined base and profile demo migration mappings.

Read-only, no row contents, no file paths, no credentials. It is not a migration.
"""
from __future__ import annotations
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from export_demo import source_columns

# Authentication material must never be copied into the pilot. Fresh identities
# and credentials are established by the target application's bootstrap.
SECURITY_TABLES = frozenset({'sessions', 'partner_sessions', 'client_sessions',
    'employee_mfa', 'employee_recovery_codes', 'employee_mfa_recovery',
    'mfa_recovery_codes', 'employee_recovery'})
SECURITY_FIELDS = {'users': {'login', 'password'}, 'partner_users': {'login', 'password'},
    'client_accounts': {'login', 'password'}}
# export_profiles.py runs after export_demo.py and core.sql.
PROFILE_COLUMNS = {'contacts': {'id', 'client_id', 'name', 'position', 'phone', 'email', 'notes', 'created', 'updated'}}
PROFILE_CONDITIONAL_COLUMNS = {'clients': {'inn', 'kpp', 'updated'}}
PROFILE_ROW_FILTER = "kind IN ('Организация','ИП') AND (inn<>'' OR kpp<>'')"



def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def inventory(db: sqlite3.Connection) -> dict:
    """Use the caller's read-only snapshot. Count only; never export row values."""
    mode = db.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
    if not mode or mode[0] != 'demo':
        raise ValueError('Only a synthetic demo database is supported')
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    mapping = source_columns()
    result = []
    for table in tables:
        q = quote_identifier(table)
        cols = [r[1] for r in db.execute('PRAGMA table_info('+q+')')]
        count = db.execute('SELECT count(*) FROM '+q).fetchone()[0]
        base = mapping.get(table, set())
        profile = PROFILE_COLUMNS.get(table, set())
        conditional = PROFILE_CONDITIONAL_COLUMNS.get(table, set())
        exported = base | profile
        missing = sorted(set(cols)-exported-conditional)
        # All columns of excluded tables are metadata, not record contents.
        disposition = ('security_recreate' if table in SECURITY_TABLES else
                       'not_exported' if not (exported or conditional) else
                       'partial_columns' if missing or (conditional - base) else 'exported')
        if not (exported | conditional).issubset(cols):
            raise ValueError('Unexpected source schema for '+table)
        result.append({'table':table, 'rows':count, 'disposition':disposition,
                       'exported_columns':sorted(exported), 'excluded_columns':missing,
                       'base_exported_columns':sorted(base), 'profile_exported_columns':sorted(profile),
                       'profile_conditional_columns':sorted(conditional),
                       'profile_row_filter':PROFILE_ROW_FILTER if conditional else None,
                       'row_filter':"key='mode'" if table=='meta' else None,
                       'security_fields_to_recreate':sorted(SECURITY_FIELDS.get(table,set()) & set(cols))})
    missing_tables = sorted((set(mapping) | set(PROFILE_COLUMNS) | set(PROFILE_CONDITIONAL_COLUMNS))-set(tables))
    if missing_tables:
        raise ValueError('Missing source tables: '+', '.join(missing_tables))
    # Even an empty omitted business table indicates an incomplete schema mapping.
    return {'mode':'demo', 'source_table_count':len(result), 'exporter_table_count':len(mapping),
            'combined_mapped_table_count':len(set(mapping) | set(PROFILE_COLUMNS) | set(PROFILE_CONDITIONAL_COLUMNS)),
            'unmapped_table_count':sum(r['disposition']=='not_exported' for r in result),
            'partial_table_count':sum(r['disposition']=='partial_columns' for r in result),
            'unmapped_tables_with_rows':[{'table':r['table'],'rows':r['rows']} for r in result if r['disposition']=='not_exported' and r['rows']],
            'tables':result,
            'production_migration_allowed':False,
            'note':'Synthetic mapping inventory (base plus profile); conditional fields are not full coverage. Validation and successful import are separate gates. Credentials, historical data and omitted fields require explicit mapping and acceptance. No records exported by this command.'}


def inspect(source: Path) -> dict:
    path = Path(source).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Source database failed integrity checks')
        return inventory(db)


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source',type=Path);a=p.parse_args()
    print(json.dumps(inspect(a.source),ensure_ascii=False,indent=2))
