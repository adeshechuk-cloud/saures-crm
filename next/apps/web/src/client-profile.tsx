import React,{useEffect,useRef,useState} from 'react';
import {Card} from './ui';
import {RecordCustomFields,type CustomFieldsRequester} from './custom-fields';
import {useEditorGuard,type EditorGuardChange} from './editor-guard';
import {ApiError} from './edit-snapshot';
import {RequiredFields,useRequiredFields} from './required-fields';
import {isId,nextRevision} from './custom-fields-data';
const contactFields=[['name','ФИО'],['position','Должность'],['phone','Телефон'],['email','Электронная почта'],['messenger','Мессенджер'],['notes','Комментарий']] as const;
const legalFields=[['legal_name','Юридическое наименование'],['inn','ИНН'],['kpp','КПП'],['ogrn','ОГРН / ОГРНИП'],['legal_address','Юридический адрес']] as const;
type ContactFields=Record<typeof contactFields[number][0],string>;
type LegalFields=Record<typeof legalFields[number][0],string>;
export type Contact=ContactFields&{id:string;revision:string};
export type Requisites=LegalFields&{revision:string};
export type ProfileData={contacts:Contact[];requisites:Requisites|null;kind:string;truncated:boolean;details?:Record<string,string>|null;dealerDetails?:Record<string,string>|null};
const emptyContact:ContactFields={name:'',position:'',phone:'',email:'',messenger:'',notes:''};
function ContactGuard({busy,locked,onGuardChange}:{busy:boolean;locked:boolean;onGuardChange:EditorGuardChange}){useEditorGuard(true,busy,onGuardChange,locked);return null}
const emptyLegal:LegalFields={legal_name:'',inn:'',kpp:'',ogrn:'',legal_address:''};
const detailLabels:Record<string,string>={country:'Страна',region:'Регион',address:'Адрес',phone:'Телефон',
 email:'Электронная почта',messenger:'Мессенджер',website:'Сайт',source:'Источник',notes:'Примечания'};
function ImportedProfile({title,fields}:{title:string;fields?:Record<string,string>|null}){
 const entries=Object.entries(fields??{}).filter(([key,value])=>detailLabels[key]&&value);
 if(!entries.length)return null;
 return <Card title={title}><dl className="record-dl">{entries.map(([key,value])=>
  <div key={key}><dt>{detailLabels[key]}</dt><dd>{value}</dd></div>)}</dl></Card>;
}
export function ProfileSummary({data,onEdit,onArchive,customFields}:{data:ProfileData;onEdit?:(c:Contact)=>void;onArchive?:(c:Contact)=>void;customFields?:(c:Contact)=>React.ReactNode}){return <><ImportedProfile title="Реквизиты связи из SQLite" fields={data.details}/><ImportedProfile title="Контакты дилера из SQLite" fields={data.dealerDetails}/><Card title="Контактные лица">{data.truncated&&<p className="muted">Показаны первые 100 активных контактов.</p>}{data.contacts.length?<div className="profile-contacts">{data.contacts.map(c=><article className="profile-contact" data-contact-id={c.id} key={c.id}><h3>{c.name}</h3><p className="muted">{c.position||'Должность не указана'} · ID {c.id}</p><dl className="record-dl">{contactFields.slice(2).map(([k,label])=><div key={k}><dt>{label}</dt><dd>{c[k]||'—'}</dd></div>)}</dl>{customFields?.(c)}{onEdit&&onArchive&&<div className="inline"><button type="button" onClick={()=>onEdit(c)}>Редактировать</button><button type="button" onClick={()=>onArchive(c)}>В архив</button></div>}</article>)}</div>:<p className="muted">Контактные лица не добавлены.</p>}</Card><Card title="Реквизиты">{data.kind==='Физлицо'?<p className="muted">Для физического лица раздел не применяется.</p>:data.requisites?<dl className="record-dl">{legalFields.map(([k,label])=><div key={k}><dt>{label}</dt><dd>{data.requisites?.[k]||'—'}</dd></div>)}</dl>:<p className="muted">Реквизиты пока не заполнены.</p>}</Card></>}
type DuplicateResult={candidates:{id:string;name:string;city:string;reasons:string[]}[];truncated:boolean};
const reasonLabels:Record<string,string>={email:'Электронная почта',inn:'ИНН',phone:'Телефон'};
function DuplicateCheck({search,onOpen}:{search:(signal:AbortSignal)=>Promise<DuplicateResult>;onOpen:(id:string)=>void}){
 const [result,setResult]=useState<DuplicateResult>(),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const pending=useRef<AbortController>();
 useEffect(()=>()=>pending.current?.abort(),[]);
 const run=async()=>{
  if(pending.current)return;
  const controller=new AbortController();pending.current=controller;
  setBusy(true);setError('');setResult(undefined);
  try{
   const data=await search(controller.signal);
   if(!controller.signal.aborted)setResult(data);
  }catch(e){if(!controller.signal.aborted)setError((e as Error).message)}
  finally{pending.current=undefined;if(!controller.signal.aborted)setBusy(false)}
 };
 return <Card title="Возможные дубли">
  <button type="button" disabled={busy} onClick={()=>void run()}>{busy?'Проверка…':'Проверить совпадения'}</button>
  {error&&<p role="alert">{error}</p>}
  {result&&!result.candidates.length&&<p role="status">Совпадений среди доступных карточек нет.</p>}
  {result&&result.candidates.length>0&&<ul>{result.candidates.map(item=><li key={item.id}>
   <button type="button" onClick={()=>onOpen(item.id)}>{item.name}</button> · ID {item.id}{item.city?' · '+item.city:''} — {item.reasons.map(reason=>reasonLabels[reason]??reason).join(', ')}
  </li>)}</ul>}
  {result?.truncated&&<p>Показаны первые 50 совпадений.</p>}
 </Card>;
}
export function ClientProfile({clientId,token,onOpenDuplicate,request,onGuardChange}:{clientId:string;token:string;onOpenDuplicate:(id:string)=>void;request:CustomFieldsRequester;onGuardChange:EditorGuardChange}){
 const[data,setData]=useState<ProfileData|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[reload,setReload]=useState(0),[editor,setEditor]=useState<{id:string|null;revision:string;values:ContactFields}|null>(null),[legal,setLegal]=useState<{revision:string;values:LegalFields}|null>(null),[archive,setArchive]=useState<Contact|null>(null);
 const [contactLocked,setContactLocked]=useState(false),custom=useRequiredFields(request,token,editor?[{entity:'contact',...(editor.id?{id:editor.id}:{})}]:[]);
 const running=useRef(false);const root='clients/'+encodeURIComponent(clientId)+'/profile';
 async function api<T>(suffix='',method='GET',body?:unknown,signal?:AbortSignal):Promise<T>{const r=await fetch('/api/pilot/'+root+suffix,{method,signal,cache:'no-store',headers:{Authorization:'Bearer '+token,...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)})});const payload=await r.json().catch(()=>({}));if(!r.ok)throw new ApiError(r.status,typeof payload.code==='string'?payload.code:undefined,typeof payload.message==='string'?payload.message:'Ошибка API: '+r.status);return payload}
 useEffect(()=>{const a=new AbortController();setError('');setData(null);api<ProfileData>('','GET',undefined,a.signal).then(p=>{if(!a.signal.aborted)setData(p)}).catch(e=>{if(!a.signal.aborted)setError(String(e.message))});return()=>a.abort()},[clientId,token,reload]);
 async function save(suffix:string,method:string,body:unknown){if(running.current)return;running.current=true;setBusy(true);setError('');try{const result=await api<unknown>(suffix,method,body);if(editor){const c=result as Contact&{client_id:string;archived:string};if(!c||!isId(c.id)||c.client_id!==clientId||c.archived!=='0'||editor.id&&c.id!==editor.id||!nextRevision(editor.revision,c.revision)||!contactFields.every(([k])=>typeof c[k]==='string'))throw Error('Результат сохранения контакта не подтверждён.');}setEditor(null);setLegal(null);setArchive(null);setReload(v=>v+1)}catch(e){if(editor&&!(e instanceof ApiError&&e.status===400))setContactLocked(true);setError((e as Error).message)}finally{running.current=false;setBusy(false)}}
 if(!data)return <Card title="Контактные лица и реквизиты">{error?<><p role="alert">{error}</p><button onClick={()=>setReload(v=>v+1)}>Повторить загрузку</button></>:<p role="status">Загрузка…</p>}</Card>;
 const editing=!!editor||!!legal||!!archive;
 return <div className="client-profile">{editing&&<ContactGuard busy={busy} locked={contactLocked} onGuardChange={onGuardChange}/>}<p className="muted">Доступ: администратор и ответственный менеджер. Записи пока предназначены только для синтетических данных.</p><div className="inline"><button className="primary" disabled={editing||busy||data.contacts.length>=100} onClick={()=>{setError('');setContactLocked(false);setEditor({id:null,revision:'0',values:{...emptyContact}})}}>Добавить контакт</button>{data.kind!=='Физлицо'&&<button disabled={editing||busy} onClick={()=>{setError('');setLegal({revision:data.requisites?.revision??'0',values:Object.fromEntries(legalFields.map(([k])=>[k,data.requisites?.[k]??''])) as LegalFields})}}>Редактировать реквизиты</button>}<button disabled={busy} onClick={()=>{if(editing&&!window.confirm('Отменить несохранённые изменения и обновить данные?'))return;setContactLocked(false);setEditor(null);setLegal(null);setArchive(null);setReload(v=>v+1)}}>Обновить</button></div>{error&&<p role="alert">{error}</p>}
 {editor&&<form className="editor" onSubmit={e=>{e.preventDefault();if(busy||contactLocked||!custom.ready||!custom.values)return;const custom_fields=custom.values[0];void save(editor.id?'/contacts/'+editor.id:'/contacts',editor.id?'PATCH':'POST',editor.id?{revision:editor.revision,contact:editor.values,custom_fields}:{...editor.values,custom_fields})}}><h3>{editor.id?'Редактировать контакт':'Новый контакт'}</h3>{contactFields.map(([k,label])=><label key={k}>{label}{k==='notes'?<textarea disabled={busy||contactLocked} maxLength={2000} value={editor.values[k]} onChange={e=>setEditor({...editor,values:{...editor.values,[k]:e.target.value}})}/>:<input disabled={busy||contactLocked} required={k==='name'} type={k==='email'?'email':k==='phone'?'tel':'text'} maxLength={k==='email'?254:k==='phone'?40:250} value={editor.values[k]} onChange={e=>setEditor({...editor,values:{...editor.values,[k]:e.target.value}})}/>}</label>)}<RequiredFields model={custom} disabled={busy||contactLocked}/>{contactLocked&&<p role="alert">Сохранение не подтверждено; черновик сохранён. Обновите контакты перед новой попыткой.</p>}<div className="inline"><button className="primary" disabled={busy||contactLocked||!custom.ready}>Сохранить контакт</button><button type="button" disabled={busy} onClick={()=>{if(!window.confirm('Отменить черновик контакта?'))return;setEditor(null);setContactLocked(false);if(contactLocked)setReload(v=>v+1)}}>Отмена</button></div></form>}
 {legal&&<form className="editor" onSubmit={e=>{e.preventDefault();void save('/requisites','PUT',{revision:legal.revision,...legal.values})}}><h3>Реквизиты организации / ИП</h3>{legalFields.filter(([k])=>k!=='kpp'||data.kind!=='ИП').map(([k,label])=><label key={k}>{label}<input inputMode={['inn','kpp','ogrn'].includes(k)?'numeric':'text'} maxLength={k==='legal_name'?500:k==='legal_address'?1000:k==='inn'?12:k==='kpp'?9:15} value={legal.values[k]} onChange={e=>setLegal({...legal,values:{...legal.values,[k]:e.target.value}})}/></label>)}<p className="muted">Проверяются формат и контрольные цифры ИНН и ОГРН. Проверка по государственному реестру не выполняется.</p><div className="inline"><button className="primary" disabled={busy}>Сохранить реквизиты</button><button type="button" disabled={busy} onClick={()=>{if(window.confirm('Отменить изменения реквизитов?'))setLegal(null)}}>Отмена</button></div></form>}
 {archive&&<Card title="Архивирование контакта"><p>Убрать из активных контактов: {archive.name}?</p><div className="inline"><button disabled={busy} onClick={()=>void save('/contacts/'+archive.id+'/archive','POST',{revision:archive.revision})}>Подтвердить</button><button disabled={busy} onClick={()=>setArchive(null)}>Отмена</button></div></Card>}
 <DuplicateCheck key={clientId+'-'+reload} onOpen={onOpenDuplicate} search={signal=>api<DuplicateResult>('/duplicates','GET',undefined,signal)}/>
 <ProfileSummary data={data} customFields={c=><RecordCustomFields key={c.id} entity="contact" id={c.id} request={request} token={token} onGuardChange={onGuardChange} disabled={editing||busy} lazy/>} onEdit={editing?undefined:c=>{setContactLocked(false);setEditor({id:c.id,revision:c.revision,values:Object.fromEntries(contactFields.map(([k])=>[k,c[k]])) as ContactFields})}} onArchive={editing?undefined:setArchive}/></div>
}
