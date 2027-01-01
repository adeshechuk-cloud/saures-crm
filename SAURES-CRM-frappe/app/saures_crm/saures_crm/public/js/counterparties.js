/* Authenticated same-origin SAURES bridge, not a second sales CRM. */
(() => {
  'use strict';
  const root = document.getElementById('saures-counterparties');
  if (!root) return;
  const $ = (id) => document.getElementById(id);
  const tab = new URLSearchParams(location.search).get('tab');
  for (const link of root.querySelectorAll('.sc-header nav a')) {
    if (!link.hash && link.pathname === location.pathname && new URL(link.href).searchParams.get('tab') === tab) {
      link.setAttribute('aria-current', 'page');
      const group = link.closest('details');
      if (group) group.open = true;
    }
  }
  const api = 'saures_crm.counterparty.api.';
  const csrf = root.dataset.csrf;
  // Keep the session token out of subsequent DOM rendering and all URLs.
  delete root.dataset.csrf;
  const canCreate = root.dataset.create === '1', canCRM = root.dataset.crm === '1';
  const kinds = ['Физлицо', 'ИП', 'Организация'];
  const kindLabel = (k) => k === 'Физлицо' ? 'Физическое лицо' : k;
  const labels = {display_name:'Название / имя', kind:'Тип', legal_name:'Юридическое наименование', inn:'ИНН', kpp:'КПП', ogrn:'ОГРН / ОГРНИП', city:'Город', phone:'Телефон', email:'Электронная почта',
    category:'Категория', responsible:'Ответственный', website:'Сайт', legal_address:'Юридический адрес',
    actual_address:'Фактический адрес', source:'Источник обращения', description:'Описание',
    primary_contact:'Основное контактное лицо', modified:'Изменено', creation:'Создано', owner:'Автор'};
  const fields = Object.keys(labels).filter(k=>!['modified','creation','owner'].includes(k));
  const contactName = r=>r.full_name||[r.first_name,r.last_name].filter(Boolean).join(' ')||r.name;
  const userName = (users,id)=>users.find(u=>u.name===id)?.full_name||id;
  const options = (items,caption)=>[['',caption],...items.map(item=>[item,item])];
  const userOptions = users=>[['','Не выбран'],...users.map(u=>[u.name,u.full_name||u.name])];
  const contactOptions = contacts=>[['','Не выбран'],...contacts.map(c=>[c.name,contactName(c)+' · '+c.name])];
  const list = $('sc-list'), detail = $('sc-detail'), card = $('sc-card'), rows = $('sc-rows');
  let page = 1, nextPage = null, listAbort, detailAbort, formState = null;
  let choices = {categories:[],users:[],sources:[]};
  const search = $('sc-search');
  const filters = ()=> {
    const [sort,direction]=$('sc-sort').value.split(':');
    return {q:$('sc-q').value.trim(),kind:$('sc-kind').value,category:$('sc-category').value,responsible:$('sc-owner').value||undefined,sort,direction};
  };
  let active = filters();
  const {el,append,button,link}=sauresElements();
  const icons = {
    search:'M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0M16 16l6 6',
    bell:'M5 10a7 7 0 0 1 14 0v4l2 4H3l2-4z M10 21h4',
    home:'M3 10l9-8 9 8v11h-7v-8h-4v8H3z',
    company:'M6 21V3h12v18M2 21h20M9 7h1m4 0h1M9 11h1m4 0h1M10 21v-6h4v6',
    users:'M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M2 21v-2q0-4 7-4t7 4v2M17 5q6 3 0 6M18 15q4 1 4 6',
    deal:'M2 7l5-3 5 2 5-2 5 3-2 9-3-1-5 5-8-4z M12 6l-4 5 2 1 3-2 5 5',
    task:'M20 12v8H4V4h12M8 11l4 4 10-11',
    box:'M12 2l9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10M8 5l9 4',
    mail:'M2 5h20v14H2zM2 6l10 7L22 6',
    chat:'M3 4h15v11H8l-5 4zM21 9v12l-4-3h-5',
    phone:'M3 3h5l2 6-3 2q2 4 6 6l2-3 6 2v5Q5 21 3 3z',
    chart:'M3 3v18h18M8 16v-4m5 4V6m5 10V9',
    settings:'M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0M12 1v3m0 16v3M1 12h3m16 0h3',
    filter:'M3 6h18M6 12h12m-9 6h6',
    columns:'M3 4h18v16H3zM9 4v16M15 4v16',
    plus:'M4 12h16M12 4v16',
    edit:'M4 16L17 3l4 4L8 20l-5 1zM14 6l4 4',
  };
  function decorate(node,key){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    const path=document.createElementNS(svg.namespaceURI,'path');
    path.setAttribute('d',icons[key]);
    svg.setAttribute('viewBox','0 0 24 24');
    svg.setAttribute('aria-hidden','true');
    svg.classList.add('sc-icon');
    svg.append(path);
    node.prepend(svg);
    return node;
  }
  function initials(text){
    return el('span',text.trim().split(/\s+/).slice(0,2).map(s=>s[0]).join('').toUpperCase(),'sc-avatar');
  }
  for(const node of root.querySelectorAll('[data-icon]'))decorate(node,node.dataset.icon);
  const viewer=root.querySelector('.sc-viewer');
  if(viewer)viewer.prepend(initials(viewer.textContent));
  const headings=root.querySelectorAll('.sc-register th');
  const menu=$('sc-columns-menu');
  const columnChecks=[];
  function syncColumns(){
    for(const row of rows.closest('table').rows){
      columnChecks.forEach((box,i)=>{row.cells[i+1].hidden=!box.checked;});
    }
  }
  for(const title of [...headings].slice(1)){
    const check=el('input');
    check.type='checkbox';
    check.defaultChecked=true;
    check.addEventListener('change',syncColumns);
    columnChecks.push(check);
    menu.append(append(el('label'),check,title.textContent));
  }
  root.addEventListener('keydown',event=>{
    if(event.key!=='Escape')return;
    const pop=event.target.closest('.sc-pop');
    if(pop){pop.open=false;pop.querySelector('summary').focus();}
  });
  document.addEventListener('click',event=>{
    for(const pop of search.querySelectorAll('.sc-pop[open]')){
      if(!pop.contains(event.target))pop.open=false;
    }
  });
  const nativeLink = (type,id,text) => {
    const desk = {leads:'crm-lead',deals:'crm-deal',organizations:'crm-organization',contacts:'contact',tasks:'crm-task'};
    const base = canCRM && type!=='tasks' ? '/crm/'+type : '/desk/'+desk[type];
    return link(base+'/'+encodeURIComponent(id),text);
  };
  function requestId(){
    if(crypto.randomUUID)return crypto.randomUUID();
    const bytes=crypto.getRandomValues(new Uint8Array(16));
    bytes[6]=(bytes[6]&15)|64;
    bytes[8]=(bytes[8]&63)|128;
    const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }
  const hasName = (x) => !!x && typeof x.name === 'string' && x.name.length>0 && x.name.length<=140;
  const obj = (x) => x && typeof x==='object' && !Array.isArray(x);
  const rowOK = (x) => hasName(x) && typeof x.display_name==='string' && x.display_name.trim() && kinds.includes(x.kind) && typeof x.modified==='string' && x.modified.length>0 && fields.every(k=>typeof x[k]==='string'||x[k]===null);
  const choicesOK = d=>Array.isArray(d.categories)&&Array.isArray(d.sources)&&Array.isArray(d.users)&&d.users.every(hasName);
  const showValue = (x) => x === '' || x === null || x === undefined ? '—' : String(x);
  class RequestError extends Error {constructor(message,status=0){super(message);this.status=status;}}
  const failureText = (status) => status===401?'Сессия истекла. Войдите заново.':status===403?'Недостаточно прав либо сессия истекла.':status===404?'Запись недоступна или не существует.':status===409?'Запись изменилась или возник конфликт. Обновите карточку.':status===417||status===400?'Сервер отклонил данные. Проверьте обязательные поля, реквизиты, связи и допустимые значения.':status?'Запрос не выполнен (HTTP '+status+').':'Сервер не подтвердил результат запроса.';
  const offline=el('p','Нет подключения к сети. Проверьте соединение перед повтором загрузки.','sc-warning');
  offline.id='sc-offline';
  offline.setAttribute('role','status');
  const networkChanged=()=>{offline.hidden=navigator.onLine!==false;};
  networkChanged();
  root.prepend(offline);
  window.addEventListener('offline',networkChanged);
  window.addEventListener('online',networkChanged);

  function sessionExpired(){
    const login=location.origin+'/login?redirect-to=%2Fsaures';
    const draft=[...root.querySelectorAll('.sc-messengers textarea, .sc-messengers input[type=file], .sc-messengers input[name=title]')].some(c=>c.value);
    if(!formState?.busy&&!formState?.dirty&&!formState?.uncertain&&!draft){
      location.assign(login);
      return;
    }
    if($('sc-session'))return;
    const entry=link(login,'Войти в новой вкладке');
    entry.target='_blank';
    entry.rel='noopener noreferrer';
    const notice=errorNode('Сессия истекла. Несохранённые данные остались на этой странице. ');
    notice.id='sc-session';
    notice.append(entry);
    root.prepend(notice);
  }
  async function request(method,args={},post=false,signal=undefined) {
    if (!/^[a-zA-Z0-9_.]+$/.test(method)) throw new Error('Недопустимый метод.');
    const path='/api/method/'+method;
    const headers={'Accept':'application/json'};
    if(post){if(!csrf)throw new RequestError('Нет токена сессии, перезагрузите страницу.',403);headers['Content-Type']='application/json';headers['X-Frappe-CSRF-Token']=csrf;}
    const query=new URLSearchParams(Object.entries(args).filter(([,v])=>v!==undefined&&v!==null).map(([k,v])=>[k,typeof v==='object'?JSON.stringify(v):String(v)]));
    let r;
    try {r=await fetch(post?path:path+'?'+query.toString(),{method:post?'POST':'GET',headers,credentials:'same-origin',cache:'no-store',redirect:'error',signal,...(post?{body:JSON.stringify(args)}:{})});}
    catch(e){
      if(signal?.aborted)throw e;
      throw new RequestError(navigator.onLine===false?'Нет подключения к сети.':'Не удалось связаться с сервером.');
    }
    signal?.throwIfAborted();
    const id=r.headers.get('X-Request-ID')||r.headers.get('X-Frappe-Request-ID')||'';
    const support=/^[A-Za-z0-9._:-]{1,128}$/.test(id)?' ID запроса: '+id:'';
    if(r.status===401)sessionExpired();
    if(!r.ok)throw new RequestError(failureText(r.status)+support,r.status);
    let json;try{json=await r.json();}catch{throw new RequestError(failureText(0)+support);}
    if(!obj(json)||!Object.hasOwn(json,'message'))throw new RequestError(failureText(0)+support);
    return json.message;
  }
  function errorNode(message){const p=el('p',message,'sc-error');p.setAttribute('role','alert');return p;}
  function canLeave(){if(formState?.busy){window.alert('Дождитесь сохранения.');return false;}return !(formState?.dirty||formState?.uncertain)||window.confirm(formState.uncertain?'Результат сохранения не подтверждён. Перед повтором найдите запись в реестре. Выйти?':'Есть несохранённые изменения. Выйти без сохранения?');}
  window.addEventListener('beforeunload',(e)=>{if(formState?.busy||formState?.dirty||formState?.uncertain){e.preventDefault();e.returnValue='';}});
  function setQueryName(name){const url=new URL(location.href);if(name)url.searchParams.set('counterparty',name);else url.searchParams.delete('counterparty');history.replaceState(null,'',url.pathname+url.search);}
  function setListBusy(busy){$('sc-prev').disabled=busy||page===1;$('sc-next').disabled=busy||nextPage===null;$('sc-new').disabled=busy;}
  function readFailure(node,error,retry){
    node.className='sc-error';
    node.textContent=error.message;
    if(error.status!==401)node.append(' ',button('Повторить загрузку',retry));
    return node;
  }
  async function loadList(){
    listAbort?.abort();const a=new AbortController();listAbort=a;rows.replaceChildren();nextPage=null;setListBusy(true);
    const status=$('sc-list-status');
    status.className='sc-loading';
    status.textContent='Загрузка реестра…';
    $('sc-page').textContent='Страница '+page;
    try{
      const response=await request(api+'list_counterparties',{...active,kind:active.kind||undefined,category:active.category||undefined,page},false,a.signal);
      if(!obj(response)||!choicesOK(response)||!Array.isArray(response.rows)||response.rows.length>50||!response.rows.every(rowOK)||!(response.next_page===null||response.next_page===page+1))throw new Error('Формат списка не подтверждён.');
      if(a.signal.aborted)return;
      choices={categories:response.categories,users:response.users,sources:response.sources};
      const category=$('sc-category');
      const selected=category.value;
      category.replaceChildren(...options(choices.categories,'Все категории').map(([value,text])=>new Option(text,value)));
      category.value=selected;
      const owner=$('sc-owner');
      owner.replaceChildren(new Option('Все ответственные',''),
        ...choices.users.map(u=>new Option(u.full_name||u.name,u.name)));
      if(active.responsible){
        if(!choices.users.some(u=>u.name===active.responsible))owner.add(new Option(active.responsible,active.responsible));
        owner.value=active.responsible;
      }
      nextPage=response.next_page;
      if(canCreate && params.get('create')==='1'){
        params.delete('create');
        const url=new URL(location.href);
        url.searchParams.delete('create');
        history.replaceState(null,'',url.pathname+url.search);
        editCounterparty();
        return;
      }
      for(const row of response.rows){
        const tr=el('tr');
        const open=button(row.display_name,()=>openDetail(row.name));
        const cell=append(el('td'),open,el('small',row.name,'sc-id'));
        const categoryBadge = el('span',showValue(row.category),'sc-category');
        categoryBadge.dataset.category = row.category || '';
        const name=userName(choices.users,row.responsible);
        const manager=el('td');
        if(name)manager.append(append(el('span',undefined,'sc-person'),initials(name),name));
        else manager.textContent='—';
        append(tr,cell,el('td',kindLabel(row.kind)),append(el('td'),categoryBadge),
          el('td',showValue(row.city)),el('td',showValue(row.phone)),el('td',showValue(row.email)),
          manager,el('td',showValue(row.inn)));
        rows.append(tr);
      }
      syncColumns();
      status.className='';
      status.textContent=response.rows.length?`Записей на странице: ${response.rows.length}`:'Нет доступных записей по текущему фильтру.';
    }catch(e){if(!a.signal.aborted)readFailure(status,e,loadList);}
    finally{if(!a.signal.aborted)setListBusy(false);}
  }
  function showRegistry(){if(!canLeave())return;detailAbort?.abort();formState=null;setQueryName(null);detail.hidden=true;list.hidden=false;void loadList();}
  $('sc-back').addEventListener('click',showRegistry);
  search.addEventListener('submit',e=>{
    e.preventDefault();
    for(const pop of search.querySelectorAll("details"))pop.open=false;
    active=filters();
    page=1;
    void loadList();
  });
  for(const select of search.querySelectorAll('select'))select.addEventListener('change',()=>search.requestSubmit());
  $('sc-reset').addEventListener('click',()=>{search.reset();search.requestSubmit();});
  $('sc-prev').addEventListener('click',()=>{if(page>1){page--;void loadList();}});
  $('sc-next').addEventListener('click',()=>{if(nextPage!==null){page=nextPage;void loadList();}});
  function dataPanel(title,entries){const section=el('section',undefined,'sc-panel');const dl=el('dl',undefined,'sc-fields');for(const [label,value] of entries)append(dl,append(el('div'),el('dt',label),el('dd',showValue(value))));return append(section,el('h2',title),dl);}
  function relationPanel(title,items,type,nameField,second){
    const section=append(el('section',undefined,'sc-panel'),el('h2',title));
    if(!items.length)return append(section,el('p','Нет доступных связанных записей.'));
    const ul=el('ul',undefined,'sc-linked');
    for(const row of items){
      const name=nameField(row)||row.name;
      const item=append(el('div'),nativeLink(type,row.name,name));
      if(name!==row.name)item.append(el('small',row.name));
      const extra=second(row);
      if(extra)item.append(el('small',extra));
      ul.append(append(el('li'),item));
    }
    return append(section,ul);
  }
  function cardShell(cp){const header=el('header',undefined,'sc-card-head');const meta=append(el('div',undefined,'sc-meta'),el('span',kindLabel(cp.kind),'sc-pill'),el('small',cp.name));if(cp.category)meta.append(el('span',cp.category));append(header,append(el('div'),el('h1',cp.display_name),meta));return header;}
  function changeLog(d){
    const section=append(el('details',undefined,'sc-panel'),el('summary','Журнал карточки и комментарии'));
    const events=[
      ...d.comments.map(comment=>({...comment,text:comment.content})),
      ...d.history.map(event=>({...event,text:event.changes.map(change=>
        (labels[change.field]||change.field)+' · '+showValue(change.old)+' → '+showValue(change.new)
      ).join('\n')||'Контрагент создан'}))
    ];
    events.sort((a,b)=>b.creation.localeCompare(a.creation));
    for(const event of events){
      const author=userName(d.users,event.owner);
      section.append(append(el('div',undefined,'sc-event'),el('small',event.creation+' · '+author),el('p',event.text)));
    }
    if(!events.length)section.append(el('p','История пока пуста.'));
    return section;
  }
  function renderDetail(d){
    const cp=d.counterparty;
    formState=null;
    card.replaceChildren();
    const head=cardShell(cp),actions=el('div',undefined,'sc-actions');
    const meta=head.querySelector('.sc-meta');
    meta.replaceChildren(el('span',cp.name,'sc-pill'));
    const addAction=(allowed,label,type,icon)=>{
      if(allowed===true)actions.append(decorate(button(label,()=>linkedForm(d,type),type==='deal'?'sc-primary':''),icon));
    };
    addAction(d.can_create_lead,'Создать лид','lead','plus');
    addAction(d.can_create_deal,'Создать сделку','deal','plus');
    addAction(d.can_create_task,'Создать задачу','task','task');
    addAction(d.can_create_contact,'Добавить контакт','contact','users');
    addAction(d.can_comment,'Комментарий','comment','chat');
    actions.append(decorate(button('Почта',()=>location.assign('/crm/mail?doctype=Saures%20Counterparty&name='+encodeURIComponent(cp.name))),'mail'));
    const controls=el('div',undefined,'sc-tools');
    if(d.can_write===true)controls.append(decorate(button('Изменить',()=>editCounterparty(cp,d)),'edit'));
    controls.append(button('Обновить',()=>openDetail(cp.name)));
    head.append(controls);
    head.append(actions);

    const left=el('div',undefined,'sc-stack'),right=el('div',undefined,'sc-stack');
    const timestamp = value => String(value).replace(
      /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?)?$/,
      (_,year,month,day,time)=>day+'.'+month+'.'+year+(time?' · '+time:'')
    );
    const main=['phone','email','city','source','website','description','creation','owner','modified'];
    const info=dataPanel('Общая информация',[
      ['Тип',kindLabel(cp.kind)],['Категория',showValue(cp.category)],
      ['Ответственный',userName(d.users,cp.responsible)],
      ...main.filter(k=>cp[k]).map(k=>[labels[k],k==='owner'?userName(d.users,cp[k]):
        ['creation','modified'].includes(k)?timestamp(cp[k]):cp[k]])]);
    if(d.can_open_organization&&cp.native_organization)info.append(append(el('p'),nativeLink('organizations',cp.native_organization,'Карточка организации · '+cp.native_organization)));
    if(d.can_open_contact&&cp.native_contact)info.append(append(el('p'),nativeLink('contacts',cp.native_contact,'Карточка контакта · '+cp.native_contact)));
    const organization=cp.kind==='Организация';
    const relationStatus=(row,id)=>{
      const contact=d.contacts.find(c=>c.name===id);
      return [row.stage_label||row.status,contact&&contactName(contact)].filter(Boolean).join(' · ');
    };
    const details=organization?['legal_name','display_name','inn','kpp','ogrn','legal_address','actual_address']:
      cp.kind==='ИП'?['legal_name','inn','ogrn','actual_address']:['display_name','inn','actual_address'];
    if(!organization&&cp.legal_address)details.push('legal_address');
    const requisites=dataPanel('Реквизиты',details.map(k=>[fieldLabel(k,cp.kind),cp[k]]));
    if(d.can_write)requisites.append(button('Изменить реквизиты',()=>editCounterparty(cp,d,'inn')));
    left.append(info,requisites);
    for(const [section,definitions] of fieldGroups(d.extra_fields||[])){
      left.append(dataPanel(section,definitions.map(({fieldname,label,fieldtype})=>{
        const value=d.extra_values?.[fieldname];
        if(fieldtype==='Check')return [label,Number(value)?'Да':'Нет'];
        return [label,Array.isArray(value)?value.join(', '):value];
      })));
    }
    left.append(relationPanel('Контактные лица',d.contacts,'contacts',contactName,r=>[
      r.name===(cp.primary_contact||cp.native_contact)?'Основной контакт':'',r.designation,r.mobile_no,r.phone,r.email_id
    ].filter(Boolean).join(' · ')));
    right.append(messengers.historyPanel('Saures Counterparty',cp.name,d.users,(item,type)=>{
      decorate(item,({task:'task',mail:'mail',call:'phone',comment:'chat',message:'chat'})[type]||'edit');
    }));
    if(d.calls?.length){
      const calls=append(el('section',undefined,'sc-panel'),el('h2','Телефония'));
      for(const row of d.calls){
        const item=el('a',[row.start_time,({in:'Входящий',out:'Исходящий',missed:'Пропущенный'})[row.saures_result],
          row.saures_client,userName(d.users,row.saures_employee),row.saures_duration&&row.saures_duration+' с',
          row.saures_record&&'Запись',row.saures_speech_status==='completed'&&'Расшифровка'].filter(Boolean).join(' · '));
        item.href='/crm/call-logs?open='+encodeURIComponent(row.name);
        calls.append(append(el('p'),item));
      }
      right.append(calls);
    }
    const related=append(el('section',undefined,'sc-panel sc-related'),el('h2','Связанные документы'));
    const table=el('table');
    const titles=el('tr');
    for(const label of ['Тип','Название','Этап','Сумма'])titles.append(el('th',label));
    const body=el('tbody');
    table.append(append(el('thead'),titles),body);
    function addRow(row,type,title,description,status,amount){
      const name=title||row.name;
      const link=append(el('td'),nativeLink(type,row.name,name));
      if(name!==row.name)link.append(el('small',row.name,'sc-id'));
      const stage=el('span',showValue(status),'sc-pill');
      stage.dataset.type=type;
      body.append(append(el('tr'),el('td',description),link,append(el('td'),stage),el('td',amount||'—')));
    }
    for(const r of d.deals)addRow(r,'deals',r.custom_saures_project,'Сделка',relationStatus(r,r.contact),
      r.net_total!=null?Number(r.net_total).toLocaleString('ru-RU')+' '+(r.currency||''):'');
    for(const r of d.leads)addRow(r,'leads',r.lead_name,'Лид',relationStatus(r,r.custom_saures_contact));
    for(const r of d.tasks)addRow(r,'tasks',r.title,'Задача',[
      ({Todo:'К выполнению','In Progress':'В работе',Done:'Выполнено',Canceled:'Отменено'})[r.status]||r.status,
      userName(d.users,r.assigned_to),r.due_date
    ].filter(Boolean).join(' · '));
    related.append(body.rows.length?append(el('div',undefined,'sc-table-wrap'),table):el('p','Нет доступных связанных записей.'));
    right.append(related,changeLog(d));
    append(card,head,append(el('div',undefined,'sc-columns'),left,right));
    if([d.contacts,d.leads,d.deals,d.tasks].some(items=>items.length===d.limit)){
      card.append(el('p','Показано до '+d.limit+' записей каждого типа.','sc-note'));
    }
  }
  async function openDetail(name,skipGuard=false){
    if(!skipGuard&&!canLeave())return;
    listAbort?.abort();
    detailAbort?.abort();
    const a=new AbortController();
    detailAbort=a;
    formState=null;
    setQueryName(name);
    list.hidden=true;
    detail.hidden=false;
    card.replaceChildren(el('p','Загрузка карточки…','sc-loading'));
    try{
      const d=await request(api+'get_counterparty',{name},false,a.signal);
      const related=['contacts','leads','deals','tasks','comments'];
      if(!obj(d)||!choicesOK(d)||!rowOK(d.counterparty)||d.counterparty.name!==name||
         !related.every(k=>Array.isArray(d[k])&&d[k].length<=50&&d[k].every(hasName))||
         !Array.isArray(d.history)||!Number.isInteger(d.limit)||d.limit<1||d.limit>50){
        throw new Error('Сервер не подтвердил карточку.');
      }
      if(a.signal.aborted)return;
      const type = new URLSearchParams(location.search).get('new');
      if(['lead','deal'].includes(type) && d['can_create_'+type])linkedForm(d,type);
      else renderDetail(d);
    }
    catch(e){if(!a.signal.aborted)card.replaceChildren(readFailure(errorNode(''),e,()=>openDetail(name)));}
  }
  function fieldLabel(key,kind){
    if(key==='display_name')return kind==='Организация'?'Сокращённое наименование':'ФИО';
    if(key==='legal_name')return kind==='Организация'?'Полное наименование':'ФИО по документам';
    if(key==='ogrn')return kind==='ИП'?'ОГРНИП':'ОГРН';
    if(key==='actual_address'&&kind!=='Организация')return 'Адрес';
    return labels[key];
  }
  function input(label,name,value='',options=null,required=false,readonly=false){
    const wrap=el('label',label);
    const multiline=['description','content'].includes(name)||name.endsWith('_address');
    const control=el(options?'select':multiline?'textarea':'input');
    control.name=name;
    control.required=required;
    if(options){
      for(const [key,text] of options)control.append(new Option(text,key));
      if(value&&!options.some(([key])=>key===value))control.append(new Option(value,value));
    }else if(multiline){
      wrap.className='sc-wide';
      control.rows=name.endsWith('_address')?2:4;
      control.maxLength=name.endsWith('_address')?500:2000;
    }else{
      control.type={email:'email',due_date:'date',phone:'tel'}[name]||'text';
      control.maxLength=['inn','kpp','ogrn'].includes(name)?15:name==='phone'?32:140;
      if(['inn','kpp','ogrn'].includes(name))control.inputMode='numeric';
    }
    control.value=value??'';
    if(readonly)options?control.disabled=true:control.readOnly=true;
    wrap.append(control);
    return wrap;
  }
  function formContainer(title,cancel,submit,build){
    const form=el('form',undefined,'sc-panel sc-form');
    const section=el('div',undefined,'sc-form-grid'),notice=el('div');
    notice.setAttribute('role','alert');
    const state={dirty:false,busy:false,uncertain:false};
    formState=state;
    const submitButton=el('button','Сохранить','sc-primary');
    submitButton.type='submit';
    const cancelButton=button('Отмена',()=>{if(canLeave()){formState=null;cancel();}});
    build(section,submitButton);
    append(form,el('h1',title),section);
    append(form,notice,append(el('div',undefined,'sc-actions'),submitButton,cancelButton));
    let confirmDuplicates=false;
    const changed=()=>{
      state.dirty=true;
      confirmDuplicates=false;
      if(!state.uncertain)notice.replaceChildren();
    };
    form.addEventListener('input',changed);
    form.addEventListener('change',changed);
    form.addEventListener('submit',async e=>{
      e.preventDefault();
      if(state.busy||state.uncertain||submitButton.disabled||!form.reportValidity())return;
      state.busy=true;
      const data=new FormData(form);
      const values=Object.fromEntries(data);
      for(const control of form.querySelectorAll('[data-extra]')){
        const key=control.name;
        if(control.matches(':disabled'))continue;
        const group=control.closest('fieldset').dataset.group;
        const extra=values[group]??={};
        if(control.type==='checkbox')extra[key]=Number(control.checked);
        else if(control.multiple)extra[key]=Array.from(control.selectedOptions,item=>item.value);
        else extra[key]=control.value;
        delete values[key];
      }
      const controls=Array.from(form.elements);
      const disabled=controls.map(c=>c.disabled);
      controls.forEach(c=>c.disabled=true);
      notice.className='';
      notice.textContent='Сохранение…';
      try{
        const confirmed=()=>{if(formState===state)formState=null;};
        const conflict=await submit(values,confirmDuplicates,confirmed);
        if(!conflict)return;
        state.dirty=true;
        notice.className='sc-warning';
        notice.replaceChildren(el('p','Возможный дубль. Откройте существующего контрагента или подтвердите сохранение.'));
        for(const item of conflict.duplicates){
          notice.append(button(item.display_name+' · '+item.name,()=>openDetail(item.name)));
        }
        notice.append(button('Сохранить несмотря на совпадение',()=>{
          confirmDuplicates=true;
          form.requestSubmit();
          confirmDuplicates=false;
        }));
      }catch(err){
        if(!form.isConnected)return;
        state.uncertain=!(err instanceof RequestError)||err.status===0||err.status>=500||err.status===409;
        notice.className='sc-error';
        notice.textContent=err.message+(state.uncertain?' Проверьте запись перед новой операцией.':'');
      }finally{
        state.busy=false;
        if(form.isConnected){
          controls.forEach((c,i)=>c.disabled=disabled[i]);
          if(state.uncertain)submitButton.disabled=true;
        }
      }
    });
    return form;
  }
  function editCounterparty(cp=null,d=choices,focusField='display_name'){
    if(!canLeave())return;
    listAbort?.abort();
    detailAbort?.abort();
    list.hidden=true;
    detail.hidden=false;
    setQueryName(cp?.name);
    const request_id=cp?undefined:requestId();
    const save=async(values,confirmDuplicates)=>{
      const data=Object.fromEntries(fields.map(k=>[k,String(values[k]??cp?.[k]??'').trim()]));
      const args={data,confirm_duplicates:Number(confirmDuplicates)};
      if(values.extra_values)args.extra_values=values.extra_values;
      if(values.contact_values)args.contact_values=values.contact_values;
      if(cp)Object.assign(args,{name:cp.name,expected_modified:cp.modified});
      else args.request_id=request_id;
      const saved=await request(api+(cp?'update_counterparty':'create_counterparty'),args,true);
      if(saved?.conflict===true&&Array.isArray(saved.duplicates)&&saved.duplicates.length&&saved.duplicates.every(hasName))return saved;
      if(!rowOK(saved)||cp&&saved.name!==cp.name||saved.kind!==data.kind)throw new RequestError('Сервер не подтвердил сохранение.');
      await openDetail(saved.name,true);
    };
    const build=(grid,submitButton)=>{
      const initialKind=cp?.kind||'Организация';
      const selects={
        kind:kinds.map(v=>[v,kindLabel(v)]),
        category:options(d.categories,'Не выбрана'),
        responsible:userOptions(d.users),
        source:options(d.sources,'Не указан'),
        primary_contact:contactOptions(d.contacts||[])
      };
      for(const k of fields){
        const value=cp?.[k]??(k==='kind'?initialKind:'');
        grid.append(input(fieldLabel(k,initialKind),k,value,selects[k],k==='display_name'||k==='kind',k==='kind'&&!!cp));
      }
      const field=k=>grid.querySelector('[name='+k+']');
      const kind=field('kind'),legal=field('legal_name'),inn=field('inn'),kpp=field('kpp'),ogrn=field('ogrn');
      const applyKind=()=>{
        const organization=kind.value==='Организация';
        const person=kind.value==='Физлицо';
        for(const k of ['display_name','legal_name','ogrn','actual_address']){
          field(k).parentNode.firstChild.textContent=fieldLabel(k,kind.value);
        }
        legal.required=!person;
        inn.pattern=organization?'[0-9]{10}':'[0-9]{12}';
        kpp.pattern='[0-9]{9}';
        ogrn.pattern=organization?'[0-9]{13}':'[0-9]{15}';
        const visibility={
          legal_name:!person, kpp:organization, ogrn:!person, legal_address:organization||!!cp?.legal_address, primary_contact:!person&&!!cp
        };
        for(const [k,visible] of Object.entries(visibility)){
          const control=field(k);
          control.disabled=!visible;
          control.parentNode.hidden=!visible;
        }
      };
      if(!cp){
        const contact=el('fieldset',undefined,'sc-form-grid sc-wide sc-contact-fields');
        grid.append(contact);
        const showContact=()=>{
          contact.hidden=contact.disabled=kind.value!=='Физлицо';
          if(!contact.hidden&&!contact.hasChildNodes()){
            appendExtraFields(contact,submitButton,'Contact',{},null,'contact_values');
          }
        };
        kind.addEventListener('change',showContact);
        showContact();
      }
      kind.addEventListener('change',applyKind);
      applyKind();
      appendExtraFields(grid,submitButton,'Saures Counterparty',d.extra_values,d.extra_fields);
    };
    const form=formContainer(cp?'Редактирование контрагента':'Новый контрагент',
      ()=>cp?void openDetail(cp.name,true):showRegistry(),save,build);
    card.replaceChildren(form);
    form.elements.namedItem(focusField).focus();
  }
  const pipelines = pipelineUI({request,el,append,button,input,formContainer,nativeLink,errorNode,
    appendExtraFields,list,linkedForm,canLeave,canCreate});
  const loadStages = pipelines.loadStages;
  function linkedForm(d,type){
    if(!canLeave())return;
    const cp=d.counterparty;
    const path=new URL(location.href);
    path.searchParams.delete('new');
    history.replaceState(null,'',path.pathname+path.search);
    const titles={lead:'Создать лид',deal:'Создать сделку',contact:'Добавить контакт',task:'Создать задачу',comment:'Добавить комментарий'};
    const request_id=requestId();
    const save=async values=>{
      const args={counterparty:cp.name,request_id};
      for(const [key,value] of Object.entries(values))args[key]=key==='extra_values'?value:value.trim();
      const saved=await request(api+(type==='comment'?'add_comment':'create_'+type),args,true);
      if(!hasName(saved))throw new RequestError('Сервер не подтвердил создание.');
      if(type==='comment'){
        await openDetail(cp.name,true);
        return;
      }
      formState=null;
      const captions={lead:'Лид создан',deal:'Сделка создана',task:'Задача создана',contact:'Контакт добавлен'};
      const open=nativeLink(type+'s',saved.name,'Открыть карточку');
      open.className='sc-open-record';
      const actions=append(el('div',undefined,'sc-actions'),open);
      if(type==='lead'||type==='deal'){
        actions.append(link('/saures?tab='+type+'s',type==='lead'?'К списку лидов':'К сделкам'));
      }
      actions.append(button('Вернуться к контрагенту',()=>openDetail(cp.name,true)));
      card.replaceChildren(append(el('section',undefined,'sc-panel sc-created'),
        el('h1',captions[type]),el('p',cp.display_name+' · '+saved.name),actions));
    };
    const build=(grid,submitButton)=>{
      grid.append(append(el('div',undefined,'sc-wide'),el('strong',cp.display_name),el('small',' · '+cp.name)));
      if(type==='contact'){
        grid.append(input('Имя','first_name','',null,true),input('Фамилия','last_name'),input('Должность','designation'),
          input('Телефон','phone'),input('Почта','email'));
      }else if(type==='task'){
        grid.append(input('Название','title','',null,true),input('Ответственный','assigned_to',cp.responsible,userOptions(d.users)),
          input('Срок','due_date'),input('Описание','description'));
      }else if(type==='comment'){
        grid.append(input('Комментарий','content','',null,true));
      }else{
        if(type==='lead')grid.append(input('Название лида','first_name','',null,true));
        else grid.append(input('Название сделки','project'));
        const chosen=cp.primary_contact||cp.native_contact;
        const contacts=contactOptions(d.contacts);
        if(chosen)contacts.shift();
        grid.append(input('Контактное лицо','contact',chosen,contacts,!!chosen));
        const wrap=input('Начальный этап','status','',[['','Загрузка этапов…']],true);
        const select=wrap.querySelector('select');
        select.disabled=true;
        submitButton.disabled=true;
        grid.append(wrap);
        queueMicrotask(()=>loadStages(form,select,submitButton,type));
      }
      if(extraTypes[type])appendExtraFields(grid,submitButton,extraTypes[type]);
    };
    const form=formContainer(titles[type],()=>void openDetail(cp.name,true),save,build);
    card.replaceChildren(form);
  }
  const fieldApi='saures_crm.fields.';
  const extraTypes={lead:'CRM Lead',deal:'CRM Deal',contact:'Contact'};
  const fieldTypes={
    Data:'Строка','Small Text':'Многострочный текст',Int:'Целое число',Float:'Дробное число',
    Date:'Дата',Select:'Список',MultiSelect:'Множественный выбор',Check:'Флажок',URL:'Ссылка'
  };
  const fieldStates={active:'Показывать',hidden:'Скрыть',archived:'В архиве'};

  function fieldGroups(definitions){
    const groups=new Map();
    for(const field of definitions){
      if(field.state!=='active')continue;
      if(!groups.has(field.section))groups.set(field.section,[]);
      groups.get(field.section).push(field);
    }
    return groups;
  }

  function extraControl(field,value){
    const {label,fieldname,fieldtype,required,description}=field;
    const wrap=el('label',label);
    const select=fieldtype==='Select'||fieldtype==='MultiSelect';
    const control=el(select?'select':fieldtype==='Small Text'?'textarea':'input');
    control.name=fieldname;
    control.dataset.extra='1';
    control.required=Boolean(required);
    if(select){
      control.multiple=fieldtype==='MultiSelect';
      if(!control.multiple)control.append(new Option('Не выбрано',''));
      for(const item of field.options){
        const selected=control.multiple?Array.isArray(value)&&value.includes(item):item===value;
        control.append(new Option(item,item,false,selected));
      }
      if(control.multiple)control.size=Math.min(6,Math.max(2,field.options.length));
    }else if(fieldtype==='Check'){
      control.type='checkbox';
      control.checked=Number(value)===1;
      wrap.className='sc-check';
    }else{
      if(fieldtype==='Small Text')wrap.className='sc-wide';
      else control.type=({Date:'date',URL:'url',Int:'number',Float:'number'})[fieldtype]||'text';
      if(control.type==='number'){
        control.step=fieldtype==='Int'?'1':'any';
        if(required){
          const check=()=>control.setCustomValidity(Number(control.value)===0?'Укажите ненулевое значение.':'');
          control.addEventListener('input',check);
          check();
        }
      }
      control.value=value??'';
    }
    wrap.append(control);
    if(description)wrap.append(el('small',description));
    return wrap;
  }

  async function appendExtraFields(grid,submitButton,doctype,values={},definitions=null,group='extra_values'){
    const loading=el('p','Загрузка дополнительных полей…','sc-wide');
    grid.append(loading);
    submitButton.disabled=true;
    submitButton.dataset.loadingFields=Number(submitButton.dataset.loadingFields||0)+1;
    try{
      const fields=definitions??await request(fieldApi+'list_fields',{doctype});
      const sections=[];
      for(const [section,items] of fieldGroups(fields)){
        const block=el('fieldset',undefined,'sc-form-grid sc-wide sc-extra');
        block.dataset.group=group;
        block.append(el('legend',section));
        for(const field of items)block.append(extraControl(field,values[field.fieldname]));
        sections.push(block);
      }
      loading.replaceWith(...sections);
      if(--submitButton.dataset.loadingFields===0)delete submitButton.dataset.loadingFields;
      submitButton.disabled=Boolean(submitButton.dataset.loadingFields||grid.querySelector('select[name="status"]:disabled'));
    }catch(error){
      const warning=readFailure(errorNode(''),error,()=>{
        warning.remove();
        submitButton.dataset.loadingFields--;
        appendExtraFields(grid,submitButton,doctype,values,definitions,group);
      });
      loading.replaceWith(warning);
    }
  }

  function fieldEditor(doctype,field,refresh){
    const old=field||{};
    const build=grid=>{
      const choices=items=>Object.entries(items);
      const label=input('Название','label',old.label,null,true);
      const type=input('Тип','fieldtype',old.fieldtype||'Data',choices(fieldTypes),true);
      const group=input('Раздел','section',old.section||'Дополнительные поля');
      group.querySelector('input').maxLength=80;
      const order=input('Порядок','position',old.position??0,null,true);
      Object.assign(order.querySelector('input'),{type:'number',min:0,max:999999,step:1});
      const state=input('Отображение','state',old.state||'active',choices(fieldStates),true);
      const required=el('label','Обязательное поле','sc-check');
      const check=el('input');
      Object.assign(check,{name:'required',type:'checkbox',checked:Boolean(old.required)});
      required.append(check);
      const optionsBox=el('label','Варианты, по одному на строку','sc-wide');
      const optionsText=el('textarea');
      Object.assign(optionsText,{name:'options',rows:5,value:(old.options||[]).join('\n')});
      optionsBox.append(optionsText);
      const updateControls=()=>{
        optionsText.required=['Select','MultiSelect'].includes(type.querySelector('select').value);
        optionsBox.hidden=optionsText.disabled=!optionsText.required;
        check.disabled=state.querySelector('select').value!=='active';
        if(check.disabled)check.checked=false;
      };
      type.addEventListener('change',updateControls);
      state.addEventListener('change',updateControls);
      updateControls();
      grid.append(label,type,group,order,state,required,optionsBox,input('Описание','description',old.description));
    };
    const save=async values=>{
      const data={...values,required:Boolean(values.required),position:Number(values.position),
        options:(values.options||'').split('\n').map(s=>s.trim()).filter(Boolean)};
      if(field)Object.assign(data,{fieldname:field.fieldname,modified:field.modified});
      const preview=await request(fieldApi+'preview_field',{doctype,data},true);
      const changingType=field&&field.fieldtype!==data.fieldtype;
      if(changingType||data.required&&preview.missing){
        const warning=changingType?'Изменение типа затронет записей — '+preview.used+'. ':'';
        const missing=data.required&&preview.missing?'У '+preview.missing+' из '+preview.total+' записей нет значения. При следующем сохранении потребуется заполнить поле. ':'';
        if(!window.confirm(warning+missing+'Продолжить?'))return;
        if(data.required&&preview.missing)data.confirm_missing=true;
      }
      await request(fieldApi+'save_field',{doctype,data},true);
      formState=null;
      await refresh();
    };
    const form=formContainer(field?'Изменить поле':'Новое поле',refresh,save,build);
    if(field){
      const remove=button('Удалить поле',async()=>{
        if(formState?.busy||!window.confirm('Удалить поле «'+field.label+'»? Удаление доступно только для неиспользуемых полей.'))return;
        formState.busy=true;
        remove.disabled=true;
        try{
          await request(fieldApi+'delete_field',{doctype,fieldname:field.fieldname,modified:field.modified},true);
          formState=null;
          await refresh();
        }catch(error){
          formState.busy=false;
          remove.disabled=false;
          form.append(errorNode(error.message));
        }
      });
      form.querySelector('.sc-actions').append(remove);
    }
    return form;
  }

  function showFieldSettings(){
    const selector=input('Карточка','doctype','Saures Counterparty',[
      ['Saures Counterparty','Контрагенты'],['Contact','Контактные лица'],
      ['CRM Lead','Лиды'],['CRM Deal','Сделки']
    ]);
    const select=selector.querySelector('select');
    const body=el('div',undefined,'sc-stack');
    const add=button('Создать поле',()=>edit(null),'sc-primary');
    const edit=field=>{
      select.disabled=add.disabled=true;
      body.replaceChildren(fieldEditor(select.value,field,refresh));
    };
    async function refresh(){
      select.disabled=add.disabled=true;
      body.replaceChildren(el('p','Загрузка полей…'));
      try{
        const definitions=await request(fieldApi+'list_fields',{doctype:select.value});
        const table=el('table');
        const head=el('tr');
        for(const title of ['Поле','Тип','Раздел','Порядок','Состояние',''])head.append(el('th',title));
        table.append(append(el('thead'),head));
        const rows=el('tbody');
        for(const f of definitions){
          const row=el('tr');
          const name=append(el('td',f.label),el('small',f.fieldname,'sc-id'));
          append(row,name,el('td',fieldTypes[f.fieldtype]),el('td',f.section),el('td',f.position),
            el('td',fieldStates[f.state]+(f.required?' · Обязательное':'')),
            append(el('td'),button('Изменить',()=>edit(f))));
          rows.append(row);
        }
        table.append(rows);
        body.replaceChildren(definitions.length?append(el('div',undefined,'sc-table-wrap'),table):el('p','Пользовательских полей пока нет.'));
        add.disabled=false;
      }catch(error){
        body.replaceChildren(readFailure(errorNode(''),error,refresh));
      }finally{
        select.disabled=false;
      }
    }
    select.addEventListener('change',refresh);
    list.replaceChildren(append(el('div',undefined,'sc-title'),el('h1','Поля CRM'),add),append(el('div',undefined,'sc-toolbar sc-field-filter'),selector),body);
    detail.hidden=true;
    void refresh();
  }

  async function showTaskTransfer(){
    detail.hidden=true;
    const heading=append(el('div',undefined,'sc-title'),el('h1','Передача задач'));
    if(!$('sc-transfer-link')){
      list.replaceChildren(heading,errorNode('Раздел доступен только системному администратору.'));
      return;
    }
    const call=(method,args={})=>request('saures_crm.task_transfer.'+method,args,true);
    const status=el('p','Загрузка сотрудников…');
    status.setAttribute('role','status');
    status.tabIndex=-1;
    const body=el('div',undefined,'sc-stack');
    list.replaceChildren(heading,el('p','Передавайте открытые задачи по 50 за раз. Закрытые задачи и авторы записей сохранятся.'),status,body);
    let employees;
    try{
      const data=await call('employees');
      if(!Array.isArray(data?.items)||!data.items.every(x=>hasName(x)&&[true,false,1,0].includes(x.enabled))){
        throw new Error('Не удалось проверить список сотрудников.');
      }
      employees=data.items;
    }catch(e){
      readFailure(status,e,showTaskTransfer);
      return;
    }
    const label=u=>(u.full_name && u.full_name!==u.name ? u.full_name+' · ' : '')+u.name+(u.enabled?'':' (отключён)');
    const staffOptions=[['','Выберите сотрудника'],...employees.map(u=>[u.name,label(u)])];
    const from=input('От кого','source','',staffOptions,true);
    const to=input('Кому','target','',[['','Выберите получателя']],true);
    const source=from.querySelector('select'),target=to.querySelector('select');
    const preview=button('Показать задачи',review,'sc-primary');
    const result=el('div',undefined,'sc-stack');
    const refresh=button('Обновить сотрудников',showTaskTransfer);
    const panel=append(el('div',undefined,'sc-panel'),append(el('div',undefined,'sc-form-grid'),from,to),
      append(el('div',undefined,'sc-actions'),preview,refresh));
    body.append(panel,status,result);
    let busy=false;
    function lock(value){
      busy=value;
      source.disabled=busy;
      target.disabled=busy||!source.value;
      preview.disabled=busy||!source.value||!target.value;
      refresh.disabled=busy;
      panel.setAttribute('aria-busy',String(busy));
    }
    function reset(){
      result.replaceChildren();
      preview.textContent='Показать задачи';
      status.className='';
      status.textContent=!employees.length?'В списке нет доступных сотрудников.':
        !source.value?'Можно выбрать и отключённого сотрудника.':
        target.options.length===1?'Нет другого активного сотрудника для передачи.':'';
      lock(false);
    }
    source.addEventListener('change',()=>{
      target.replaceChildren(new Option('Выберите получателя',''));
      for(const u of employees)if(u.enabled&&u.name!==source.value)target.append(new Option(label(u),u.name));
      reset();
    });
    target.addEventListener('change',reset);
    reset();

    async function review(){
      if(busy||!source.value||!target.value||source.value===target.value)return;
      const pair={source:source.value,target:target.value};
      lock(true);
      result.replaceChildren();
      status.className='';
      status.textContent='Проверяю открытые задачи…';
      try{
        const {items,total}=await call('preview',pair);
        if(!Number.isSafeInteger(total)||total<0||!Array.isArray(items)||items.length!==Math.min(50,total)||
            !items.every(t=>hasName(t)&&typeof t.title==='string'&&typeof t.modified==='string'&&t.modified)||
            new Set(items.map(t=>t.name)).size!==items.length){
          throw new Error('Список задач не подтверждён. Обновите его перед передачей.');
        }
        status.textContent=total?'К передаче показано '+items.length+' из '+total+'.':'Открытых задач нет.';
        if(!total)return;
        const tasks=el('ul',undefined,'sc-linked');
        tasks.setAttribute('aria-label','Открытые задачи для передачи');
        for(const t of items){
          tasks.append(append(el('li'),append(el('div',t.title),el('small',t.name+' · '+t.modified))));
        }
        const confirm=button('Передать задачи ('+items.length+')',()=>move(pair,items),'sc-primary');
        result.append(append(el('section',undefined,'sc-panel'),el('h2','Проверьте список'),tasks,
          append(el('div',undefined,'sc-actions'),confirm)));
      }catch(e){
        status.className='sc-error';
        status.textContent=e.message;
      }finally{
        lock(false);
        status.focus();
      }
    }
    async function move(pair,items){
      if(busy||pair.source!==source.value||pair.target!==target.value)return;
      if(!window.confirm('Передать задачи ('+items.length+') от '+pair.source+' сотруднику '+pair.target+'?'))return;
      lock(true);
      result.replaceChildren();
      status.textContent='Передаю задачи…';
      preview.textContent='Проверить оставшиеся задачи';
      try{
        const versions=items.map(({name,modified})=>({name,modified}));
        const {moved,already,conflicts,conflict_names=[]}=await call('transfer',{...pair,items:JSON.stringify(versions)});
        if(![moved,already,conflicts].every(n=>Number.isSafeInteger(n)&&n>=0)||moved+already+conflicts!==items.length||
            !Array.isArray(conflict_names)||conflict_names.length>conflicts||
            !conflict_names.every(id=>items.some(t=>t.name===id)))throw new Error('Ответ не подтверждён.');
        status.textContent='Передано задач — '+moved+'. Уже передано — '+already+'. Конфликтов — '+conflicts+'.';
        if(conflicts){
          status.className='sc-warning';
          result.append(el('p','Проверьте изменившиеся задачи перед повторной передачей.'+
            (conflict_names.length?' ID задач — '+conflict_names.join(', ')+'.':'')));
        }
      }catch(e){
        status.className='sc-error';
        status.textContent=e.message+' Проверьте оставшиеся задачи перед повторной передачей.';
      }finally{
        lock(false);
        status.focus();
      }
    }
  }

  const params = new URLSearchParams(location.search);
  if(params.get('tab')==='transfer'){
    void showTaskTransfer();
    return;
  }
  const messengers = messengerUI({request,nativeLink,errorNode,requestId,input,list,api,canCreate});
  if(params.get('tab')==='messengers'){
    void messengers.open(params.get('dialog'),params.get('message'));
    return;
  }
  if(['pipelines','leads','deals','dashboard'].includes(params.get('tab'))){
    void pipelines.refresh();
    return;
  }
  if(params.get('tab')==='fields'){
    showFieldSettings();
    return;
  }
  $('sc-new').hidden=!canCreate;if(canCreate)$('sc-new').addEventListener('click',()=>editCounterparty());
  if(['lead','deal'].includes(params.get('new'))){
    list.querySelector('h1').textContent = (params.get('new')==='lead'?'Создать лид':'Создать сделку')+' · Выберите контрагента';
  }
  const focus=new URLSearchParams(location.search).get('counterparty');if(focus&&focus.length<=140)void openDetail(focus,true);else void loadList();
})();
