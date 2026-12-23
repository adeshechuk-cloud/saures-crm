"""Independent offline QA for Frappe adaptation; no Frappe runtime or transport."""
import ast
from copy import deepcopy
from pathlib import Path
import hashlib, json, sys

E=Path(__file__).resolve().parent
ROOT=E.parents[1]/'SAURES-CRM-frappe'
APP=ROOT/'app/saures_crm'
sys.path.insert(0,str(APP))
from saures_crm.catalog_import.parser import parse_catalog, CatalogValidationError, XML_SOURCE
from saures_crm.catalog_import.planner import build_plan, FIELDS, PRICE_AT, SOURCE_ID, SOURCE
from saures_crm.counterparty.validation import counterparty_data, intent_hash, FIELDS as CP_FIELDS

def must_fail(f,error=ValueError):
    try:f()
    except error:return
    raise AssertionError('Expected validation rejection')

def feed(price='50.25',id1='501',id2='502'):
    def offer(ident,rate,name):return f'<offer id="{ident}"><name>{name}</name><price>{rate}</price><currencyId>RUR</currencyId><categoryId>1</categoryId></offer>'
    return ('<?xml version="1.0" encoding="utf-8"?><!DOCTYPE yml_catalog SYSTEM "shops.dtd"><yml_catalog date="2026-12-22T13:00:00+03:00"><shop><name>SAURES</name><company>SAURES</company><url>https://www.saures.ru</url><platform>QA</platform><version>2.2.0</version><currencies><currency id="RUR" rate="1"/></currencies><categories><category id="1">QA category</category></categories><offers>'+offer(id1,price,'Synthetic QA one')+offer(id2,'0.00','Synthetic QA two')+'</offers></shop></yml_catalog>').encode()

def parse(data):return parse_catalog(data,XML_SOURCE)
base=feed()
for bad in ('NaN','Infinity','-0.01','1e2','1,25','0.001','01.10','10000000000.00'):
    must_fail(lambda:parse(feed(bad)),CatalogValidationError)
for bad in (feed(id1='0'),feed(id2='0502'),feed(id2='501'),
            base.replace(b'<!DOCTYPE yml_catalog SYSTEM "shops.dtd">',b'<!DOCTYPE yml_catalog [<!ENTITY z "synthetic">]>'),
            base.replace(b'<!DOCTYPE yml_catalog SYSTEM "shops.dtd">',b'<!DOCTYPE yml_catalog SYSTEM "https://example.invalid/qa">'),
            base.replace(b'Synthetic QA one',b'&unknown;'),
            base.replace(b'<category id="1">QA category</category>',b'<category id="1">QA category</category><category id="1">Duplicate</category>')):
    must_fail(lambda:parse(bad),CatalogValidationError)
c=parse(base)
assert [o.product_code for o in c.offers]==['SAURES:501','SAURES:502']
assert all(o.vendor_code=='' and o.currency=='RUB' for o in c.offers)
p=build_plan(c,{},'qa')
assert p.preview_sha256==build_plan(c,{},'qa').preview_sha256
assert all(ch.fields['disabled']==1 and 'standard_rate' not in ch.fields for ch in p.changes)
assert not p.public()['source_verified_by_importer']
def rows(plan):
    found={}
    for ch in plan.changes:
        r=dict.fromkeys(FIELDS,None);r.update(name=ch.offer.product_code,modified='synthetic-rev',standard_rate=0)
        r.update(ch.fields)
        if ch.write_price:r[PRICE_AT]='synthetic-time'
        found[ch.offer.product_code]=r
    return found
existing=rows(p);snapshot=deepcopy(existing)
same=build_plan(c,existing,'qa')
assert same.public()['counts']=={'create':0,'update':0,'unchanged':2} and snapshot==existing
assert same.preview_sha256!=p.preview_sha256
must_fail(lambda:build_plan(c,existing,'qa','0'*64),CatalogValidationError)
confirmed=build_plan(c,existing,'qa',c.sha256)
assert all(ch.write_price for ch in confirmed.changes)
new=rows(confirmed)
# Reconstruct unchanged persisted values, as a real apply would.
for ch in confirmed.changes:new[ch.offer.product_code]={**existing[ch.offer.product_code],**new[ch.offer.product_code],**ch.fields,PRICE_AT:'synthetic-time',SOURCE_ID:ch.offer.offer_id,SOURCE:c.source,'product_code':ch.offer.product_code,'product_name':ch.offer.name}
for ch in confirmed.changes:
    row=new[ch.offer.product_code]
    for k,v in existing[ch.offer.product_code].items():
        if row.get(k) is None:row[k]=v
assert build_plan(c,new,'qa',c.sha256).public()['counts']['unchanged']==2
changed=deepcopy(existing);changed['SAURES:501']['modified']='later'
assert build_plan(c,changed,'qa').preview_sha256!=same.preview_sha256
for bad in ('NaN','Infinity','malformed'):
    changed=deepcopy(existing);changed['SAURES:501']['standard_rate']=bad
    must_fail(lambda:build_plan(c,changed,'qa'),CatalogValidationError)

cp={k:'' for k in CP_FIELDS};cp.update(display_name='Synthetic QA',kind='Организация',legal_name='Synthetic legal',inn='0123456789',kpp='012345678',ogrn='0123456789012')
assert counterparty_data(cp)['inn']=='0123456789'
for patch in ({'kind':'Other'},{'legal_name':''},{'inn':'0123'},{'kpp':'123'},{'ogrn':'12'},{'email':'bad'},{'phone':'abc'},{'display_name':'<img>'},{'native_contact':'foreign'}):
    must_fail(lambda:counterparty_data({**cp,**patch}))
physical={**cp,'kind':'Физлицо','legal_name':'','inn':'012345678901','kpp':'','ogrn':''}
assert counterparty_data(physical)['inn']=='012345678901'
must_fail(lambda:counterparty_data({**physical,'kpp':'012345678'}))
a=('L1','CP1','U1','S1',None,None);h=intent_hash(*a)
assert intent_hash(*a)==h
for i in range(len(a)):
    b=list(a);b[i]='different';assert intent_hash(*b)!=h

paths=sorted([*APP.rglob('*.py'),*ROOT.joinpath('infra').glob('*.py')])
for pth in paths:ast.parse(pth.read_text(encoding='utf-8'),filename=str(pth))
doctypes=sorted(APP.rglob('*.json'))
for pth in doctypes:
    j=json.loads(pth.read_text(encoding='utf-8'))
    if j.get('doctype')=='DocType':
        names=[x['fieldname'] for x in j['fields']]
        assert len(names)==len(set(names)) and set(names)==set(j['field_order'])
result={'exit':0,'catalog_parser_negative_cases':15,'catalog_plan':'deterministic, no price without digest, no mutation during planning, repeat unchanged, stale state changes digest, nonfinite persisted rate rejected','cp_validation_negative_cases':10,'cp_intent_fields_checked':6,'python_ast_files':len(paths),'json_files':len(doctypes),'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths+doctypes},'runtime':'not exercised'}
(E/'qa-pure.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
print({k:v for k,v in result.items() if k!='source_sha256'})
