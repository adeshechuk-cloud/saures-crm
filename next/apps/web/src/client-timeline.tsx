import React,{useEffect,useRef,useState} from 'react';
import {ApiError} from './edit-snapshot';
import {useEditorGuard,type EditorGuardChange} from './editor-guard';
import {appendTimelineRows,commentBody,readCommentAck,readTimelinePage,timelineKey,timelineLimit,timelineIntent,type TimelineIntent,type TimelinePage,type TimelineRow} from './client-timeline-data';
type Requester=<T>(path:string,token?:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>;
type Props={clientId:string;token:string;request:Requester;onGuardChange:EditorGuardChange;onOpenMail?:(id:string,clientId:string)=>void;onOpenCall?:(id:string,clientId:string)=>void;onOpenMessenger?:(channel:'max'|'telegram',id:string,clientId:string)=>void};
const channels={call:'Звонок',mail:'Почта',max:'MAX',telegram:'Telegram',comment:'Комментарий'} as const;
const readableDate=(at:string)=>at.replace('T',' ').replace('Z',' UTC');
export function ClientTimeline({clientId,token,request,onGuardChange,onOpenMail,onOpenCall,onOpenMessenger}:Props){
 const[data,setData]=useState<TimelinePage|null>(null),[loading,setLoading]=useState(true),[readError,setReadError]=useState(''),[failedCursor,setFailedCursor]=useState<string|null>(null);
 const[draft,setDraft]=useState(''),[intent,setIntent]=useState<TimelineIntent|null>(null),[saving,setSaving]=useState(false),[writeError,setWriteError]=useState(''),[notice,setNotice]=useState(''),[conflict,setConflict]=useState(false);
 const current=useRef<TimelinePage|null>(null),reader=useRef<AbortController|null>(null),writer=useRef<AbortController|null>(null),lock=useRef(false),active=useRef(false),pending=useRef<TimelineIntent|null>(null);
 useEditorGuard(!!draft.trim()||!!intent,saving,onGuardChange,!!intent&&!saving);
 const root='clients/'+encodeURIComponent(clientId)+'/timeline';
 async function load(cursor:string|null){
  reader.current?.abort();const a=new AbortController();reader.current=a;setLoading(true);setReadError('');setFailedCursor(cursor);
  try{const params=new URLSearchParams({limit:String(timelineLimit)});if(cursor!==null)params.set('cursor',cursor);
   const value=await request<unknown>(root+'?'+params.toString(),token,'GET',undefined,a.signal);
   if(a.signal.aborted||reader.current!==a)return false;
   const page=readTimelinePage(value,cursor);if(!page)throw Error('Сервер не подтвердил формат страницы истории.');
   if(cursor!==null){if(!current.current||current.current.next_cursor!==cursor)throw Error('Страница истории устарела. Обновите список.');const merged=appendTimelineRows(current.current.rows,page.rows);if(!merged)throw Error('Порядок записей изменился. Обновите историю.');page.rows=merged}
   current.current=page;setData(page);return true;
  }catch(e){if(!a.signal.aborted){if(e instanceof ApiError&&[401,403,404].includes(e.status)){current.current=null;setData(null)}setReadError((e as Error).message)}return false}finally{if(!a.signal.aborted&&reader.current===a)setLoading(false)}
 }
 useEffect(()=>{active.current=true;void load(null);return()=>{active.current=false;reader.current?.abort();writer.current?.abort()}},[clientId,token,request]);
 async function save(){
  if(lock.current||conflict)return;const attempt=timelineIntent(draft,pending.current,()=>crypto.randomUUID());if(!attempt)return;
  pending.current=attempt;setIntent(attempt);lock.current=true;setSaving(true);setWriteError('');setNotice('');
  const a=new AbortController();writer.current=a;
  try{const result=await request<unknown>(root,token,'POST',attempt,a.signal);if(a.signal.aborted||!active.current)return;
   if(!readCommentAck(result,attempt))throw Error('Сохранение не подтверждено сервером.');
   pending.current=null;setIntent(null);setDraft('');setConflict(false);setNotice('Комментарий сохранён. История обновляется.');const refreshed=await load(null);if(active.current&&!a.signal.aborted)setNotice(refreshed?'Комментарий сохранён.':'Комментарий сохранён, но обновить историю не удалось. Повторите загрузку.');
  }catch(e){if(a.signal.aborted||!active.current)return;const status=e instanceof ApiError?e.status:undefined;
   if(status===400){pending.current=null;setIntent(null);setWriteError((e as Error).message)}
   else if(status===409){setConflict(true);setWriteError('Запрос конфликтует с ранее сохранённой записью. Обновите историю; автоматический повтор заблокирован.')}
   else if(status!==undefined&&[401,403,404].includes(status)){setConflict(true);current.current=null;setData(null);setWriteError('Доступ к истории недоступен. Черновик сохранён в форме; повтор заблокирован.')}
   else setWriteError('Сохранение не подтверждено. Повторите тот же запрос без изменения текста. '+(e as Error).message);
  }finally{if(active.current&&writer.current===a){lock.current=false;setSaving(false)}}
 }
 function abandon(){if(saving||!pending.current||!window.confirm('Ранее отправленный комментарий мог сохраниться. Проверьте историю перед созданием нового запроса. Прекратить повтор этой попытки?'))return;pending.current=null;setIntent(null);setConflict(false);setWriteError('');setNotice('Попытка оставлена без повтора. Текст сохранён в форме; проверьте историю перед новым сохранением.');void load(null)}
 const canSave=!!commentBody(draft)&&!saving&&!conflict;
 const action=(r:TimelineRow)=>r.kind==='call'&&onOpenCall?<button type="button" disabled={saving} onClick={()=>onOpenCall(r.id,clientId)}>Открыть звонок</button>:r.kind==='mail'&&onOpenMail?<button type="button" disabled={saving} onClick={()=>onOpenMail(r.id,clientId)}>Открыть письмо</button>:(r.kind==='max'||r.kind==='telegram')&&onOpenMessenger?<button type="button" disabled={saving} onClick={()=>onOpenMessenger(r.kind as 'max'|'telegram',r.id,clientId)}>Открыть сообщение</button>:null;
 return <section className="client-live-timeline" aria-label="История коммуникаций и комментариев">
  <form className="editor timeline-comment-form" onSubmit={e=>{e.preventDefault();void save()}}><h3>Внутренний комментарий</h3><p className="muted">Запись остаётся внутри CRM. Она не отправляется клиенту.</p>
   <label>Текст комментария<textarea aria-label="Текст комментария" readOnly={!!intent||saving} rows={4} maxLength={4096} value={draft} onChange={e=>setDraft(e.target.value)}/></label>
   <small className="muted">{draft.length} / 4096</small>{draft.length>0&&!commentBody(draft)&&<p role="status">Введите непустой текст без недопустимых символов.</p>}{writeError&&<p role="alert">{writeError}</p>}{notice&&<p role="status">{notice}</p>}
   <div className="inline"><button disabled={!canSave}>{saving?'Сохранение…':intent?'Повторить сохранение':'Добавить комментарий'}</button>{intent&&!saving&&<button type="button" onClick={abandon}>Прекратить попытку</button>}</div>
  </form>
  <div className="inline"><button type="button" disabled={loading||saving} onClick={()=>void load(null)}>Обновить историю</button></div>
  {loading&&<p role="status">{data?'Обновление истории…':'Загрузка истории…'}</p>}
  {readError&&<p role="alert">Не удалось загрузить историю: {readError} <button type="button" disabled={loading||saving} onClick={()=>void load(failedCursor)}>Повторить загрузку</button></p>}
  {data?.rows.length?<ul className="client-timeline">{data.rows.map(r=><li key={timelineKey(r)} data-timeline-kind={r.kind} data-timeline-id={r.id}><span className="timeline-dot"/><div><b>{r.kind==='comment'?channels[r.kind]:channels[r.kind]+' · '+r.title}</b><small><time dateTime={r.at}>{readableDate(r.at)}</time>{r.status?' · '+r.status:''}</small>{r.kind==='comment'?<><p className="timeline-author">Автор: {r.author} · №{r.author_id}</p><p className="timeline-comment-body">{r.body}</p></>:action(r)}</div></li>)}</ul>:data&&!loading&&!readError?<p role="status" className="muted">Пока нет доступных коммуникаций и комментариев.</p>:null}
  {data?.next_cursor!==null&&data?.next_cursor!==undefined&&<button type="button" disabled={loading||saving} onClick={()=>void load(data.next_cursor)}>Загрузить ещё</button>}
 </section>;
}
