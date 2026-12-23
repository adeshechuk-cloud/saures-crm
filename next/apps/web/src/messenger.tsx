import React,{useCallback,useEffect,useRef,useState} from 'react';
import {useEditorGuard,type EditorGuardChange} from './editor-guard';
import {ApiError} from './edit-snapshot';
import {positiveRevision,readPreparation,readClosedPreparation,isReviewReason,PreparationSummary,UnknownReviewControls,closedUnknownLabel,type ReviewReason} from './outbound-preparation';
import './messenger.css';
type Requester=<T>(path:string,token?:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>;
type Channel='telegram'|'max';
type Identity={id:string;channel:Channel;client_id:string;owner_id:string;account_alias:string;chat_alias:string;received_at:string;task_id:string};
type InitialTarget={client_id:string;channel:Channel};
type Row=Identity&{preview:string;client_name:string|null;client_kind:string|null;owner_name:string|null;task_status:string|null};
type ChatPage={rows:Row[];page:number;pageSize:50;hasMore:boolean};
type RecordRow=Record<string,string|null>;
type Context={client:RecordRow;leads:RecordRow[];deals:RecordRow[];tasks:RecordRow[];limit:number};
type Draft={revision:string;body:string;message_id?:string};
type Detail={message:Identity&{body:string};thread:{id:string;body:string;received_at:string}[];draft:Draft|null;task:{id:string;status:string;due:string}|null;proposal:{kind:string;models:string[];evidence:string;next_action:string;body:string};sendPreparation?:unknown};
const emptyDraft:Draft={revision:'0',body:''};
function isDraft(v:unknown):v is Draft{if(!v||typeof v!=='object'||Array.isArray(v))return false;const d=v as Record<string,unknown>;return (d.revision==='0'||positiveRevision(d.revision))&&typeof d.body==='string'}
function sameDraft(a:Draft,b:Draft){return a.revision===b.revision&&a.body===b.body}
function accessLost(e:unknown){return e instanceof ApiError&&[401,403,404].includes(e.status)}
const validId=(v:unknown):v is string=>typeof v==='string'&&/^[1-9]\d{0,18}$/.test(v);
function identity(v:unknown):v is Identity{if(!v||typeof v!=='object'||Array.isArray(v))return false;const r=v as Identity;return validId(r.id)&&validId(r.owner_id)&&validId(r.client_id)&&validId(r.task_id)&&['telegram','max'].includes(r.channel)&&typeof r.account_alias==='string'&&!!r.account_alias&&typeof r.chat_alias==='string'&&!!r.chat_alias&&typeof r.received_at==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(r.received_at)&&Number.isFinite(Date.parse(r.received_at))}
function sameChat(a:Identity,b:Identity){return a.channel===b.channel&&a.account_alias===b.account_alias&&a.chat_alias===b.chat_alias&&a.owner_id===b.owner_id&&a.client_id===b.client_id}
const chatKey=(r:Identity)=>JSON.stringify([r.channel,r.account_alias,r.chat_alias,r.owner_id,r.client_id]);
const channelName=(channel:Channel)=>channel==='max'?'MAX':'Telegram';
function record(v:unknown):v is RecordRow{return !!v&&typeof v==='object'&&!Array.isArray(v)&&Object.values(v).every(x=>x===null||typeof x==='string')}
function readContext(v:unknown,id:string):Context{
 if(!v||typeof v!=='object')throw new Error('Карточка клиента недоступна');
 const c=v as Context;
 if(!record(c.client)||c.client.id!==id||c.client.merged_into!==null||![c.leads,c.deals,c.tasks].every(rows=>Array.isArray(rows)&&rows.length<=50&&rows.every(row=>record(row)&&row.client_id===id&&validId(row.id)))||c.limit!==50)throw new Error('Связи клиента не подтверждены');
 return c;
}
export function Messenger({request,token,onBack,fixedChannel,onGuardChange,onOpenClient,onOpenSales,onEditTask,initialMessageId=null,initialClientId=null,onReturnClient}:{request:Requester;token:string;onBack:()=>void;fixedChannel?:Channel;onGuardChange:EditorGuardChange;onOpenClient?:(id:string)=>void;onOpenSales?:(tab:'leads'|'deals',id:string)=>void;onEditTask?:(row:RecordRow)=>void;initialMessageId?:string|null;initialClientId?:string|null;onReturnClient?:(id:string)=>void}){
 const[rows,setRows]=useState<Row[]>([]),[page,setPage]=useState(1),[hasMore,setHasMore]=useState(false),[channel,setChannel]=useState<Channel|''>(fixedChannel??''),[query,setQuery]=useState(''),[search,setSearch]=useState(''),[detail,setDetail]=useState<Detail|null>(null),[draft,setDraft]=useState<Draft>(emptyDraft),[baseline,setBaseline]=useState<Draft>(emptyDraft),[error,setError]=useState(''),[listError,setListError]=useState(''),[busy,setBusy]=useState(false),[loadingDetail,setLoadingDetail]=useState(false),[loading,setLoading]=useState(true),[notice,setNotice]=useState(''),[needsReload,setNeedsReload]=useState(false),[context,setContext]=useState<Context|null>(null),[contextError,setContextError]=useState('');
 const detailRequest=useRef<AbortController>(),mutation=useRef<symbol|null>(null),lock=useRef(false),reloadLock=useRef(false),prepLock=useRef(false),reviewLock=useRef(false),dirty=!sameDraft(draft,baseline);
 const confirmExit=useEditorGuard(!!detail&&(dirty||needsReload),busy,onGuardChange,needsReload);
 const clearDetail=useCallback(()=>{detailRequest.current?.abort();mutation.current=null;lock.current=false;reloadLock.current=false;prepLock.current=false;reviewLock.current=false;setDetail(null);setContext(null);setContextError('');setDraft(emptyDraft);setBaseline(emptyDraft);setBusy(false);setLoadingDetail(false);setNeedsReload(false);setError('');setNotice('')},[]);
 useEffect(()=>{const a=new AbortController();clearDetail();setRows([]);setHasMore(false);setLoading(true);setListError('');request<ChatPage>('messenger/chats?page='+page+'&channel='+encodeURIComponent(channel)+'&q='+encodeURIComponent(query),token,'GET',undefined,a.signal).then(r=>{if(!a.signal.aborted){if(!Array.isArray(r?.rows)||r.page!==page||r.pageSize!==50||typeof r.hasMore!=='boolean'||r.rows.length>50||!r.rows.every(row=>identity(row)&&(!channel||row.channel===channel)&&typeof row.preview==='string'&&[row.client_name,row.client_kind,row.owner_name,row.task_status].every(x=>x===null||typeof x==='string'))||new Set(r.rows.map(chatKey)).size!==r.rows.length||new Set(r.rows.map(row=>row.id)).size!==r.rows.length)throw new Error('Не удалось проверить список чатов');setRows(r.rows);setHasMore(r.hasMore)}}).catch(e=>{if(!a.signal.aborted)setListError((e as Error).message)}).finally(()=>{if(!a.signal.aborted)setLoading(false)});return()=>{a.abort();detailRequest.current?.abort()}},[page,channel,query,token,request,clearDetail]);
 const contextId=detail?.message.client_id;
 useEffect(()=>{if(!contextId)return;const a=new AbortController();setContext(null);setContextError('');request<unknown>('clients/'+encodeURIComponent(contextId)+'/360',token,'GET',undefined,a.signal).then(r=>{if(!a.signal.aborted)setContext(readContext(r,contextId))}).catch(()=>{if(!a.signal.aborted)setContextError('Карточка клиента или связанные записи недоступны')});return()=>a.abort()},[contextId,detail?.message.id,token,request]);
 const loadMessage=useCallback(async(id:string,expected:Identity|InitialTarget)=>{clearDetail();const a=new AbortController();detailRequest.current=a;setLoadingDetail(true);try{
  const d=await request<Detail>('messenger/messages/'+encodeURIComponent(id),token,'GET',undefined,a.signal);if(a.signal.aborted)return;
  if(!identity(d?.message)||d.message.id!==id||d.message.client_id!==expected.client_id||d.message.channel!==expected.channel||('chat_alias'in expected&&!sameChat(d.message,expected))||(fixedChannel&&d.message.channel!==fixedChannel))throw new Error('Сообщение не соответствует выбранному диалогу. Откройте его заново.');
  const next=d.draft??{revision:'0',body:d.proposal.body};if(!isDraft(next)||(d.draft&&(!positiveRevision(next.revision)||next.message_id!==id)))throw new Error('Не удалось получить исходную ревизию черновика.');setDetail(d);setDraft(next);setBaseline(next);
 }catch(e){if(!a.signal.aborted)setError((e as Error).message)}finally{if(!a.signal.aborted)setLoadingDetail(false)}},[clearDetail,request,token,fixedChannel]);
 useEffect(()=>{if(fixedChannel&&validId(initialMessageId)&&validId(initialClientId))void loadMessage(initialMessageId,{client_id:initialClientId,channel:fixedChannel})},[fixedChannel,initialMessageId,initialClientId,loadMessage]);
 function open(id:string,expected:Identity){if(lock.current||!confirmExit())return;void loadMessage(id,expected)}
 function changePage(next:number){if(lock.current||next===page||!confirmExit())return;clearDetail();setPage(next)}
 function changeChannel(next:Channel|''){if(lock.current||next===channel||!confirmExit())return;clearDetail();setChannel(next);setPage(1)}
 function changeSearch(){const next=search.trim();if(lock.current||next===query||!confirmExit())return;clearDetail();setPage(1);setQuery(next)}
 function beginMutation(){const read=detailRequest.current;if(!read||read.signal.aborted||lock.current)return null;const mark=Symbol();mutation.current=mark;lock.current=true;setBusy(true);setError('');setNotice('');return{current:()=>detailRequest.current===read&&!read.signal.aborted&&mutation.current===mark}}
 function endMutation(op:NonNullable<ReturnType<typeof beginMutation>>){if(op.current()){mutation.current=null;lock.current=false;setBusy(false)}}
 function requireRefresh(e:unknown,message:string){if(accessLost(e)){clearDetail();setError((e as Error).message)}else{reloadLock.current=true;setNeedsReload(true);setError(message+' Обновите сообщение перед следующим действием; автоматического повтора не будет.')}}
 async function saveDraft(){if(!detail||lock.current||reloadLock.current)return;const op=beginMutation();if(!op)return;const id=detail.message.id;try{
  const saved=await request<Draft>('messenger/messages/'+encodeURIComponent(id)+'/draft',token,'POST',{revision:draft.revision,body:draft.body});if(!op.current())return;
  const intended=draft.body.trim(),nextRevision=(BigInt(draft.revision)+1n).toString();
  if(!isDraft(saved)||!positiveRevision(saved.revision)||saved.message_id!==id||saved.body!==intended||(saved.revision!==nextRevision&&!(saved.revision===draft.revision&&detail.draft?.body===intended)))throw new Error('Сохранение не подтверждено сервером.');
  setDraft(saved);setBaseline(saved);setDetail(current=>current?.message.id===id?{...current,draft:saved}:current);setNotice('Черновик сохранён. Сообщение не отправлено.');
 }catch(e){if(!op.current())return;requireRefresh(e,(e as Error).message||'Сохранение требует сверки.')}finally{endMutation(op)}}
 const preparation=readPreparation(detail?.sendPreparation,'bot'),supported=!!detail&&(detail.sendPreparation===null||preparation!==null),saved=!!detail?.draft&&isDraft(detail.draft)&&positiveRevision(detail.draft.revision)&&sameDraft(detail.draft,baseline)&&sameDraft(draft,baseline),canPrepare=supported&&detail?.sendPreparation===null&&saved&&!dirty&&!busy&&!loadingDetail&&!needsReload;
 async function prepareSend(){if(!detail||!canPrepare||lock.current||reloadLock.current||prepLock.current)return;const op=beginMutation();if(!op)return;const id=detail.message.id,revision=draft.revision;prepLock.current=true;try{
  const p=readPreparation(await request<unknown>('messenger/messages/'+encodeURIComponent(id)+'/send-preparation',token,'POST',{draft_revision:revision}),'bot');if(!op.current())return;
  if(!p||!p.draft_current||p.draft_revision!==revision)throw new Error('Подготовка не подтверждена сервером.');
  setDetail(current=>current?.message.id===id?{...current,sendPreparation:p}:current);setNotice('Локальная заявка подготовлена. Сообщение не отправлено.');
 }catch(e){if(!op.current())return;requireRefresh(e,'Результат подготовки требует сверки.')}finally{endMutation(op)}}
 const canCloseUnknown=!!detail&&preparation?.status==='unknown'&&preparation.review===null&&!dirty&&!busy&&!loadingDetail&&!needsReload;
 async function closeUnknown(reason:ReviewReason){if(!detail||!preparation||!canCloseUnknown||!isReviewReason(reason)||lock.current||reloadLock.current||reviewLock.current)return;const op=beginMutation();if(!op)return;const id=detail.message.id,before=preparation;reviewLock.current=true;try{
  const p=readClosedPreparation(await request<unknown>('messenger/messages/'+encodeURIComponent(id)+'/send-preparation/close-unknown',token,'POST',{request_id:before.request_id,reason}),'bot',before,reason);if(!op.current())return;
  if(!p)throw new Error('Закрытие не подтверждено сервером.');setDetail(current=>current?.message.id===id?{...current,sendPreparation:p}:current);setNotice(closedUnknownLabel);
 }catch(e){if(!op.current())return;requireRefresh(e,'Закрытие требует сверки с сервером.')}finally{endMutation(op)}}
 const selected=detail?rows.find(row=>sameChat(row,detail.message)):undefined;
 const clientContext=context?.client.id===contextId?context:null;
 return <main className="messenger-workspace">
  <header className="messenger-heading"><div><h1>{fixedChannel?channelName(fixedChannel):'Мессенджеры'}</h1><p>Входящие чаты · внешнее подключение отключено. Ответы не отправляются.</p></div><button onClick={onBack}>Назад</button>{initialClientId&&onReturnClient&&<button type="button" disabled={busy} onClick={()=>onReturnClient(initialClientId)}>К карточке клиента</button>}</header>
  <div className="messenger-panels">
   <section className="messenger-pane messenger-list" aria-label="Чаты">
    <h2>Чаты</h2>
    <form className="messenger-search" onSubmit={e=>{e.preventDefault();changeSearch()}}><label>Поиск по чатам<input type="search" value={search} maxLength={200} disabled={busy||loadingDetail} onChange={e=>setSearch(e.target.value)} placeholder="Клиент, чат или текст"/></label><button type="submit" disabled={busy||loadingDetail}>Найти</button></form>
    {!fixedChannel&&<div className="messenger-filters" aria-label="Каналы">{([['','Все'],['max','MAX'],['telegram','Telegram']] as const).map(([v,label])=><button type="button" key={v} disabled={busy||loadingDetail} aria-pressed={channel===v} onClick={()=>changeChannel(v)}>{label}</button>)}</div>}
    {listError&&<p role="alert">{listError}</p>}
    {loading?<p role="status">Загрузка чатов…</p>:<div className="messenger-chat-list">{rows.map(r=><button type="button" key={chatKey(r)} className="messenger-chat" data-messenger-chat={r.id} aria-pressed={!!detail&&sameChat(detail.message,r)} disabled={busy||loadingDetail} onClick={()=>open(r.id,r)}>
      <span className="messenger-chat-top"><strong>{r.client_name??r.chat_alias}</strong><span className={'messenger-channel messenger-channel-'+r.channel}>{channelName(r.channel)}</span></span>
      <span className="messenger-chat-binding">{r.chat_alias} · {r.account_alias} · отв. {r.owner_name??'#'+r.owner_id}</span>
      <span className="messenger-preview">{r.preview}</span><time dateTime={r.received_at}>{r.received_at.replace('T',' ').slice(0,16)} UTC</time>
    </button>)}</div>}
    {!loading&&!listError&&!rows.length&&<p>Нет доступных чатов</p>}
    <div className="messenger-pagination"><button disabled={busy||loading||loadingDetail||page===1} onClick={()=>changePage(page-1)}>Предыдущая</button><span>{page}</span><button disabled={busy||loading||loadingDetail||!hasMore||page>=100000} onClick={()=>changePage(page+1)}>Следующая</button></div>
   </section>
   <section className="messenger-pane messenger-center" aria-label="Переписка">
    {error&&<p role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}
    {loadingDetail?<p role="status">Загрузка переписки…</p>:!detail?<div className="messenger-empty"><h2>Переписка</h2><p>Выберите чат из списка</p></div>:<div data-messenger-card={detail.message.id}>
     <div className="messenger-thread-heading"><div><h2>{selected?.client_name??detail.message.chat_alias}</h2><p>{channelName(detail.message.channel)} · {detail.message.account_alias}</p></div><button type="button" disabled={busy} onClick={()=>{if(!lock.current&&confirmExit())clearDetail()}}>Закрыть сообщение</button></div>
     <h3>История входящих (до 50 сообщений)</h3>
     <div className="messenger-thread">{[...detail.thread].reverse().map(t=><article key={t.id} className={'messenger-bubble'+(t.id===detail.message.id?' messenger-bubble-selected':'')}><div><span>Входящее</span> <time dateTime={t.received_at}>{t.received_at.replace('T',' ').slice(0,16)} UTC</time></div><p>{t.body}</p><button type="button" disabled={busy||t.id===detail.message.id} onClick={()=>open(t.id,detail.message)}>{t.id===detail.message.id?'Выбранное сообщение':'Выбрать для ответа'}</button></article>)}</div>
     {!detail.thread.some(t=>t.id===detail.message.id)&&<article className="messenger-bubble messenger-bubble-selected"><strong>Выбранное сообщение вне последних 50</strong><p>{detail.message.body}</p></article>}
     {detail.task&&<p>Задача #{detail.task.id} · {detail.task.status} · срок {detail.task.due||'не указан'}</p>}
     <details className="messenger-proposal"><summary>Предложение по шаблону правил</summary><p>{detail.proposal.kind} · {detail.proposal.next_action} · {detail.proposal.models.join(', ')}</p><p>{detail.proposal.evidence}</p></details>
     <form className="messenger-compose" onSubmit={e=>{e.preventDefault();void saveDraft()}}><h3>Черновик ответа</h3><label>Текст<textarea required maxLength={4000} disabled={busy} rows={4} value={draft.body} onChange={e=>setDraft(d=>({...d,body:e.target.value}))}/></label>{needsReload&&<p role="alert">Результат сохранения не подтверждён. Проверьте состояние на сервере; повторной отправки не будет.</p>}<button disabled={busy||needsReload}>Сохранить</button>{needsReload&&<button type="button" disabled={busy} onClick={()=>open(detail.message.id,detail.message)}>Обновить сообщение</button>}</form>
     {supported?<section className="messenger-preparation" aria-label="Локальная подготовка сообщения"><h3>Подготовка к отправке</h3><p>Только локальная заявка. Сообщение не отправляется.</p>{preparation?<><PreparationSummary preparation={preparation}/>{(!preparation.draft_current||preparation.draft_revision!==draft.revision)&&<p role="alert">Заявка относится к предыдущей редакции. Новая подготовка заблокирована.</p>}<UnknownReviewControls key={preparation.request_id} preparation={preparation} disabled={!canCloseUnknown} onClose={reason=>void closeUnknown(reason)}/></>:detail.draft&&positiveRevision(detail.draft.revision)?<><button type="button" disabled={!canPrepare} onClick={()=>void prepareSend()}>Подготовить к отправке</button>{dirty&&<p>Сначала сохраните изменения черновика.</p>}</>:<p>Сначала сохраните черновик.</p>}</section>:<p>Локальная подготовка недоступна на сервере.</p>}
    </div>}
   </section>
   <section className="messenger-pane messenger-context" aria-label="Связанные записи">
    <h2>Клиент и связи</h2>
    {!detail?<p>Выберите чат</p>:<><dl><dt>Канал</dt><dd>{channelName(detail.message.channel)}</dd><dt>Ответственный за чат</dt><dd>{selected?.owner_name??'#'+detail.message.owner_id}</dd><dt>Чат</dt><dd>{detail.message.chat_alias}</dd></dl>
     {contextError?<p role="status">{contextError}</p>:!clientContext?<p role="status">Загрузка карточки клиента…</p>:<>
      <div className="messenger-client"><small>{clientContext.client.kind==='Организация'||clientContext.client.kind==='ИП'?'Компания':'Клиент'}</small><h3>{clientContext.client.name}</h3><p>{clientContext.client.kind} · {clientContext.client.city}</p>{onOpenClient&&<button disabled={busy} type="button" onClick={()=>onOpenClient(clientContext.client.id!)}>Открыть клиента</button>}</div>
      {(['leads','deals','tasks'] as const).map(tab=><section className="messenger-links" key={tab}><h3>{tab==='leads'?'Лиды':tab==='deals'?'Сделки':'Задачи'}</h3>{clientContext[tab].length===0?<p>Нет доступных записей</p>:clientContext[tab].map(row=><div key={row.id}><strong>{row.title??'#'+row.id}</strong><span>{row.status??row.stage??''}{tab==='tasks'&&row.due?' · '+row.due:''}</span>{tab==='tasks'?onEditTask&&<button type="button" disabled={busy} onClick={()=>onEditTask(row)}>Открыть задачу</button>:onOpenSales&&<button type="button" disabled={busy} onClick={()=>onOpenSales(tab,row.id!)}>Открыть</button>}</div>)}{clientContext[tab].length>=clientContext.limit&&<small>Показаны последние {clientContext.limit} записей</small>}</section>)}
     </>}
    </>}
   </section>
  </div>
 </main>
}
