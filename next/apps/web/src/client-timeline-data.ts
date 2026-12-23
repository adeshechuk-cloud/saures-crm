export const timelineLimit=30;
export const timelineKinds=['call','mail','max','telegram','comment'] as const;
export type TimelineKind=typeof timelineKinds[number];
export type TimelineRow={kind:TimelineKind;id:string;at:string;title:string;status:string;author?:string;author_id?:string;body?:string};
export type TimelinePage={rows:TimelineRow[];next_cursor:string|null};
export type TimelineIntent={body:string;request_key:string};
const object=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const id=(x:unknown):x is string=>typeof x==='string'&&/^[1-9][0-9]{0,18}$/.test(x)&&BigInt(x)<=9223372036854775807n;
const timestamp=(x:unknown):x is string=>typeof x==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(x)&&Number.isFinite(Date.parse(x))&&new Date(x).toISOString().slice(0,19)===x.slice(0,19);
const normalizedAt=(x:string)=>x.slice(0,19)+'.'+(x.slice(19,-1).replace(/^\./,'')+'000000').slice(0,6)+'Z';
const cursor=(x:unknown):x is string=>typeof x==='string'&&x.length>0&&x.length<=4096&&!/[\u0000-\u001f\u007f]/.test(x);
const safeString=(x:unknown,max:number):x is string=>typeof x==='string'&&x.length<=max&&!/[\u0000\uD800-\uDFFF]/u.test(x);
export function commentBody(x:unknown):string|null{if(typeof x!=='string')return null;const t=x.trim();return t.length>0&&safeString(t,4096)?t:null}
export function timelineKey(r:TimelineRow){return r.kind+':'+r.id}
export function readTimelineRow(x:unknown):TimelineRow|null{
 if(!object(x)||!timelineKinds.includes(x.kind as TimelineKind)||!id(x.id)||!timestamp(x.at)||!safeString(x.title,500)||!safeString(x.status,250))return null;
 const base={kind:x.kind as TimelineKind,id:x.id,at:x.at,title:x.title,status:x.status};
 if(x.kind==='comment'){
  if(x.title!=='Комментарий'||x.status!==''||!safeString(x.author,500)||!x.author.trim()||!id(x.author_id)||typeof x.body!=='string'||commentBody(x.body)!==x.body)return null;
  return {...base,author:x.author,author_id:x.author_id,body:x.body};
 }
 if('body'in x||'author'in x||'author_id'in x)return null;
 return base;
}
export function readTimelinePage(x:unknown,requestedCursor:string|null,limit=timelineLimit):TimelinePage|null{
 if(!object(x)||!Array.isArray(x.rows)||x.rows.length>limit||!(x.next_cursor===null||cursor(x.next_cursor))||x.next_cursor!==null&&(x.next_cursor===requestedCursor||x.rows.length===0))return null;
 const rows:TimelineRow[]=[],seen=new Set<string>();let previous:string|null=null;
 for(const source of x.rows){const r=readTimelineRow(source);if(!r||seen.has(timelineKey(r)))return null;const at=normalizedAt(r.at);if(previous!==null&&at>previous)return null;previous=at;seen.add(timelineKey(r));rows.push(r)}
 return {rows,next_cursor:x.next_cursor};
}
/** Keep server order and stable identity; never concatenate overlapping provider rows twice. */
export function appendTimelineRows(previous:TimelineRow[],next:TimelineRow[]):TimelineRow[]|null{
 const known=new Set(previous.map(timelineKey)),added=next.filter(r=>!known.has(timelineKey(r))),last=previous.at(-1);
 if(last&&added.some(r=>normalizedAt(r.at)>normalizedAt(last.at)))return null;
 return [...previous,...added];
}
export function readCommentAck(value:unknown,intent:TimelineIntent):TimelineRow|null{
 const saved=readTimelineRow(value);return saved?.kind==='comment'&&saved.body===intent.body?saved:null;
}

/** A retry can only reuse the original immutable key/body pair. */
export function timelineIntent(draft:string,pending:TimelineIntent|null,newKey:()=>string):TimelineIntent|null{
 const body=commentBody(draft);if(!body)return null;
 if(pending)return pending.body===body?pending:null;
 const key=newKey();if(!/^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/.test(key))return null;
 return {body,request_key:key};
}
