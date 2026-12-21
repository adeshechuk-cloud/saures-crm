import {isId} from './custom-fields-data';
export type Assignee={id:string;name:string};
export function readAssignees(v:unknown):Assignee[]|null{if(!Array.isArray(v))return null;const rows:Assignee[]=[];const ids=new Set<string>();for(const r of v){if(!r||typeof r!=='object'||!isId(r.id)||typeof r.name!=='string'||!r.name.trim()||ids.has(r.id))return null;ids.add(r.id);rows.push({id:r.id,name:r.name})}return rows}
const snapshotKeys=['id','title','client_id','owner_id','due','status','created','updated','notes'] as const;
export type AssignmentSnapshot=Record<typeof snapshotKeys[number],string|null>;
export function assignmentSnapshot(row:Record<string,unknown>):AssignmentSnapshot|null{
 if(!isId(row.id)||!isId(row.owner_id)||row.status!=='Открыта'||row.client_id!==null&&!isId(row.client_id))return null;
 const values:Record<string,string|null>={};for(const k of snapshotKeys){const v=row[k];if(typeof v!=='string'&&!(k==='client_id'&&v===null))return null;values[k]=v}return values as AssignmentSnapshot;
}
export function validAssignmentAck(v:object|null,expected:AssignmentSnapshot,owner:string){if(!v||!isId(owner)||owner===expected.owner_id)return false;const r=v as Record<string,unknown>;return r.owner_id===owner&&typeof r.updated==='string'&&snapshotKeys.filter(k=>k!=='owner_id'&&k!=='updated').every(k=>r[k]===expected[k])}
export function validAssignedCreateAck(v:object|null,body:Record<string,unknown>){if(!v||Array.isArray(v))return false;const r=v as Record<string,unknown>,keys=[...snapshotKeys,'request_id'];if(Object.keys(r).length!==keys.length||keys.some(k=>!Object.hasOwn(r,k)))return false;const stamp=r.created;if(typeof stamp!=='string'||Number.isNaN(Date.parse(stamp))||new Date(stamp).toISOString()!==stamp)return false;return isId(r.id)&&validRequestId(body.request_id)&&r.request_id===body.request_id&&r.owner_id===body.owner_id&&r.client_id===body.client_id&&r.due===body.due&&r.status===body.status&&r.title===String(body.title).trim()&&r.created===r.updated&&r.notes===''}
const validRequestId=(v:unknown):v is string=>typeof v==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(v);
type AssignedFields={owner_id:string;client_id:string|null;title:string;due:string;status:string};
export type AssignedCreateIntent=AssignedFields&{request_id:string};
type StoragePort=Pick<Storage,'getItem'|'setItem'|'removeItem'>;
function intentKey(actor:string){if(!isId(actor))throw Error('Сотрудник не подтверждён.');return 'saures.assigned-task.pending.v1:'+actor}
function assignedFields(v:unknown):AssignedFields|null{if(!v||typeof v!=='object'||Array.isArray(v))return null;const r=v as Record<string,unknown>;if(!isId(r.owner_id)||(r.client_id!==null&&!isId(r.client_id))||typeof r.title!=='string'||!r.title.trim()||typeof r.due!=='string'||typeof r.status!=='string')return null;return {owner_id:r.owner_id,client_id:r.client_id as string|null,title:r.title.trim(),due:r.due,status:r.status}}
function readIntent(v:unknown):AssignedCreateIntent|null{const fields=assignedFields(v);if(!fields||!v||typeof v!=='object'||Object.keys(v).length!==6||!validRequestId((v as Record<string,unknown>).request_id))return null;return {...fields,request_id:(v as {request_id:string}).request_id}}
export function readAssignedCreateIntent(actor:string,storage:StoragePort):AssignedCreateIntent|null{
 const raw=storage.getItem(intentKey(actor));if(raw===null)return null;
 const intent=readIntent(JSON.parse(raw));if(!intent)throw Error('Сохранённый запрос назначения повреждён; новое назначение заблокировано.');return intent;
}
export function prepareAssignedCreateIntent(actor:string,body:Record<string,unknown>,storage:StoragePort,uuid=()=>crypto.randomUUID()){
 const fields=assignedFields(body);if(!fields)throw Error('Состав назначения не подтверждён.');
 const previous=readAssignedCreateIntent(actor,storage);
 if(previous){const {request_id,...old}=previous;if(JSON.stringify(old)!==JSON.stringify(fields))throw Error('Не подтверждено предыдущее назначение. Нельзя менять его состав или создавать новую задачу.');return {intent:previous,created:false}}
 const request_id=uuid();if(!validRequestId(request_id))throw Error('Ключ назначения не подтверждён.');
 const intent={...fields,request_id};storage.setItem(intentKey(actor),JSON.stringify(intent));
 if(JSON.stringify(readAssignedCreateIntent(actor,storage))!==JSON.stringify(intent))throw Error('Не удалось сохранить ключ назначения до отправки.');
 return {intent,created:true};
}
export function clearAssignedCreateIntent(actor:string,expected:AssignedCreateIntent,storage:StoragePort){
 const current=readAssignedCreateIntent(actor,storage);if(!current||JSON.stringify(current)!==JSON.stringify(expected))throw Error('Сохранённый запрос назначения изменился.');
 storage.removeItem(intentKey(actor));if(storage.getItem(intentKey(actor))!==null)throw Error('Не удалось завершить восстановление назначения.');
}
