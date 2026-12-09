"""Client domain extensions for local Alpha 0.2.0."""
import csv, io, re, json, base64, zipfile

CLIENT_EXTRA={'country':'Россия','region':'','address':'','kpp':'','website':'','source':'','messenger':''}
ALIASES={'название / фио':'name','наименование':'name','клиент':'name','дилер':'name','фио':'name','тип':'kind','город':'city','телефон':'phone','email':'email','e-mail':'email','электронная почта':'email','инн':'inn','статус':'status','описание':'notes','страна':'country','регион':'region','адрес':'address','кпп':'kpp','сайт':'website','источник':'source','мессенджер':'messenger','вид работ':'work','скидка':'discount','добавлен на сайт':'on_site','краткое описание':'dealer_notes','статус дилера':'dealer_status','добавлен на сайт saures':'on_site','скидка / колонка':'discount','вид работ sa ures':'work','контрагент':'name','организация':'name'}
COLS=['name','kind','city','phone','email','inn','status','notes',*CLIENT_EXTRA]
DEALER_COLS=['work','discount','on_site','dealer_notes','dealer_status']

def migrate(c):
    existing={r[1] for r in c.execute('PRAGMA table_info(clients)')}
    for key,default in CLIENT_EXTRA.items():
        if key not in existing:c.execute(f"ALTER TABLE clients ADD COLUMN {key} TEXT NOT NULL DEFAULT '{default}'")
    if 'merged_into' not in existing:c.execute('ALTER TABLE clients ADD COLUMN merged_into INTEGER REFERENCES clients(id)')
    c.executescript('''
    CREATE TABLE IF NOT EXISTS contacts(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),name TEXT NOT NULL,position TEXT NOT NULL DEFAULT '',phone TEXT NOT NULL DEFAULT '',email TEXT NOT NULL DEFAULT '',notes TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS interactions(id INTEGER PRIMARY KEY,client_id INTEGER NOT NULL REFERENCES clients(id),kind TEXT NOT NULL,subject TEXT NOT NULL,notes TEXT NOT NULL DEFAULT '',occurred TEXT NOT NULL,author_id INTEGER NOT NULL REFERENCES users(id),created TEXT NOT NULL,updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS client_merges(id INTEGER PRIMARY KEY,source_id INTEGER NOT NULL REFERENCES clients(id),target_id INTEGER NOT NULL REFERENCES clients(id),snapshot TEXT NOT NULL,actor_id INTEGER NOT NULL REFERENCES users(id),created TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS contacts_client ON contacts(client_id);
    CREATE INDEX IF NOT EXISTS interactions_client ON interactions(client_id,occurred);
    ''')

def dispatch(h,c,u,path,method,p,core):
    R=core.require; row=core.row; rows=core.rows; val=core.val; save=core.save; audit=core.audit; integer=core.integer; enum=core.enum
    def reply(d,status=200):c.commit();return h.send(status,d)
    def writable():R(u['role'] in ('admin','manager'),403,'Недостаточно прав')
    def admin():R(u['role']=='admin',403,'Только администратор')
    def client(cid):
        return core.accessible_client(c,u,cid)
    m=re.fullmatch(r'/api/v1/clients/(\d+)/360',path)
    if m and method=='GET':
        cid=int(m[1]);r=client(cid);scope,args=core.owner_scope(u,'owner_id')
        reply({'client':r,'contacts':rows(c,'SELECT * FROM contacts WHERE client_id=? ORDER BY id DESC',(cid,)),'interactions':rows(c,'SELECT i.*,u.name AS author FROM interactions i JOIN users u ON i.author_id=u.id WHERE client_id=? ORDER BY occurred DESC,id DESC',(cid,)),'dealer':row(c,'SELECT * FROM dealers WHERE client_id=?',(cid,)),'tasks':rows(c,'SELECT * FROM tasks WHERE client_id=? AND '+scope+' ORDER BY id DESC',(cid,*args)),'merged':rows(c,'SELECT id,name FROM clients WHERE merged_into=?',(cid,)), 'merge_history':rows(c,'SELECT source_id,target_id,snapshot,created FROM client_merges WHERE target_id=? ORDER BY id DESC',(cid,)) if u['role']=='admin' else []});return True
    m=re.fullmatch(r'/api/v1/clients/(\d+)/(contacts|interactions)(?:/(\d+))?',path)
    if m:
        cid=int(m[1]);table=m[2];eid=int(m[3]) if m[3] else None;client(cid)
        R(method in ('POST','PATCH') and bool(eid)==(method=='PATCH'),405,'Метод не поддерживается');writable();d=h.body();c.execute('BEGIN IMMEDIATE');client(cid)
        old=row(c,f'SELECT * FROM {table} WHERE id=? AND client_id=?',(eid,cid)) if eid else None;R(not eid or old,404,'Запись не найдена');x={**(old or {}),**d}
        if table=='contacts':
            name=val(x,'name');R(name,400,'Укажите имя');email=val(x,'email',254).lower();R(not email or re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email),400,'Некорректная почта');payload=dict(client_id=cid,name=name,position=val(x,'position'),phone=val(x,'phone',40),email=email,notes=val(x,'notes',5000))
        else:
            subject=val(x,'subject');R(subject,400,'Укажите тему');occurred=val(x,'occurred',35,core.now());
            try: core.datetime.fromisoformat(occurred.replace('Z','+00:00'))
            except ValueError:raise core.APIError(400,'Некорректная дата')
            payload=dict(client_id=cid,kind=enum(val(x,'kind',30,'Звонок'),['Звонок','Письмо','Мессенджер','Встреча','Комментарий']),subject=subject,notes=val(x,'notes',5000),occurred=occurred,author_id=old['author_id'] if old else u['id'])
        rid=save(c,table,payload,eid);audit(c,u['id'],'update' if eid else 'create',table,rid,{'client_id':cid});reply(row(c,f'SELECT * FROM {table} WHERE id=?',(rid,)),200 if eid else 201);return True
    if path=='/api/v1/clients/merge' and method=='POST':
        admin();d=h.body();src=integer(d.get('source_id'));dst=integer(d.get('target_id'));R(src!=dst,400,'Выберите разные карточки');c.execute('BEGIN IMMEDIATE');s=client(src);t=client(dst);R(s['kind']==t['kind'],409,'Типы клиентов отличаются');R(not(s['inn'] and t['inn'] and s['inn']!=t['inn']),409,'Разные ИНН');sd=row(c,'SELECT * FROM dealers WHERE client_id=?',(src,));td=row(c,'SELECT * FROM dealers WHERE client_id=?',(dst,));R(not(sd and td),409,'Обе карточки имеют профиль дилера: требуется ручная сверка');
        R(not row(c,"SELECT 1 FROM unf_links WHERE kind='client' AND local_id=?",(src,)),409,'Исходный клиент связан с 1С: требуется ручная сверка');snap={'source':s,'target':t,'source_dealer':sd,'target_dealer':td};fill={k:s[k] for k in COLS if not t[k] and s[k]};
        if fill: save(c,'clients',fill,dst)
        for tab in ('contacts','interactions','tasks','dealers','orders','leads','deals','partner_requests','calls','service_objects','service_devices','service_tickets'):c.execute(f'UPDATE {tab} SET client_id=? WHERE client_id=?',(dst,src))
        c.execute('UPDATE local_projects SET client_id=?,revision=revision+1,updated=? WHERE client_id=?',(dst,core.now(),src))
        c.execute('UPDATE clients SET merged_into=? WHERE merged_into=?',(dst,src));c.execute('UPDATE clients SET merged_into=?,updated=? WHERE id=?',(dst,core.now(),src));c.execute('INSERT INTO client_merges(source_id,target_id,snapshot,actor_id,created) VALUES(?,?,?,?,?)',(src,dst,json.dumps(snap,ensure_ascii=False),u['id'],core.now()));audit(c,u['id'],'merge','clients',dst,{'source_id':src,'filled':list(fill)});reply({'target_id':dst,'source_id':src});return True
    if path=='/api/v1/clients/export' and method=='GET':
        admin();data=rows(c,'SELECT '+','.join(COLS)+' FROM clients WHERE merged_into IS NULL ORDER BY id');out=io.StringIO();w=csv.DictWriter(out,fieldnames=COLS,delimiter=';');w.writeheader()
        for r in data:w.writerow({k:("'"+v if v and v.lstrip().startswith(('=','+','-','@','\t','\r')) else v) for k,v in r.items()})
        audit(c,u['id'],'export','clients',None,{'count':len(data)});c.commit();h.send(200,out.getvalue().encode('utf-8-sig'),'text/csv; charset=utf-8');return True
    if path=='/api/v1/clients/import' and method=='POST':
        admin();d=h.body();mode=enum(val(d,'mode',20,'preview'),['preview','commit']);kind=enum(val(d,'kind',20,'clients'),['clients','dealers']);data=val(d,'csv',90000)
        if 'xlsx' in d:
            try:
                import openpyxl
            except ImportError:raise core.APIError(400,'Для XLSX установите openpyxl или сохраните файл как CSV UTF-8')
            try:
                binary=base64.b64decode(val(d,'xlsx',90000),validate=True)
                with zipfile.ZipFile(io.BytesIO(binary)) as archive:
                    R(len(archive.infolist())<=200 and sum(z.file_size for z in archive.infolist())<=8_000_000,400,'Слишком большой XLSX')
                book=openpyxl.load_workbook(io.BytesIO(binary),read_only=True,data_only=False,keep_links=False)
                try:
                    sheet=book.worksheets[0];out=io.StringIO();writer=csv.writer(out,delimiter=';')
                    R((sheet.max_row or 0)<=501 and (sheet.max_column or 0)<=50,400,'Не более 500 строк и 50 столбцов')
                    for i,line in enumerate(sheet.iter_rows(max_row=min(sheet.max_row or 501,501),max_col=min(sheet.max_column or 50,50))):
                        R(not any(cell.data_type=='f' for cell in line),400,'XLSX содержит формулы: сохраните значения или CSV')
                        writer.writerow(['' if cell.value is None else str(cell.value) for cell in line])
                    data=out.getvalue();R(len(data)<=90000,400,'Слишком много данных')
                finally:book.close()
            except core.APIError:raise
            except Exception:raise core.APIError(400,'Некорректный XLSX')
        R(data,400,'Пустой файл')
        try:
            sep=csv.Sniffer().sniff(data[:4096],delimiters=';,\t').delimiter
        except csv.Error:sep=';'
        reader=csv.DictReader(io.StringIO(data.lstrip('\ufeff')),delimiter=sep);R(reader.fieldnames,400,'Нет заголовков');mapped=[ALIASES.get(k.strip().casefold(),k.strip().casefold()) for k in reader.fieldnames];R('name' in mapped and len(mapped)==len(set(mapped)),400,'Требуется уникальный столбец name / Наименование');
        errors=[];valid=[];c.execute('BEGIN IMMEDIATE');c.execute('SAVEPOINT import_preview')
        try:
            for i,raw in enumerate(reader,2):
                R(i<=502,400,'Не более 500 строк за импорт');
                try:
                    R(None not in raw and all(v is not None for v in raw.values()),400,'Количество столбцов не совпадает');x={k:v.strip() for k,v in zip(mapped,raw.values())};
                    if not any(x.values()):continue
                    if x.get('kind')=='Физическое лицо':x['kind']='Физлицо'
                    if x.get('kind')=='Юридическое лицо':x['kind']='Организация'
                    payload=core.client_payload(c,{k:v for k,v in x.items() if k in COLS and v!=''});payload['owner_id']=u['id'];
                    dealer=None
                    if kind=='dealers':
                        on=x.get('on_site','').casefold();R(on in ('','0','1','да','нет','true','false'),400,'Некорректное поле На сайте');dealer=dict(work=val(x,'work'),discount=val(x,'discount'),messenger=val(x,'messenger'),website=val(x,'website'),on_site=int(on in ('1','да','true')),status=enum(x.get('dealer_status') or x.get('status') or 'Потенциальный',core.STATUSES),notes=val(x,'dealer_notes',5000))
                    rid=save(c,'clients',payload)
                    if dealer:save(c,'dealers',dict(client_id=rid,**dealer))
                    valid.append({'row':i,'name':payload['name']})
                except core.APIError as e:errors.append({'row':i,'error':e.message})
            if mode=='preview' or errors:c.execute('ROLLBACK TO import_preview')
            c.execute('RELEASE import_preview')
        except Exception:
            c.execute('ROLLBACK TO import_preview');c.execute('RELEASE import_preview');raise
        committed=mode=='commit' and not errors and bool(valid)
        if committed:audit(c,u['id'],'import',kind,None,{'count':len(valid)})
        reply({'valid':valid,'errors':errors,'committed':committed,'count':len(valid) if committed else 0,'ignored_columns':[k for k in mapped if k not in COLS and (kind!='dealers' or k not in DEALER_COLS)]},409 if mode=='commit' and errors else 200);return True
    m=re.fullmatch(r'/api/v1/users(?:/(\d+))?',path)
    if m and method in ('POST','PATCH'):
        admin();eid=int(m[1]) if m[1] else None;R(bool(eid)==(method=='PATCH'),405,'Метод не поддерживается');d=h.body();c.execute('BEGIN IMMEDIATE');old=row(c,'SELECT * FROM users WHERE id=?',(eid,)) if eid else None;R(not eid or old,404,'Пользователь не найден');x={**(old or {}),**d};login=val(x,'login',100);name=val(x,'name');R(name and re.fullmatch(r'[A-Za-z0-9_.-]{3,100}',login),400,'Имя и логин обязательны (латиница, от 3 символов)');role=enum(x.get('role','viewer'),['admin','manager','viewer']);active=x.get('active',1);R(active in (0,1),400,'Некорректный статус');R(eid!=u['id'] or (role=='admin' and active),409,'Нельзя отключить или понизить свою учётную запись');pw=d.get('password','');R(isinstance(pw,str) and (not pw or 12<=len(pw)<=250),400,'Пароль от 12 символов');R(old or pw,400,'Укажите пароль');
        if old:
            c.execute('UPDATE users SET login=?,name=?,role=?,active=?,password=? WHERE id=?',(login,name,role,active,core.password_hash(pw) if pw else old['password'],eid));
            if pw or role!=old['role'] or active!=old['active']:c.execute('DELETE FROM sessions WHERE user_id=?',(eid,))
            rid=eid
        else:rid=c.execute('INSERT INTO users(login,password,name,role,active) VALUES(?,?,?,?,?)',(login,core.password_hash(pw),name,role,active)).lastrowid
        audit(c,u['id'],'update' if eid else 'create','users',rid,{'role':role,'active':active});reply(row(c,'SELECT id,login,name,role,active FROM users WHERE id=?',(rid,)),200 if eid else 201);return True
    return False
