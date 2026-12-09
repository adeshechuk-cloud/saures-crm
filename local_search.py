"""Bounded, literal global search for the synthetic local CRM.
The search scope is deliberately narrower than some legacy Alpha routes.
"""
import re

LIMIT = 10
# Only fixed SQL expressions; query and owner are always bound parameters.
SOURCES = (
    ('clients', 'Клиенты', 'clients x', 'x.name', 'x.city', 'x.status', 'x.merged_into IS NULL', 'x.owner_id', ('x.name','x.city','x.inn')),
    ('leads', 'Лиды', 'leads x JOIN clients c ON c.id=x.client_id', 'x.title', 'c.name', 'x.status', 'c.merged_into IS NULL', 'x.owner_id', ('x.title','c.name')),
    ('deals', 'Сделки', 'deals x JOIN clients c ON c.id=x.client_id', 'x.title', 'c.name', 'x.stage', 'c.merged_into IS NULL', 'x.owner_id', ('x.title','c.name')),
    ('orders', 'Заказы', 'orders x JOIN clients c ON c.id=x.client_id', "'Заказ №'||x.id", 'c.name', 'x.status', 'c.merged_into IS NULL', 'x.owner_id', ('c.name','x.external_id')),
    ('tasks', 'Задачи', 'tasks x LEFT JOIN clients c ON c.id=x.client_id', 'x.title', "coalesce(c.name,'')", 'x.status', 'c.merged_into IS NULL', 'x.owner_id', ('x.title','c.name')),
    ('products', 'Каталог', 'products x', 'x.name', 'x.sku', "CASE WHEN x.active=1 THEN 'Активен' ELSE 'Отключён' END", '1=1', None, ('x.name','x.sku','x.category')),
    ('devices', 'Оборудование', 'service_devices x JOIN clients c ON c.id=x.client_id', 'x.model', 'x.serial', 'c.name', 'c.merged_into IS NULL', 'c.owner_id', ('x.model','x.serial','c.name')),
    ('tickets', 'Техподдержка', 'service_tickets x JOIN clients c ON c.id=x.client_id', 'x.title', 'c.name', 'x.status', 'c.merged_into IS NULL', 'x.owner_id', ('x.title','c.name')),
)

def search(c,user,q):
    if not isinstance(q,str) or not 1<=len(q.strip())<=120 or any(ord(x)<32 for x in q):
        raise ValueError('Введите от 1 до 120 символов без управляющих символов')
    q=q.strip().casefold()
    c.create_function('saures_fold',1,lambda v: str(v or '').casefold(),deterministic=True)
    groups=[]
    for key,label,source,title,subtitle,status,where,owner,columns in SOURCES:
        if user['role']=='viewer' and key not in ('clients','products'): continue
        args=[]
        if user['role']=='manager' and owner:
            where+=f' AND {owner}=?';args.append(user['id'])
        match=re.fullmatch(r'(?:#|№)\s*([0-9]{1,15})',q)
        if match:
            terms='x.id=?';args.append(int(match[1]))
        else:
            if len(q)<2:continue
            terms=' OR '.join(f'instr(saures_fold({col}),?)>0' for col in columns);args.extend([q]*len(columns))
        sql=f'SELECT x.id,{title} AS title,{subtitle} AS subtitle,{status} AS status FROM {source} WHERE {where} AND ({terms}) ORDER BY x.id DESC LIMIT ?'
        rows=[dict(r) for r in c.execute(sql,(*args,LIMIT+1))]
        if rows:groups.append({'kind':key,'label':label,'items':rows[:LIMIT],'more':len(rows)>LIMIT})
    return {'query':q,'groups':groups,'limit_per_group':LIMIT}
