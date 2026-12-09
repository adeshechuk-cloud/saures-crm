"""Demo-only dealer price agreements. Integer RUB kopecks, no implicit fallback."""
import re


def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS local_price_columns(
      product_id INTEGER PRIMARY KEY REFERENCES products(id),
      col1 INTEGER CHECK(col1>=0), col2 INTEGER CHECK(col2>=0), col3 INTEGER CHECK(col3>=0),
      revision INTEGER NOT NULL CHECK(revision>0));
    CREATE TABLE IF NOT EXISTS local_dealer_terms(
      client_id INTEGER PRIMARY KEY REFERENCES clients(id),
      column_no INTEGER NOT NULL CHECK(column_no BETWEEN 0 AND 3),
      revision INTEGER NOT NULL CHECK(revision>0));
    CREATE TABLE IF NOT EXISTS local_dealer_prices(
      client_id INTEGER NOT NULL REFERENCES clients(id), product_id INTEGER NOT NULL REFERENCES products(id),
      price INTEGER CHECK(price>=0), revision INTEGER NOT NULL CHECK(revision>0),
      PRIMARY KEY(client_id,product_id));
    ''')


def demo(c,core):
    core.require(core.row(c,'SELECT value FROM meta WHERE key="mode"')['value']=='demo',403,'Только демонстрационная база')


def profile(c,cid,core):
    return core.row(c,'SELECT * FROM local_dealer_terms WHERE client_id=?',(cid,)) or dict(client_id=cid,column_no=0,revision=0)


def columns(c,pid,core):
    return core.row(c,'SELECT * FROM local_price_columns WHERE product_id=?',(pid,)) or dict(product_id=pid,col1=None,col2=None,col3=None,revision=0)


def active_dealer(c,cid,core):
    return bool(core.row(c,'SELECT 1 FROM dealers d JOIN clients cl ON cl.id=d.client_id WHERE d.client_id=? AND d.status="Активный" AND cl.merged_into IS NULL',(cid,)))


def effective(c,cid,pr,core,terms=None):
    terms=terms or profile(c,cid,core)
    if not terms['column_no'] or not pr['active']:return None
    ov=core.row(c,'SELECT * FROM local_dealer_prices WHERE client_id=? AND product_id=?',(cid,pr['id']))
    if ov and ov['price'] is not None:price,source=ov['price'],'individual'
    else:price,source=columns(c,pr['id'],core)['col'+str(terms['column_no'])],'column'
    # Catalog changes can invalidate the agreed price; never silently replace it.
    if price is None or price>pr['retail']:return None
    return dict(product_id=pr['id'],price=price,source=source,column_no=terms['column_no'])


def quote_price(c,cid,pr,item,core):
    demo(c,core); R=core.require
    R(active_dealer(c,cid,core),409,'Для клиента нет активного дилерского профиля')
    x=effective(c,cid,pr,core)
    R(x,409,'Не настроена действующая договорная цена')
    R(type(item.get('expected_unit_price')) is int and item['expected_unit_price']==x['price'],409,'Цена изменилась. Откройте редактор КП заново')
    R(item.get('discount_bp',0)==0,400,'Дополнительная скидка к договорной цене запрещена')
    return x['price']


def dispatch(h,c,u,path,method,p,core):
    m=re.fullmatch(r'/api/v1/local-pricing/(products|clients)/(\d+)(?:/overrides/(\d+))?',path)
    if not m:return False
    R=core.require;demo(c,core);R(u['role'] in ('admin','manager'),403,'Недостаточно прав');R(method in ('GET','POST'),405,'Метод не поддерживается')
    if method=='POST' or m[1]=='products' or m[3]:R(u['role']=='admin',403,'Только администратор')
    d=h.body() if method=='POST' else None
    c.execute('BEGIN IMMEDIATE' if method=='POST' else 'BEGIN')
    ident=int(m[2]);R(0<ident<=2**63-1,400,'Некорректный ID')
    def product(pid):
        R(0<pid<=2**63-1,400,'Некорректный ID');pr=core.row(c,'SELECT * FROM products WHERE id=?',(pid,));R(pr,404,'Товар не найден');return pr
    def reply(x):c.commit();h.send(200,x);return True
    def verify(old,keys):
        R(isinstance(d,dict) and set(d)==set(keys)|{'revision'},400,'Некорректные поля');R(type(d['revision']) is int and d['revision']==old['revision'],409,'Настройки изменились, обновите карточку')
    def price(v,pr):
        R(v is None or (type(v) is int and 0<=v<=pr['retail']),400,'Цена должна быть от нуля до розничной включительно');return v
    if m[1]=='products':
        R(not m[3],404,'Маршрут не найден');pr=product(ident);old=columns(c,ident,core)
        if method=='GET':return reply(old)
        verify(old,['col1','col2','col3']);vals=[price(d[k],pr) for k in ('col1','col2','col3')]
        c.execute('INSERT INTO local_price_columns VALUES(?,?,?,?,?) ON CONFLICT(product_id) DO UPDATE SET col1=excluded.col1,col2=excluded.col2,col3=excluded.col3,revision=excluded.revision',(ident,*vals,old['revision']+1))
        core.audit(c,u['id'],'price_columns','products',ident,{'before':old,'after':columns(c,ident,core)})
        return reply(columns(c,ident,core))
    core.accessible_client(c,u,ident);old=profile(c,ident,core);active=active_dealer(c,ident,core)
    if m[3]:
        pid=int(m[3]);pr=product(pid);ov=core.row(c,'SELECT * FROM local_dealer_prices WHERE client_id=? AND product_id=?',(ident,pid)) or dict(client_id=ident,product_id=pid,price=None,revision=0)
        if method=='GET':return reply(ov)
        verify(ov,['price']);v=price(d['price'],pr);R(v is None or active,409,'Нужен активный дилер')
        c.execute('INSERT INTO local_dealer_prices VALUES(?,?,?,?) ON CONFLICT(client_id,product_id) DO UPDATE SET price=excluded.price,revision=excluded.revision',(ident,pid,v,ov['revision']+1))
        core.audit(c,u['id'],'individual_price','clients',ident,{'product_id':pid,'before':ov['price'],'after':v,'revision':ov['revision']+1})
        return reply(core.row(c,'SELECT * FROM local_dealer_prices WHERE client_id=? AND product_id=?',(ident,pid)))
    if method=='POST':
        verify(old,['column_no']);n=d['column_no'];R(type(n) is int and 0<=n<=3,400,'Некорректная колонка');R(n==0 or active,409,'Нужен активный дилер')
        c.execute('INSERT INTO local_dealer_terms VALUES(?,?,?) ON CONFLICT(client_id) DO UPDATE SET column_no=excluded.column_no,revision=excluded.revision',(ident,n,old['revision']+1));core.audit(c,u['id'],'dealer_terms','clients',ident,{'before':old,'after':profile(c,ident,core)});old=profile(c,ident,core)
    prices=[]
    if active and old['column_no']:
        for pr in core.rows(c,'SELECT * FROM products WHERE active=1 ORDER BY id'):
            x=effective(c,ident,pr,core,old)
            if x:prices.append(x)
    return reply(dict(profile=old,active_dealer=active,prices=prices))
