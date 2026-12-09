"""Synthetic SQLite -> PostgreSQL client profile rehearsal, after core.sql.
No production input, credentials, or network. Refuse invalid data, never truncate.
"""
from __future__ import annotations
import argparse, hashlib, json, os, re, sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from export_demo import literal


def text(value, limit, field, single=False, required=False):
    if not isinstance(value, str) or '\x00' in value or len(value.encode('utf-16-le')) // 2 > limit or (required and not value.strip()):
        raise ValueError(f'Invalid {field}')
    if single and re.search(r'[\x00-\x1f\x7f]', value):
        raise ValueError(f'Invalid {field}')
    return value


def stamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None: raise ValueError()
        return parsed.isoformat()
    except (ValueError, AttributeError, TypeError):
        raise ValueError('Invalid timestamp') from None


def valid_inn(s, kind):
    if not s: return True
    if not re.fullmatch(r'[0-9]+', s): return False
    def check(weights, pos): return sum(int(c)*w for c,w in zip(s,weights)) % 11 % 10 == int(s[pos])
    if kind == 'Организация': return len(s)==10 and check([2,4,10,3,5,9,4,6,8],9)
    return len(s)==12 and check([7,2,4,10,3,5,9,4,6,8],10) and check([3,7,2,4,10,3,5,9,4,6,8],11)


def plan(db):
    if db.execute("SELECT value FROM meta WHERE key='mode'").fetchone()!=('demo',): raise ValueError('Synthetic demo only')
    if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone(): raise ValueError('Source database failed integrity checks')
    clients={r[0]:r[1:] for r in db.execute('SELECT id,name,kind,inn,kpp,address,updated,merged_into FROM clients ORDER BY id')}
    contacts=[]; requisites=[]; counts=Counter()
    for cid,(name,kind,inn,kpp,address,updated,merged) in clients.items():
        if kind not in ('Организация','ИП','Физлицо'): raise ValueError('Unknown client type')
        if kind=='Физлицо': continue # not a legal entity; no guessing legal details
        if not (inn or kpp or address): continue # no new legal record for an empty source
        if not valid_inn(inn,kind) or (kpp and (kind!='Организация' or not re.fullmatch(r'[0-9]{9}',kpp))): raise ValueError(f'Invalid legal identifiers for client {cid}')
        # Source has one address, not a separately confirmed legal address. Preserve it in source; never infer legal_address.
        if not (inn or kpp): continue
        requisites.append((cid,text(name,500,'client name',True),inn,kpp,'','',stamp(updated)))
    for cid,client_id,name,position,phone,email,notes,created,updated in db.execute('SELECT id,client_id,name,position,phone,email,notes,created,updated FROM contacts ORDER BY id'):
        if client_id not in clients: raise ValueError('Missing client')
        counts[client_id]+=1
        if counts[client_id]>100: raise ValueError(f'Contact limit exceeded for client {client_id}')
        phone=text(phone,40,'phone',True); email=text(email,254,'email',True)
        if phone and (not re.fullmatch(r'\+?[0-9 ()-]{5,40}',phone) or len(re.sub(r'[^0-9]','',phone))<5): raise ValueError(f'Invalid phone for contact {cid}')
        if email and not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+',email): raise ValueError(f'Invalid email for contact {cid}')
        contacts.append((cid,client_id,text(name,250,'name',True,True),text(position,250,'position',True),phone,email,'',text(notes,2000,'notes'),stamp(created),stamp(updated)))
    return clients,contacts,requisites


def export(source, output):
    source=Path(source).resolve(strict=True); output=Path(output).resolve()
    if output.exists(): raise FileExistsError(output)
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:
        db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
        clients,contacts,requisites=plan(db)
    sql=['BEGIN;',"SET LOCAL search_path TO saures_pilot, pg_catalog;",
         'LOCK TABLE clients, pilot_client_contacts, pilot_client_requisites IN SHARE ROW EXCLUSIVE MODE;',
         "DO $$ BEGIN IF (SELECT value FROM meta WHERE key='mode') IS DISTINCT FROM 'demo' OR EXISTS(SELECT 1 FROM pilot_client_contacts) OR EXISTS(SELECT 1 FROM pilot_client_requisites) THEN RAISE EXCEPTION 'Fresh demo profile target required'; END IF; END $$;"]
    # Ensure target client IDs, names, types and merge links match the exported source exactly.
    sql.append('CREATE TEMP TABLE source_profile_clients (id bigint PRIMARY KEY,name text NOT NULL,kind text NOT NULL,merged_into bigint) ON COMMIT DROP;')
    for cid,(name,kind,inn,kpp,address,updated,merged) in clients.items():
        sql.append('INSERT INTO source_profile_clients VALUES ('+','.join(map(literal,(cid,name,kind,merged)))+');')
    sql.append("DO $$ BEGIN IF EXISTS(SELECT 1 FROM source_profile_clients s FULL JOIN clients c USING(id) WHERE s.id IS NULL OR c.id IS NULL OR s.name IS DISTINCT FROM c.name OR s.kind IS DISTINCT FROM c.kind OR s.merged_into IS DISTINCT FROM c.merged_into) THEN RAISE EXCEPTION 'Client snapshot mismatch'; END IF; END $$;")
    for row in contacts:
        sql.append('INSERT INTO pilot_client_contacts (id,client_id,name,position,phone,email,messenger,notes,created_at,updated_at) VALUES ('+','.join(map(literal,row[:-2]))+','+','.join(literal(s)+'::timestamptz' for s in row[-2:])+');')
    for row in requisites:
        sql.append('INSERT INTO pilot_client_requisites (client_id,legal_name,inn,kpp,ogrn,legal_address,updated_at) VALUES ('+','.join(map(literal,row[:-1]))+','+literal(row[-1])+'::timestamptz);')
    sql.append(f"DO $$ BEGIN IF (SELECT count(*) FROM pilot_client_contacts)<>{len(contacts)} OR (SELECT count(*) FROM pilot_client_requisites)<>{len(requisites)} THEN RAISE EXCEPTION 'Profile reconciliation failed'; END IF; END $$;")
    sql.append("SELECT setval(pg_get_serial_sequence('pilot_client_contacts','id'),COALESCE(max(id),1),max(id) IS NOT NULL) FROM pilot_client_contacts;")
    sql.append('COMMIT;');payload=('\n'.join(sql)+'\n').encode('utf-8')
    fd=os.open(output,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'wb') as f:f.write(payload)
    return {'mode':'demo','clients':len(clients),'contacts':len(contacts),'requisites':len(requisites),'source_addresses_not_mapped':sum(bool(r[4]) for r in clients.values()),'individual_identifiers_not_mapped':sum(r[1]=='Физлицо' and bool(r[2] or r[3]) for r in clients.values()),'sha256':hashlib.sha256(payload).hexdigest(),'production_migration_allowed':False}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('source');p.add_argument('output');a=p.parse_args();print(json.dumps(export(a.source,a.output),ensure_ascii=False,indent=2))
