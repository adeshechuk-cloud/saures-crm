"""Read-only normalized rehearsal for a future 1C/Bitrix migration.
Accepts synthetic DEMO identifiers only. No database or network access.
"""
import argparse, hashlib, json, re, sys
from pathlib import Path

MAX_BYTES=16*1024*1024
REF=re.compile(r'DEMO-[A-Za-z0-9_-]{1,80}\Z')
MAX_MONEY=10**13
class PlanError(ValueError): pass

def require(value, message):
    if not value: raise PlanError(message)
def fields(value, expected, label):
    require(isinstance(value,dict) and set(value)==set(expected),f'{label}: invalid fields')
    return value
def ref(v):
    require(isinstance(v,str) and REF.fullmatch(v),'Synthetic DEMO reference required')
    return v
def amount(v,minimum=0,maximum=MAX_MONEY):
    require(type(v) is int and minimum<=v<=maximum,'Integer value outside permitted bounds')
    return v
def rows(v,label):
    require(isinstance(v,list) and len(v)<=100000,f'{label}: expected bounded list')
    return v
def index(items,keys,label):
    seen={}
    for i,r in enumerate(rows(items,label),1):
        fields(r,keys,f'{label} row {i}');k=ref(r['ref']);require(k not in seen,f'{label}: duplicate ref at row {i}');seen[k]=r
    return seen

def plan(data):
    fields(data,['mode','clients','products','orders'],'root');require(data['mode']=='synthetic-demo','Synthetic rehearsal only')
    clients=index(data['clients'],['ref'],'clients');products=index(data['products'],['ref'],'products');orders=index(data['orders'],['ref','source','client_ref','bitrix_ref','unf_ref','delivery_kopecks','total_kopecks','items'],'orders')
    bitrix=set();unf=set();pending=0;total=0;positions=0
    for n,r in enumerate(orders.values(),1):
        require(ref(r['client_ref']) in clients,f'orders row {n}: unknown client')
        require(r['source'] in ('bitrix','crm','unf'),f'orders row {n}: invalid source')
        b,u=r['bitrix_ref'],r['unf_ref']
        if r['source']=='bitrix':require(b is not None,f'orders row {n}: missing Bitrix reference')
        else:require(b is None,f'orders row {n}: Bitrix order must be represented once, with Bitrix as source')
        if r['source']=='unf':require(u is not None,f'orders row {n}: missing UNF reference')
        if b is not None:require(ref(b) not in bitrix,f'orders row {n}: duplicate Bitrix order');bitrix.add(b)
        if u is not None:require(ref(u) not in unf,f'orders row {n}: duplicate UNF document');unf.add(u)
        if r['source']=='bitrix' and u is None:pending+=1
        itemrows=rows(r['items'],'items');require(1<=len(itemrows)<=500,f'orders row {n}: invalid item count');subtotal=0
        for item in itemrows:
            fields(item,['product_ref','quantity','unit_kopecks','discount_bp','line_kopecks'],'item')
            require(ref(item['product_ref']) in products,f'orders row {n}: unknown product')
            qty=amount(item['quantity'],1,100000);price=amount(item['unit_kopecks']);discount=amount(item['discount_bp'],0,10000)
            line=(price*qty*(10000-discount)+5000)//10000;require(line==amount(item['line_kopecks']),f'orders row {n}: line total mismatch');subtotal+=line
        require(subtotal+amount(r['delivery_kopecks'])==amount(r['total_kopecks']),f'orders row {n}: order total mismatch')
        total+=r['total_kopecks'];positions+=len(itemrows)
    return {'mode':'synthetic-demo','clients':len(clients),'products':len(products),'orders':len(orders),'positions':positions,'bitrix_refs':len(bitrix),'unf_refs':len(unf),'bitrix_awaiting_unf_mapping':pending,'total_kopecks':str(total),'safe_to_import':False,'database_writes':0,'note':'Structural rehearsal only; no actual import or provider verification.'}

def unique_pairs(pairs):
    out={}
    for k,v in pairs:
        require(k not in out,'Duplicate JSON key');out[k]=v
    return out

def plan_file(path):
    with Path(path).open('rb') as f:raw=f.read(MAX_BYTES+1)
    require(len(raw)<=MAX_BYTES,'Input too large')
    data=json.loads(raw.decode('utf-8'),object_pairs_hook=unique_pairs,parse_constant=lambda _:(_ for _ in ()).throw(PlanError('Non-finite number')))
    return {**plan(data),'input_sha256':hashlib.sha256(raw).hexdigest()}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('input',type=Path);a=p.parse_args()
    try:print(json.dumps(plan_file(a.input),ensure_ascii=False,indent=2));return 0
    except (OSError,ValueError,TypeError,RecursionError) as e:print('BLOCKED: '+(str(e) if isinstance(e,PlanError) else 'Invalid input'),file=sys.stderr);return 1
if __name__=='__main__':sys.exit(main())
