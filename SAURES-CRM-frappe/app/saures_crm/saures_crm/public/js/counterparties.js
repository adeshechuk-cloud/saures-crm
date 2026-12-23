/* Authenticated same-origin SAURES bridge, not a second sales CRM. */
(() => {
  'use strict';
  const root = document.getElementById('saures-counterparties');
  if (!root) return;
  const $ = (id) => document.getElementById(id);
  const api = 'saures_crm.counterparty.api.';
  const csrf = root.dataset.csrf;
  // Keep the session token out of subsequent DOM rendering and all URLs.
  delete root.dataset.csrf;
  const canCreate = root.dataset.create === '1', canCRM = root.dataset.crm === '1';
  const kinds = ['Физлицо', 'ИП', 'Организация'];
  const kindLabel = (k) => k === 'Физлицо' ? 'Физическое лицо' : k;
  const labels = {display_name:'Название / имя', kind:'Тип', legal_name:'Юридическое наименование', inn:'ИНН', kpp:'КПП', ogrn:'ОГРН / ОГРНИП', city:'Город', phone:'Телефон', email:'Электронная почта'};
  const fields = Object.keys(labels);
  const list = $('sc-list'), detail = $('sc-detail'), card = $('sc-card'), rows = $('sc-rows');
  let page = 1, nextPage = null, activeQuery = '', activeKind = '', listAbort, detailAbort, formState = null, currentName = null;
  const el = (tag, text, cls) => {const e=document.createElement(tag); if (text !== undefined) e.textContent=String(text); if(cls)e.className=cls; return e;};
  const append = (parent, ...children) => {parent.append(...children);return parent;};
  const button = (text, fn, cls) => {const b=el('button',text,cls);b.type='button';b.addEventListener('click',fn);return b;};
  const link = (href, text) => {const a=el('a',text);a.href=href;return a;};
  const nativeLink = (type,id,text) => link((canCRM?'/crm/'+type:'/desk/'+({leads:'crm-lead',deals:'crm-deal',organizations:'crm-organization',contacts:'contact'}[type]))+'/'+encodeURIComponent(id),text);
  const hasName = (x) => !!x && typeof x.name === 'string' && x.name.length>0 && x.name.length<=140;
  const obj = (x) => x && typeof x==='object' && !Array.isArray(x);
  const rowOK = (x) => hasName(x) && typeof x.display_name==='string' && x.display_name.trim() && kinds.includes(x.kind) && typeof x.modified==='string' && x.modified.length>0 && fields.every(k=>typeof x[k]==='string'||x[k]===null);
  const showValue = (x) => x === '' || x === null || x === undefined ? '—' : String(x);
  class RequestError extends Error {constructor(message,status=0){super(message);this.status=status;}}
  const failureText = (status) => status===401?'Сессия истекла. Войдите заново.':status===403?'Недостаточно прав либо сессия истекла.':status===404?'Запись недоступна или не существует.':status===409?'Запись изменилась или возник конфликт. Обновите карточку.':status===417||status===400?'Сервер отклонил данные. Проверьте обязательные поля, реквизиты, связи и допустимые значения.':status?'Запрос не выполнен (HTTP '+status+').':'Сервер не подтвердил результат запроса.';
  async function request(method,args={},post=false,signal=undefined) {
    if (!/^[a-zA-Z0-9_.]+$/.test(method)) throw new Error('Недопустимый метод.');
    const path='/api/method/'+method;
    const headers={'Accept':'application/json'};
    if(post){if(!csrf)throw new RequestError('Нет токена сессии, перезагрузите страницу.',403);headers['Content-Type']='application/json';headers['X-Frappe-CSRF-Token']=csrf;}
    const query=new URLSearchParams(Object.entries(args).filter(([,v])=>v!==undefined&&v!==null).map(([k,v])=>[k,typeof v==='object'?JSON.stringify(v):String(v)]));
    let r;
    try {r=await fetch(post?path:path+'?'+query.toString(),{method:post?'POST':'GET',headers,credentials:'same-origin',cache:'no-store',redirect:'error',signal,...(post?{body:JSON.stringify(args)}:{})});}
    catch(e){if(signal?.aborted)throw e;throw new RequestError(failureText(0));}
    if(!r.ok)throw new RequestError(failureText(r.status),r.status);
    let json;try{json=await r.json();}catch{throw new RequestError(failureText(0));}
    if(!obj(json)||!Object.hasOwn(json,'message'))throw new RequestError(failureText(0));
    return json.message;
  }
  function errorNode(message){const p=el('p',message,'sc-error');p.setAttribute('role','alert');return p;}
  function canLeave(){if(formState?.busy){window.alert('Дождитесь сохранения.');return false;}return !(formState?.dirty||formState?.uncertain)||window.confirm(formState.uncertain?'Результат сохранения не подтверждён. Перед повтором найдите запись в реестре. Выйти?':'Есть несохранённые изменения. Выйти без сохранения?');}
  window.addEventListener('beforeunload',(e)=>{if(formState?.busy||formState?.dirty||formState?.uncertain){e.preventDefault();e.returnValue='';}});
  function setQueryName(name){const url=new URL(location.href);if(name)url.searchParams.set('counterparty',name);else url.searchParams.delete('counterparty');history.replaceState(null,'',url.pathname+url.search);}
  function setListBusy(busy){$('sc-prev').disabled=busy||page===1;$('sc-next').disabled=busy||nextPage===null;$('sc-new').disabled=busy;}
  async function loadList(){
    listAbort?.abort();const a=new AbortController();listAbort=a;rows.replaceChildren();nextPage=null;setListBusy(true);
    $('sc-list-status').className='';$('sc-list-status').textContent='Загрузка реестра…';$('sc-page').textContent='Страница '+page;
    try{
      const response=await request(api+'list_counterparties',{q:activeQuery,kind:activeKind||undefined,page},false,a.signal);
      if(!obj(response)||!Array.isArray(response.rows)||response.rows.length>50||!response.rows.every(rowOK)||!(response.next_page===null||response.next_page===page+1))throw new Error('Формат списка не подтверждён.');
      if(a.signal.aborted)return;
      nextPage=response.next_page;
      for(const row of response.rows){const tr=el('tr');const b=button(row.display_name,()=>openDetail(row.name));const cell=append(el('td'),b,el('small',row.name,'sc-id'));append(tr,cell,el('td',kindLabel(row.kind)),el('td',showValue(row.inn)),el('td',showValue(row.city)),el('td',[row.phone,row.email].filter(Boolean).join(' · ')||'—'));rows.append(tr);}
      $('sc-list-status').textContent=response.rows.length?`Записей на странице: ${response.rows.length}`:'Нет доступных записей по текущему фильтру.';
    }catch(e){if(!a.signal.aborted){$('sc-list-status').className='sc-error';$('sc-list-status').textContent=e.message;}}
    finally{if(!a.signal.aborted)setListBusy(false);}
  }
  function showRegistry(){if(!canLeave())return;detailAbort?.abort();formState=null;currentName=null;setQueryName(null);detail.hidden=true;list.hidden=false;void loadList();}
  $('sc-back').addEventListener('click',showRegistry);
  $('sc-search').addEventListener('submit',(e)=>{e.preventDefault();activeQuery=$('sc-q').value.trim();activeKind=$('sc-kind').value;page=1;void loadList();});
  $('sc-kind').addEventListener('change',()=>{$('sc-search').requestSubmit();});
  $('sc-reset').addEventListener('click',()=>{$('sc-q').value='';$('sc-kind').value='';$('sc-search').requestSubmit();});
  $('sc-prev').addEventListener('click',()=>{if(page>1){page--;void loadList();}});
  $('sc-next').addEventListener('click',()=>{if(nextPage!==null){page=nextPage;void loadList();}});
  function dataPanel(title,entries){const section=el('section',undefined,'sc-panel');const dl=el('dl',undefined,'sc-fields');for(const [label,value] of entries)append(dl,append(el('div'),el('dt',label),el('dd',showValue(value))));return append(section,el('h2',title),dl);}
  function relationPanel(title,items,type,nameField,second,action){const section=el('section',undefined,'sc-panel');const ul=el('ul',undefined,'sc-linked');for(const row of items){const name=nameField(row)||row.name;const item=append(el('div'),nativeLink(type,row.name,name),el('small',row.name));const extra=second(row);if(extra)item.append(el('small',extra));ul.append(append(el('li'),item));}append(section,el('h2',title),items.length?ul:el('p','Нет доступных связанных записей.'));if(action)section.append(action);return section;}
  function cardShell(cp){const header=el('header',undefined,'sc-card-head');const meta=append(el('div',undefined,'sc-meta'),el('span',kindLabel(cp.kind),'sc-pill'),el('small',cp.name));if(cp.city)meta.append(el('span',cp.city));append(header,append(el('div'),el('h1',cp.display_name),meta));return header;}
  function renderDetail(d){
    const cp=d.counterparty;formState=null;card.replaceChildren();const head=cardShell(cp),actions=el('div',undefined,'sc-actions');
    if(d.can_write===true)actions.append(button('Изменить контрагента',()=>editCounterparty(cp),'sc-primary'));
    actions.append(button('Обновить',()=>openDetail(cp.name)));head.append(actions);
    const left=el('div',undefined,'sc-stack'),right=el('div',undefined,'sc-stack');
    left.append(dataPanel('Основные данные',fields.filter(k=>k!=='kind'&&k!=='display_name').map(k=>[labels[k],cp[k]])));
    const native=el('section',undefined,'sc-panel');native.append(el('h2','Связанные исходные записи'));
    if(d.can_open_organization===true&&typeof cp.native_organization==='string'&&cp.native_organization)native.append(append(el('p'),nativeLink('organizations',cp.native_organization,'Карточка организации · '+cp.native_organization)));
    if(d.can_open_contact===true&&typeof cp.native_contact==='string'&&cp.native_contact)native.append(append(el('p'),nativeLink('contacts',cp.native_contact,'Основной контакт · '+cp.native_contact)));
    if(d.can_open_organization!==true&&d.can_open_contact!==true)native.append(el('p','Нет доступных исходных записей.'));
    left.append(native,relationPanel('Контактные лица',d.contacts,'contacts',r=>[r.first_name,r.last_name].filter(Boolean).join(' '),r=>[r.mobile_no||r.phone,r.email_id].filter(Boolean).join(' · '),d.can_create_contact===true?button('Добавить контакт',()=>linkedForm(cp,'contact')):null));
    right.append(relationPanel('Лиды',d.leads,'leads',r=>r.lead_name,r=>r.status,d.can_create_lead===true?button('Создать лид',()=>linkedForm(cp,'lead'),'sc-primary'):null),relationPanel('Сделки',d.deals,'deals',r=>r.name,r=>r.status,d.can_create_deal===true?button('Создать сделку',()=>linkedForm(cp,'deal'),'sc-primary'):null));
    const history=el('section',undefined,'sc-panel');append(history,el('h2','История взаимодействий'),el('p','История конкретного лида или сделки открывается в его штатной карточке CRM. Общая лента контрагента ещё не подключена.'),el('p','MAX, Telegram и WestCall: подключения не подтверждены.','sc-warning'));right.append(history);
    append(card,head,append(el('div',undefined,'sc-columns'),left,right));card.append(el('p','До '+d.limit+' связанных записей каждого типа, доступных по правам.','sc-note'));
  }
  async function openDetail(name,skipGuard=false){
    if(!skipGuard&&!canLeave())return;listAbort?.abort();detailAbort?.abort();const a=new AbortController();detailAbort=a;formState=null;currentName=name;setQueryName(name);list.hidden=true;detail.hidden=false;card.replaceChildren(el('p','Загрузка карточки…'));
    try{const d=await request(api+'get_counterparty',{name},false,a.signal);if(!obj(d)||!rowOK(d.counterparty)||d.counterparty.name!==name||!['contacts','leads','deals'].every(k=>Array.isArray(d[k])&&d[k].length<=50&&d[k].every(hasName))||!Number.isInteger(d.limit)||d.limit<1||d.limit>50)throw new Error('Сервер не подтвердил карточку.');if(!a.signal.aborted)renderDetail(d);}
    catch(e){if(!a.signal.aborted)card.replaceChildren(errorNode(e.message),button('Повторить загрузку',()=>openDetail(name)));}
  }
  function input(label,name,value='',options=null,required=false,readonly=false){const wrap=el('label',label);const control=el(options?'select':'input');control.name=name;control.required=required;if(options){for(const [key,text] of options){const o=el('option',text);o.value=key;control.append(o);}}else{control.type=name==='email'?'email':'text';control.maxLength=['inn','kpp','ogrn'].includes(name)?15:name==='phone'?32:140; if(['inn','kpp','ogrn'].includes(name))control.inputMode='numeric';}
    control.value=value??'';if(readonly)options?control.disabled=true:control.readOnly=true;wrap.append(control);return wrap;
  }
  function formContainer(title,cancel,submit,build){
    const form=el('form',undefined,'sc-panel sc-form');const section=el('div',undefined,'sc-form-grid'),notice=el('p','');notice.setAttribute('role','alert');const state={dirty:false,busy:false,uncertain:false};formState=state;const submitButton=el('button','Сохранить','sc-primary');submitButton.type='submit';const cancelButton=button('Отмена',()=>{if(canLeave()){formState=null;cancel();}});
    const help=build(section,submitButton);append(form,el('h1',title),section);if(help)form.append(help);append(form,notice,append(el('div',undefined,'sc-actions'),submitButton,cancelButton));
    form.addEventListener('input',()=>{state.dirty=true;});form.addEventListener('change',()=>{state.dirty=true;});
    form.addEventListener('submit',async(e)=>{e.preventDefault();if(state.busy||state.uncertain||submitButton.disabled||!form.reportValidity())return;state.busy=true;const values=Object.fromEntries(new FormData(form));const controls=Array.from(form.elements);const disabled=controls.map(c=>c.disabled);controls.forEach(c=>c.disabled=true);notice.className='';notice.textContent='Сохранение…';
      try{await submit(values);formState=null;}
      catch(err){if(!form.isConnected)return;const conflict=err.status===409;state.uncertain=!(err instanceof RequestError)||err.status===0||err.status>=500||conflict;notice.className='sc-error';notice.textContent=err.message+(state.uncertain?' Повтор сохранения заблокирован. Отмените форму и проверьте реестр перед новой операцией.':'');}
      finally{state.busy=false;if(form.isConnected){controls.forEach((c,i)=>c.disabled=disabled[i]);if(state.uncertain)submitButton.disabled=true;}}
    });return form;
  }
  function editCounterparty(cp=null){
    if(!canLeave())return;listAbort?.abort();detailAbort?.abort();list.hidden=true;detail.hidden=false;currentName=cp?.name??null;setQueryName(currentName);
    const form=formContainer(cp?'Редактирование контрагента':'Новый контрагент',()=>cp?void openDetail(cp.name,true):showRegistry(),async(values)=>{
      const data=Object.fromEntries(fields.map(k=>[k,k==='kind'&&cp?cp.kind:String(values[k]??'').trim()]));const args=cp?{name:cp.name,expected_modified:cp.modified,data}:{data};
      const saved=await request(api+(cp?'update_counterparty':'create_counterparty'),args,true);if(!rowOK(saved)||cp&&saved.name!==cp.name||saved.kind!==data.kind||fields.some(k=>(saved[k]??'')!==data[k]))throw new RequestError('Сервер не подтвердил сохранение.');await openDetail(saved.name,true);
    },grid=>{for(const k of fields){grid.append(input(labels[k],k,cp?.[k]??(k==='kind'?'Организация':''),k==='kind'?kinds.map(v=>[v,kindLabel(v)]):null,k==='display_name'||k==='kind',k==='kind'&&!!cp));}const kind=grid.querySelector('[name=kind]'), legal=grid.querySelector('[name=legal_name]'), inn=grid.querySelector('[name=inn]'), kpp=grid.querySelector('[name=kpp]'), ogrn=grid.querySelector('[name=ogrn]'); const applyKind=()=>{const v=kind.value;legal.required=v!=='Физлицо'; inn.pattern=v==='Организация'?'[0-9]{10}':'[0-9]{12}';kpp.pattern=v==='Организация'?'[0-9]{9}':'';ogrn.pattern=v==='Организация'?'[0-9]{13}':v==='ИП'?'[0-9]{15}':'';kpp.setCustomValidity(v!=='Организация'&&kpp.value?'КПП допустим только для организации. Очистите поле.':'');ogrn.setCustomValidity(v==='Физлицо'&&ogrn.value?'ОГРН/ОГРНИП не применяется к физическому лицу. Очистите поле.':'');};kind.addEventListener('change',applyKind);kpp.addEventListener('input',applyKind);ogrn.addEventListener('input',applyKind);applyKind();return el('p','Юридическое наименование обязательно для ИП и организации. ИНН/КПП/ОГРН указываются только при наличии подтверждённых данных. Тип сохранённой записи не меняется.','sc-note');});card.replaceChildren(form);
  }
  function linkedForm(cp,type){
    if(!canLeave())return;const label={lead:'лид',deal:'сделку',contact:'контакт'}[type];
    let stageSelect,statusReady=type==='contact';
    const form=formContainer('Создать '+label,()=>void openDetail(cp.name,true),async(values)=>{
      if(type!=='contact'&&!statusReady)throw new RequestError('Стадии не загружены.',400);let args={counterparty:cp.name};
      if(type==='contact')Object.assign(args,{first_name:String(values.first_name??'').trim(),last_name:String(values.last_name??'').trim(),phone:String(values.phone??'').trim(),email:String(values.email??'').trim()});
      else {args.status=values.status;if(type==='lead')args.first_name=String(values.first_name??'').trim();}
      const saved=await request(api+'create_'+type,args,true);if(!hasName(saved))throw new RequestError('Сервер не подтвердил создание.');
      formState=null;card.replaceChildren(el('p','Запись создана.'),nativeLink(type==='lead'?'leads':type==='deal'?'deals':'contacts',saved.name,'Открыть штатную карточку'),button('Вернуться к контрагенту',()=>openDetail(cp.name,true)));
    },(grid,submitButton)=>{
      grid.append(input('Контрагент','counterparty_display',cp.display_name+' · '+cp.name,null,false,true));
      if(type!=='deal')grid.append(input('Имя','first_name','',null,true));
      if(type==='contact')grid.append(input('Фамилия','last_name'),input('Телефон','phone'),input('Почта','email'));
      else{const wrap=input('Начальный этап','status','',[['','Загрузка этапов…']],true);stageSelect=wrap.querySelector('select');stageSelect.disabled=true;submitButton.disabled=true;grid.append(wrap);const doctype=type==='lead'?'CRM Lead Status':'CRM Deal Status';
        request('frappe.client.get_list',{doctype,fields:['name','type','position'],filters:[['type','in',['Open','Ongoing','On Hold']]],order_by:'position asc, name asc',limit_page_length:100}).then(r=>{if(!form.isConnected)return;if(!Array.isArray(r)||!r.every(x=>hasName(x)&&['Open','Ongoing','On Hold'].includes(x.type)))throw new Error('Список этапов не подтверждён.');stageSelect.replaceChildren(el('option','Выберите этап'));stageSelect.firstChild.value='';for(const row of r){const option=el('option',row.name);option.value=row.name;stageSelect.append(option);}if(r.length){stageSelect.disabled=false;submitButton.disabled=false;statusReady=true;}else{stageSelect.firstChild.textContent='Нет доступных начальных этапов';}}).catch(()=>{if(form.isConnected)stageSelect.firstChild.textContent='Этапы недоступны. Отмените и повторите.';});}
      return el('p','Будет создана связанная запись с выбранным контрагентом. Ответственного и допустимость связи проверяет сервер.','sc-note');
    });card.replaceChildren(form);
  }
  $('sc-new').hidden=!canCreate;if(canCreate)$('sc-new').addEventListener('click',()=>editCounterparty());
  const focus=new URLSearchParams(location.search).get('counterparty');if(focus&&focus.length<=140)void openDetail(focus,true);else void loadList();
})();
