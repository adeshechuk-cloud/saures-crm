import React,{useEffect,useState} from 'react';
import {rubles} from '../../../packages/contracts';
type RequestFn=<T>(path:string,token?:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>;
type Row=Record<string,string>;
const tabs={orders:'Заказы',installations:'Монтаж',tickets:'Техподдержка',devices:'Оборудование'} as const;
const cols:Record<keyof typeof tabs,[string,string][]>= {orders:[['id','Номер'],['status','Статус'],['payment','Оплата'],['shipping','Доставка'],['total','Сумма'],['created','Дата']],installations:[['id','Номер'],['title','Заявка'],['status','Статус'],['created','Дата']],tickets:[['id','Номер'],['title','Обращение'],['status','Статус'],['created','Дата']],devices:[['id','Номер'],['serial','Серийный номер'],['model','Модель'],['installed','Установка']]};
export function CustomerLogin({request,onBack}:{request:RequestFn;onBack:()=>void}){const[session,setSession]=useState<{token:string;name:string}|null>(null),[login,setLogin]=useState(''),[password,setPassword]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);if(session)return <CustomerWorkspace request={request} session={session} onBack={()=>setSession(null)}/>;return <main><header><strong>SAURES Client</strong><button onClick={onBack}>Назад</button></header><aside>Демонстрационная версия. Только синтетические данные.</aside><form className="editor" onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');try{setSession(await request('customer/auth/login',undefined,'POST',{login,password}))}catch(e){setError((e as Error).message)}finally{setPassword('');setBusy(false)}}}><h1>Личный кабинет клиента</h1><label>Логин<input required autoComplete="username" value={login} onChange={e=>setLogin(e.target.value)}/></label><label>Пароль<input required type="password" autoComplete="current-password" value={password} onChange={e=>setPassword(e.target.value)}/></label>{error&&<p role="alert">{error}</p>}<button disabled={busy}>Войти</button></form></main>}
function CustomerWorkspace({request,session,onBack}:{request:RequestFn;session:{token:string;name:string};onBack:()=>void}){const[tab,setTab]=useState<keyof typeof tabs>('orders'),[page,setPage]=useState(1),[rows,setRows]=useState<Row[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(true);useEffect(()=>{const a=new AbortController();setBusy(true);setRows([]);setError('');request<Row[]>('customer/'+tab+'?page='+page,session.token,'GET',undefined,a.signal).then(r=>{if(!a.signal.aborted)setRows(r)}).catch(e=>{if(!a.signal.aborted)setError(e.message)}).finally(()=>{if(!a.signal.aborted)setBusy(false)});return()=>a.abort()},[request,session.token,tab,page]);return <main><header><strong>SAURES Client · {session.name}</strong><button onClick={async()=>{try{await request('customer/auth/logout',session.token,'POST')}catch(e){if(!confirm('Сервер не подтвердил выход. Завершить локальную сессию?')){setError((e as Error).message);return}}onBack()}}>Выйти</button></header><aside>Демонстрация · просмотр собственных данных</aside><nav>{(Object.keys(tabs) as (keyof typeof tabs)[]).map(t=><button key={t} aria-pressed={t===tab} onClick={()=>{setTab(t);setPage(1)}}>{tabs[t]}</button>)}</nav>{error&&<p role="alert">{error}</p>}{busy?<p>Загрузка…</p>:<div className="table"><table><thead><tr>{cols[tab].map(([k,l])=><th key={k}>{l}</th>)}</tr></thead><tbody>{rows.map(r=><tr key={r.id}>{cols[tab].map(([k])=><td key={k}>{k==='total'?rubles(r[k]):r[k]||'—'}</td>)}</tr>)}</tbody></table>{!rows.length&&!error&&<p>Нет записей</p>}</div>}<footer><button disabled={busy||page===1} onClick={()=>setPage(p=>p-1)}>Назад</button><span>Страница {page}</span><button disabled={busy||rows.length<50} onClick={()=>setPage(p=>p+1)}>Далее</button></footer></main>}
type MigratedAccount={id:string;client_id:string;name:string};
function RestoreCustomerAccess({request,token}:{request:RequestFn;token:string}){
 const [rows,setRows]=useState<MigratedAccount[]>([]),[page,setPage]=useState(1),[loaded,setLoaded]=useState(false);
 const [selected,setSelected]=useState<MigratedAccount>(),[login,setLogin]=useState(''),[password,setPassword]=useState('');
 const [busy,setBusy]=useState(false),[error,setError]=useState(''),[message,setMessage]=useState('');
 const load=async(nextPage:number)=>{
  const items=await request<MigratedAccount[]>('admin/customers/migrated?page='+nextPage,token);
  setRows(items);setPage(nextPage);setLoaded(true);setSelected(undefined);setPassword('');
 };
 const run=async(action:()=>Promise<void>)=>{
  setBusy(true);setError('');setMessage('');
  try{await action()}catch(error){setError((error as Error).message)}finally{setBusy(false)}
 };
 return <section className="editor">
  <h2>Доступ после миграции</h2>
  <button type="button" disabled={busy} onClick={()=>void run(()=>load(loaded?page:1))}>{loaded?'Обновить перенесённые аккаунты':'Загрузить перенесённые аккаунты'}</button>
  {loaded&&!rows.length&&<p>На этой странице нет аккаунтов, ожидающих выдачи доступа.</p>}
  {rows.map(row=><p key={row.id}>{row.name} · клиент #{row.client_id} <button type="button" disabled={busy}
   onClick={()=>{setSelected(row);setLogin('');setPassword('');setMessage('');setError('')}}>Выдать доступ</button></p>)}
  {loaded&&<div className="inline">
   <button type="button" disabled={busy||page===1} onClick={()=>void run(()=>load(page-1))}>Назад</button>
   <span>Страница {page}</span>
   <button type="button" disabled={busy||rows.length<50} onClick={()=>void run(()=>load(page+1))}>Далее</button>
  </div>}
  {selected&&<form onSubmit={event=>{event.preventDefault();void run(async()=>{
   try{
    await request('admin/customers/migrated/'+selected.id,token,'POST',{login,password});
    setRows(items=>items.filter(item=>item.id!==selected.id));setSelected(undefined);setLogin('');
    setMessage('Доступ выдан. Учётная запись появится в общем списке после обновления.');
    await load(page);
   }finally{setPassword('')}
  })}}>
   <h3>{selected.name}</h3>
   <label>Новый логин<input value={login} onChange={event=>setLogin(event.target.value)} autoComplete="off" disabled={busy} required/></label>
   <label>Новый пароль<input type="password" value={password} onChange={event=>setPassword(event.target.value)}
    autoComplete="new-password" minLength={12} maxLength={128} disabled={busy} required/></label>
   <button disabled={busy}>Создать доступ</button>
   <button type="button" disabled={busy} onClick={()=>{setSelected(undefined);setPassword('')}}>Отмена</button>
  </form>}
  {message&&<p role="status">{message}</p>}
  {error&&<p role="alert">{error}</p>}
 </section>;
}
function ChangeStaffPassword({request,token,onChanged}:{request:RequestFn;token:string;onChanged:()=>void}){
 const [current,setCurrent]=useState(''),[next,setNext]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const save=async(event:React.FormEvent)=>{
  event.preventDefault();setBusy(true);setError('');
  try{
   await request('auth/password',token,'POST',{current_password:current,new_password:next});
   onChanged();
  }catch(e){setError((e as Error).message)}
  finally{setBusy(false);setCurrent('');setNext('')}
 };
 return <section className="editor"><h2>Смена пароля сотрудника</h2>
  <form onSubmit={save}>
   <label>Текущий пароль<input type="password" autoComplete="current-password" maxLength={128}
    disabled={busy} value={current} onChange={event=>setCurrent(event.target.value)} required/></label>
   <label>Новый пароль сотрудника<input type="password" autoComplete="new-password" minLength={12} maxLength={128}
    disabled={busy} value={next} onChange={event=>setNext(event.target.value)} required/></label>
   <button disabled={busy}>Сменить пароль и выйти</button>
  </form>
  {error&&<p role="alert">{error}</p>}
 </section>;
}
export function SecurityPanel({request,token,user,onBack,onPasswordChanged}:{request:RequestFn;token:string;user:{id:string;role:string};onBack:()=>void;onPasswordChanged:()=>void}){const[uid,setUid]=useState(user.id),[accounts,setAccounts]=useState<Row[]>([]),[sessions,setSessions]=useState<{handle:string;expires_at:string;current:boolean}[]>([]),[clientId,setClientId]=useState(''),[login,setLogin]=useState(''),[password,setPassword]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[page,setPage]=useState(1);const run=async(fn:()=>Promise<void>)=>{setBusy(true);setError('');try{await fn()}catch(e){setError((e as Error).message)}finally{setBusy(false)}};const refresh=async()=>{setSessions(await request('security/users/'+uid+'/sessions',token));if(user.role==='admin')setAccounts(await request('admin/customers?page='+page,token))};return <main><header><strong>Безопасность</strong><button onClick={onBack}>Назад</button></header><ChangeStaffPassword request={request} token={token} onChanged={onPasswordChanged}/><section className="editor"><h2>Сессии сотрудников</h2>{user.role==='admin'&&<label>ID сотрудника<input disabled={busy} value={uid} onChange={e=>{setUid(e.target.value);setSessions([])}}/></label>}<button disabled={busy} onClick={()=>run(refresh)}>Обновить список</button><button disabled={busy} onClick={()=>run(async()=>{await request('security/users/'+uid+'/revoke',token,'POST',{handle:'all-other'});await refresh()})}>Завершить остальные сессии</button>{user.role==='admin'&&<button disabled={busy||uid===user.id||!uid}
 onClick={()=>{if(window.confirm('Отключить сотрудника и завершить все его сессии?'))void run(async()=>{
  await request('security/users/'+uid+'/disable',token,'POST');setSessions([]);setUid(user.id);
 })}}>Отключить сотрудника</button>}{sessions.map(s=><p key={s.handle}>{s.current?'Текущая сессия · ':''}{s.expires_at} <button disabled={busy||s.current} onClick={()=>run(async()=>{await request('security/users/'+uid+'/revoke',token,'POST',{handle:s.handle});await refresh()})}>Завершить</button></p>)}</section>{user.role==='admin'&&<section className="editor"><h2>Учётные записи клиентов</h2><form onSubmit={e=>{e.preventDefault();void run(async()=>{try{await request('admin/customers',token,'POST',{client_id:clientId,login,password});setLogin('');await refresh()}finally{setPassword('')}})}}><label>ID клиента<input value={clientId} onChange={e=>setClientId(e.target.value)} required/></label><label>Логин<input value={login} onChange={e=>setLogin(e.target.value)} required/></label><label>Пароль (12–128 символов)<input type="password" minLength={12} maxLength={128} value={password} onChange={e=>setPassword(e.target.value)} required/></label><button disabled={busy}>Создать аккаунт</button></form><button disabled={busy} onClick={()=>run(refresh)}>Загрузить аккаунты</button>{accounts.map(a=><p key={a.id}>#{a.id} · клиент {a.client_id} · {a.login} · {a.active==='1'?'Активен':'Отключён'} <button disabled={busy||a.active!=='1'} onClick={()=>run(async()=>{await request('admin/customers/'+a.id+'/disable',token,'POST');await refresh()})}>Отключить</button></p>)}<p>Страница {page}. После смены страницы нажмите «Загрузить аккаунты».</p><button disabled={busy||page===1} onClick={()=>{setPage(p=>p-1);setAccounts([])}}>Назад</button><button disabled={busy||accounts.length<50} onClick={()=>{setPage(p=>p+1);setAccounts([])}}>Далее</button></section>}{user.role==='admin'&&<RestoreCustomerAccess request={request} token={token}/>}
{error&&<p role="alert">{error}</p>}</main>}
