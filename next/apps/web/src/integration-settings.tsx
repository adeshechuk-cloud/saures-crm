import React,{useEffect,useRef,useState} from 'react';
import {Card} from './ui';
import {ApiError} from './edit-snapshot';
import {useEditorGuard,type EditorGuardChange} from './editor-guard';
import type {CustomFieldsRequester} from './custom-fields';
import {providers,providerLabels,descriptions,slots,secretLabels,readInventory,readStaff,readEvents,eventLabel,startDraft,dirtyDraft,mismatchedSpeechSecret,saveBody,saveAck,checkAck,intentAck,archiveAck,type Account,type Inventory,type Staff,type Draft,type IntegrationEvent,type SecretChange} from './integration-settings-data';

const root='integrations/settings';
const localLabels={not_checked:'Настройки не проверены',complete:'Локальная проверка пройдена',incomplete:'Настройки неполные',unavailable:'Локальная проверка недоступна'} as const;
// Never present an arbitrary API error body on an editor handling write-only secrets.
function failure(e:unknown){
 if(e instanceof ApiError){
  if(e.status===400)return 'Настройки не прошли проверку формата. Проверьте поля и введите заменяемые секреты снова.';
  if(e.status===409)return 'Настройки или права изменились. Обновите список перед новой операцией.';
  if(e.status===401||e.status===403||e.status===404)return 'Доступ к настройкам не подтверждён.';
  if(e.status===503)return 'Операция недоступна; проверьте локальный ключ шифрования и повторите после обновления.';
 }
 return 'Результат операции не подтверждён. Обновите список; не повторяйте операцию вслепую.';
}
function StaffName({id,staff}:{id:string;staff:Staff[]|null}){
 const s=staff?.find(x=>x.id===id);
 return <>{s?s.name+' (ID '+id+')':'ID '+id+' (сотрудник отсутствует в списке доступных)'}</>;
}
function AccountForm({draft,setDraft,busy,locked,keyAvailable,staff,staffError,onSave,onCancel}:{draft:Draft;setDraft:(d:Draft)=>void;busy:boolean;locked:boolean;keyAvailable:boolean;staff:Staff[]|null;staffError:boolean;onSave:()=>void;onCancel:()=>void}){
 const d=draft,disabled=busy||locked,settings=d.settings;
 const change=(key:string,value:string|number)=>setDraft({...d,settings:{...settings,[key]:value}});
 function changeSecret(slot:string,value:SecretChange|undefined){const secrets={...d.secrets};if(value)secrets[slot]=value;else delete secrets[slot];setDraft({...d,secrets})}
 function toggleStaff(id:string,want:boolean){setDraft({...d,staff_user_ids:want?[...d.staff_user_ids,id]:d.staff_user_ids.filter(v=>v!==id)})}
 const replacing=Object.values(d.secrets).some(c=>c.op==='replace'),staffChanged=!!d.base&&(d.staff_user_ids.length!==d.base.staff_user_ids.length||d.staff_user_ids.some(id=>!d.base!.staff_user_ids.includes(id)));
 const missingStaff=staff===null&&staffChanged||staff!==null&&staffChanged&&d.staff_user_ids.some(id=>!staff.some(s=>s.id===id));
 return <form className="editor" data-integration-form={d.provider} onSubmit={e=>{e.preventDefault();if(!disabled&&saveBody(d)&&!missingStaff&&(!replacing||keyAvailable))onSave()}}>
  <h2>{d.base?'Изменить аккаунт':'Добавить аккаунт'} · {providerLabels[d.provider]}</h2>
  <p className="muted">Только синтетические настройки в демонстрационном контуре. Не вводите действующие пароли, токены или адреса реальных ящиков.</p>
  <label>Ключ аккаунта<input name="account_key" required maxLength={128} disabled={disabled||!!d.base} value={d.account_key} onChange={e=>setDraft({...d,account_key:e.target.value})}/></label>
  <label>Название аккаунта<input name="label" required maxLength={120} disabled={disabled} value={d.label} onChange={e=>setDraft({...d,label:e.target.value})}/></label>
  {d.provider==='email'&&<>
   <label>Адрес почты<input name="email" type="email" disabled={disabled} maxLength={254} value={settings.email} onChange={e=>change('email',e.target.value)}/></label>
   <fieldset disabled={disabled}><legend>Входящая почта IMAP (TLS)</legend>
    <label>Хост IMAP<input name="imap_host" maxLength={253} value={settings.imap_host} onChange={e=>change('imap_host',e.target.value)}/></label>
    <label>Порт IMAP<select name="imap_port" value={settings.imap_port} onChange={e=>change('imap_port',Number(e.target.value))}><option value={993}>993 · TLS</option></select></label>
    <label>Пользователь IMAP<input name="imap_username" autoComplete="off" maxLength={254} value={settings.imap_username} onChange={e=>change('imap_username',e.target.value)}/></label>
   </fieldset>
   <fieldset disabled={disabled}><legend>Исходящая почта SMTP (TLS)</legend>
    <label>Хост SMTP<input name="smtp_host" maxLength={253} value={settings.smtp_host} onChange={e=>change('smtp_host',e.target.value)}/></label>
    <label>Порт SMTP<select name="smtp_port" value={settings.smtp_port} onChange={e=>change('smtp_port',Number(e.target.value))}><option value={465}>465 · TLS</option><option value={587}>587 · STARTTLS</option></select></label>
    <label>Пользователь SMTP<input name="smtp_username" autoComplete="off" maxLength={254} value={settings.smtp_username} onChange={e=>change('smtp_username',e.target.value)}/></label>
   </fieldset>
  </>}
  {d.provider==='speechkit'&&<>
   <label>Тип авторизации<select name="auth_kind" disabled={disabled} value={settings.auth_kind} onChange={e=>change('auth_kind',e.target.value)}><option value="api_key">API-ключ</option><option value="iam_token">IAM-токен</option></select></label>
   <label>Folder ID (необязательно)<input name="folder_id" maxLength={128} disabled={disabled} value={settings.folder_id} onChange={e=>change('folder_id',e.target.value)}/></label>
  </>}
  <fieldset disabled={disabled}><legend>Секреты (только запись)</legend>
   {slots[d.provider].map(slot=>{const c=d.secrets[slot],present=d.base?.secret_presence[slot]??false;return <div key={slot} data-secret-slot={slot}>
    <p>{secretLabels[slot]} · {present?'Сохранён (скрыт)':'Не сохранён'}</p>
    <label>Действие: {secretLabels[slot]}<select name={slot+'_op'} value={c?.op??'keep'} onChange={e=>{const op=e.target.value;changeSecret(slot,op==='replace'?{op:'replace',value:''}:op==='clear'?{op:'clear'}:undefined)}}><option value="keep">Не изменять</option><option value="replace" disabled={!keyAvailable||d.provider==='speechkit'&&slot!==settings.auth_kind}>Заменить / установить</option><option value="clear">Удалить сохранённое значение</option></select></label>
    {c?.op==='replace'&&<label>Новое значение: {secretLabels[slot]}<input name={slot+'_value'} type="password" autoComplete="new-password" spellCheck={false} required maxLength={4096} value={c.value} onChange={e=>changeSecret(slot,{op:'replace',value:e.target.value})}/></label>}
    {c?.op==='clear'&&<small>Сохранённое значение будет удалено при сохранении.</small>}
   </div>})}
   {mismatchedSpeechSecret(d)&&<p role="alert">Для смены типа авторизации сначала выберите явное удаление сохранённого секрета другого типа.</p>}
   {!keyAvailable&&<p role="status">Локальный ключ шифрования недоступен. Установка новых секретов заблокирована.</p>}
  </fieldset>
  <fieldset disabled={disabled||staff===null}><legend>Назначенные сотрудники (локальная привязка)</legend>
   <p className="muted">Привязка не предоставляет доступ к CRM или внешнему аккаунту.</p>
   {staffError&&<p role="alert">Список сотрудников недоступен; существующие назначения сохраняются без изменений.</p>}
   {staff?.map(s=><label key={s.id}><input type="checkbox" name="staff_user_ids" value={s.id} checked={d.staff_user_ids.includes(s.id)} onChange={e=>toggleStaff(s.id,e.target.checked)}/>{s.name} · ID {s.id}</label>)}
   {d.staff_user_ids.filter(id=>!staff?.some(s=>s.id===id)).map(id=><label key={id}><input type="checkbox" checked onChange={()=>toggleStaff(id,false)}/>ID {id} (недоступен для новых назначений)</label>)}
   {staff?.length===0&&<p>Нет доступных сотрудников.</p>}
  </fieldset>
  {missingStaff&&<p role="alert">При изменении назначений выберите только доступных сотрудников или снимите недоступные назначения.</p>}
  {!saveBody(d)&&!locked&&<p className="muted">Укажите ключ и название аккаунта, корректные адреса, параметры и значения выбранных замен.</p>}
  {locked&&<p role="alert">Повторное сохранение заблокировано до обновления списка. Введённые секреты удалены из формы.</p>}
  <div className="inline"><button className="primary" disabled={disabled||!saveBody(d)||!dirtyDraft(d)||missingStaff||replacing&&!keyAvailable}>Сохранить настройки</button><button type="button" disabled={busy} onClick={onCancel}>{locked?'Отменить черновик и обновить список':'Отмена'}</button></div>
 </form>
}
export function IntegrationSettings({request,token,onGuardChange,onBack}:{request:CustomFieldsRequester;token:string;onGuardChange:EditorGuardChange;onBack:()=>void}){
 const [inventory,setInventory]=useState<Inventory|null>(null),[staff,setStaff]=useState<Staff[]|null>(null),[staffError,setStaffError]=useState(false),[loading,setLoading]=useState(true),[rev,setRev]=useState(0),[busy,setBusy]=useState(false),[locked,setLocked]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[draft,setDraft]=useState<Draft|null>(null);
 const [history,setHistory]=useState<{account:Account;rows:IntegrationEvent[]|null;error:string}|null>(null),lock=useRef(false),pending=useRef<AbortController>();
 const confirmExit=useEditorGuard(!!draft&&dirtyDraft(draft)||locked,busy,onGuardChange,locked);
 useEffect(()=>{
  const a=new AbortController();setInventory(null);setStaff(null);setStaffError(false);setLoading(true);setError('');setHistory(null);
  Promise.all([
   request<unknown>(root,token,'GET',undefined,a.signal).then(raw=>{if(a.signal.aborted)return;const data=readInventory(raw);if(!data)throw Error('invalid_inventory');setInventory(data)}),
   request<unknown>(root+'/staff',token,'GET',undefined,a.signal).then(raw=>{if(a.signal.aborted)return;const data=readStaff(raw);if(!data)throw Error('invalid_staff');setStaff(data)}).catch(()=>{if(!a.signal.aborted)setStaffError(true)})
  ]).catch(e=>{if(!a.signal.aborted){setInventory(null);setError(failure(e))}}).finally(()=>{if(!a.signal.aborted)setLoading(false)});
  return ()=>a.abort();
 },[request,token,rev]);
 useEffect(()=>()=>pending.current?.abort(),[]);
 const disabled=busy||loading||locked||!!draft||!inventory;
 function refresh(){if(lock.current||!confirmExit())return;setDraft(null);setLocked(false);setNotice('');setRev(n=>n+1)}
 function update(a:Account){setInventory(old=>old?{...old,accounts:[...old.accounts.filter(x=>x.id!==a.id),a].sort((x,y)=>x.provider.localeCompare(y.provider)||x.account_key.localeCompare(y.account_key)||x.id.localeCompare(y.id,'en',{numeric:true}))}:null)}
 async function run(fn:(signal:AbortSignal)=>Promise<Account|null>,success:string,form=false){
  if(lock.current||locked)return;
  const a=new AbortController();pending.current=a;lock.current=true;setBusy(true);setError('');setNotice('');setHistory(null);
  try{
   const result=await fn(a.signal);if(a.signal.aborted)return;
   if(!result)throw Error('invalid_ack');
   update(result);if(form)setDraft(null);setNotice(success);
  }catch(e){if(!a.signal.aborted){setError(failure(e));if(form)setDraft(old=>old?{...old,secrets:{}}:null);if(!(form&&e instanceof ApiError&&e.status===400))setLocked(true);if(e instanceof ApiError&&(e.status===401||e.status===403))setInventory(null)}}
  finally{lock.current=false;if(!a.signal.aborted)setBusy(false)}
 }
 function save(){
  const d=draft;if(lock.current||locked||!d||!inventory||!dirtyDraft(d))return;const body=saveBody(d);if(!body)return;
  if(Object.values(d.secrets).some(c=>c.op==='replace')&&!inventory.key_available)return;
  // Only the transient request body contains plaintext. Clear controlled password
  // inputs as soon as the command is dispatched; receipt checks only need ops.
  const expected:Draft={...d,secrets:Object.fromEntries(Object.entries(d.secrets).map(([k,c])=>[k,c.op==='replace'?{op:'replace',value:''}:{op:'clear'}]))};
  setDraft({...d,secrets:{}});
  void run(async signal=>{const result=saveAck(await request<unknown>(root+(expected.base?'/'+encodeURIComponent(expected.base.id):''),token,expected.base?'PATCH':'POST',body,signal),expected);return result&&!expected.base&&inventory.accounts.some(a=>a.id===result.id||a.provider===result.provider&&a.account_key===result.account_key)?null:result},'Настройки сохранены. Внешнее подключение не проверено; требуется новая локальная проверка.',true);
 }
 function check(a:Account){if(disabled||!a.active)return;void run(async signal=>checkAck(await request<unknown>(root+'/'+a.id+'/check',token,'POST',{revision:a.revision},signal),a),'Результат локальной проверки обновлён. Проверки внешнего сервиса не было.')}
 function intent(a:Account,want:boolean){if(disabled||!a.active||want&&(a.local_check.status!=='complete'||a.local_check.revision!==a.revision)||want===a.enabled_requested)return;if(want&&!window.confirm('Зафиксировать запрос будущего включения? Внешнее подключение останется отключено.'))return;void run(async signal=>intentAck(await request<unknown>(root+'/'+a.id+'/intent',token,'POST',{revision:a.revision,enabled_requested:want},signal),a,want),want?'Запрос включения сохранён. Внешнее подключение отключено.':'Запрос включения отменён.')}
 function archive(a:Account,clear:boolean){if(disabled||!a.active||!window.confirm(clear?'Архивировать аккаунт и удалить его секреты из текущей базы? В ранее созданных зашифрованных резервных копиях они могут сохраниться.':'Архивировать аккаунт с сохранением зашифрованных секретов?'))return;void run(async signal=>archiveAck(await request<unknown>(root+'/'+a.id+'/archive',token,'POST',{revision:a.revision,clear_secrets:clear},signal),a,false,clear),clear?'Аккаунт архивирован, секреты удалены из текущей базы.':'Аккаунт архивирован, секреты сохранены.')}
 function restore(a:Account){if(disabled||a.active||!window.confirm('Восстановить настройки аккаунта без включения внешнего подключения?'))return;void run(async signal=>archiveAck(await request<unknown>(root+'/'+a.id+'/restore',token,'POST',{revision:a.revision},signal),a,true),'Аккаунт восстановлен. Требуется новая локальная проверка.')}
 async function openHistory(account:Account){
  if(disabled||lock.current)return;const a=new AbortController();pending.current=a;lock.current=true;setBusy(true);setHistory({account,rows:null,error:''});
  try{const rows=readEvents(await request<unknown>(root+'/'+account.id+'/events',token,'GET',undefined,a.signal));if(a.signal.aborted)return;if(!rows)throw Error('invalid_events');setHistory({account,rows,error:''})}catch(e){if(!a.signal.aborted)setHistory({account,rows:null,error:failure(e)})}finally{lock.current=false;if(!a.signal.aborted)setBusy(false)}
 }
 return <main data-integration-settings><div className="workspace-head"><div><h1>Интеграции</h1><p className="muted">Настройки коммуникаций · SAURES CRM</p></div><button type="button" disabled={busy} onClick={onBack}>К настройкам</button></div>
  <aside role="status">Внешние подключения отключены: подключение провайдеров не реализовано и не допущено в текущем демонстрационном контуре. Сохранение, локальная проверка и запрос включения не создают сетевого соединения с провайдером, не выполняют вход в его аккаунт, звонки или отправку сообщений. Только синтетические данные.</aside>
  <div className="workspace-toolbar"><button type="button" disabled={busy||loading} onClick={refresh}>Обновить список аккаунтов</button>{inventory&&<p>Ключ шифрования: {inventory.key_available?'локально доступен':'недоступен'}</p>}</div>
  {loading&&<p role="status">Загрузка настроек…</p>}{error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}{locked&&<p role="alert">Для новой операции необходимо обновить список. Повтор не выполняется автоматически.</p>}
  {providers.map(p=><section key={p} data-integration-provider={p}><Card title={providerLabels[p]}><p>{descriptions[p]}</p><button type="button" disabled={disabled} onClick={()=>{setHistory(null);setDraft(startDraft(p));setError('');setNotice('')}}>Добавить аккаунт</button>
   {inventory&&inventory.accounts.filter(a=>a.provider===p).length===0&&<p>Сохранённых аккаунтов нет.</p>}
   {inventory?.accounts.filter(a=>a.provider===p).map(a=><article key={a.id} className="editor" data-integration-id={a.id} data-account-key={a.account_key}><h3>{a.label}</h3><p>Ключ аккаунта: {a.account_key} · ID {a.id}</p>
    <p>{a.active?'Активная конфигурация':'Архив'} · {localLabels[a.local_check.status]} · Подключение не проверено</p><p>Внешнее подключение: отключено. Запрос будущего включения: {a.enabled_requested?'да':'нет'}.</p>
    <dl className="record-dl">{a.provider==='email'&&<><div><dt>Адрес</dt><dd>{a.settings.email||'Не заполнено'}</dd></div><div><dt>IMAP</dt><dd>{a.settings.imap_host||'Не заполнено'} : {a.settings.imap_port}</dd></div><div><dt>SMTP</dt><dd>{a.settings.smtp_host||'Не заполнено'} : {a.settings.smtp_port}</dd></div></>}{a.provider==='speechkit'&&<div><dt>Авторизация</dt><dd>{a.settings.auth_kind==='api_key'?'API-ключ':'IAM-токен'}{a.settings.folder_id?' · Folder ID '+a.settings.folder_id:''}</dd></div>}
     {slots[a.provider].map(k=><div key={k}><dt>{secretLabels[k]}</dt><dd>{a.secret_presence[k]?'Сохранён (скрыт)':'Не сохранён'}</dd></div>)}
    </dl><p>Назначенные сотрудники: {a.staff_user_ids.length?a.staff_user_ids.map(id=><React.Fragment key={id}><StaffName id={id} staff={staff}/>; </React.Fragment>):'Нет'}. Только локальная привязка.</p>
    <div className="inline">{a.active?<><button disabled={disabled} type="button" onClick={()=>{setDraft(startDraft(p,a));setHistory(null);setNotice('');setError('')}}>Изменить настройки</button><button disabled={disabled} type="button" onClick={()=>check(a)}>Проверить настройки локально</button>{a.enabled_requested?<button disabled={disabled} type="button" onClick={()=>intent(a,false)}>Отменить запрос включения</button>:<button disabled={disabled||a.local_check.status!=='complete'||a.local_check.revision!==a.revision||!inventory?.key_available} type="button" onClick={()=>intent(a,true)}>Запросить включение (не подключает)</button>}<button disabled={disabled} type="button" onClick={()=>archive(a,false)}>В архив (сохранить секреты)</button><button disabled={disabled} type="button" onClick={()=>archive(a,true)}>В архив (удалить секреты)</button></>:<button disabled={disabled} type="button" onClick={()=>restore(a)}>Восстановить</button>}<button disabled={disabled} type="button" onClick={()=>void openHistory(a)}>История настроек</button></div>
   </article>)}
   {draft&&draft.provider===p&&inventory&&<AccountForm draft={draft} setDraft={setDraft} busy={busy} locked={locked} keyAvailable={inventory.key_available} staff={staff} staffError={staffError} onSave={save} onCancel={()=>{if(confirmExit()){setDraft(null);if(locked){setLocked(false);setRev(n=>n+1)}}}}/>}
  </Card></section>)}
  {history&&<section className="editor" data-integration-history={history.account.id}><h2>История настроек · {history.account.label}</h2><p className="muted">Последние 50 локальных событий, без содержимого секретов.</p>{history.error?<p role="alert">{history.error}</p>:history.rows===null?<p role="status">Загрузка истории…</p>:history.rows.length?<div className="table"><table><thead><tr><th>Дата (UTC)</th><th>Действие</th><th>Сотрудник</th></tr></thead><tbody>{history.rows.map(e=><tr key={e.id}><td>{e.created_at}</td><td>{eventLabel(e.action)}</td><td>ID {e.actor_id}</td></tr>)}</tbody></table></div>:<p>Сохранённых событий нет.</p>}<button type="button" disabled={busy} onClick={()=>setHistory(null)}>Закрыть историю</button></section>}
 </main>
}
