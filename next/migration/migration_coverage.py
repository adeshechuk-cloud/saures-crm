"""Inventory of data not represented by the deliberately partial demo exporter.

Read-only, no row contents, no file paths, no credentials. It is not a migration.
"""
from __future__ import annotations
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from export_demo import TABLES

# Authentication material must never be copied into the pilot. Fresh identities
# and credentials are established by the target application's bootstrap.
SECURITY_TABLES = frozenset({'sessions', 'partner_sessions', 'client_sessions',
    'employee_mfa', 'employee_recovery_codes', 'employee_mfa_recovery',
    'mfa_recovery_codes', 'employee_recovery'})
SECURITY_FIELDS = {'users': {'login', 'password'}, 'partner_users': {'login', 'password'},
    'client_accounts': {'login', 'password'}}


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def inventory(db: sqlite3.Connection) -> dict:
    """Use the caller's read-only snapshot. Count only; never export row values."""
    mode = db.execute("SELECT value FROM meta WHERE key='mode'").fetchone()
    if not mode or mode[0] != 'demo':
        raise ValueError('Only a synthetic demo database is supported')
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    result = []
    for table in tables:
        q = quote_identifier(table)
        cols = [r[1] for r in db.execute('PRAGMA table_info('+q+')')]
        count = db.execute('SELECT count(*) FROM '+q).fetchone()[0]
        exported = set(TABLES.get(table, ()))
        missing = sorted(set(cols)-exported)
        # All columns of excluded tables are metadata, not record contents.
        disposition = ('security_recreate' if table in SECURITY_TABLES else
                       'not_exported' if table not in TABLES else
                       'partial_columns' if missing else 'exported')
        if table in TABLES and not exported.issubset(cols):
            raise ValueError('Unexpected source schema for '+table)
        result.append({'table':table, 'rows':count, 'disposition':disposition,
                       'exported_columns':sorted(exported), 'excluded_columns':missing,
                       'row_filter':"key='mode'" if table=='meta' else None,
                       'security_fields_to_recreate':sorted(SECURITY_FIELDS.get(table,set()) & set(cols))})
    missing_tables = sorted(set(TABLES)-set(tables))
    if missing_tables:
        raise ValueError('Missing source tables: '+', '.join(missing_tables))
    # Even an empty omitted business table indicates an incomplete schema mapping.
    return {'mode':'demo', 'source_table_count':len(result), 'exporter_table_count':len(TABLES),
            'unmapped_table_count':sum(r['disposition']=='not_exported' for r in result),
            'partial_table_count':sum(r['disposition']=='partial_columns' for r in result),
            'unmapped_tables_with_rows':[{'table':r['table'],'rows':r['rows']} for r in result if r['disposition']=='not_exported' and r['rows']],
            'tables':result,
            'production_migration_allowed':False,
            'note':'Synthetic inventory; credentials, historical data, unrepresented columns and tables require explicit mapping and acceptance. No records exported by this command.'}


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
