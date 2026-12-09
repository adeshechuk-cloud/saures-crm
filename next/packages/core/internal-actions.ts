import {createHash} from 'node:crypto';
import {choice,date,id,obj,txt} from './index';
export const actionKinds=['deal.followup','service.response','ai.call','ai.mail','ai.messenger'] as const;
export type ActionKind=typeof actionKinds[number];
export type ActionSource={kind:ActionKind;source_id:bigint;owner_id:bigint;client_id:bigint;revision:string;title:string;due:string};
const hash=(v:unknown)=>createHash('sha256').update(JSON.stringify(v,(_k,x)=>typeof x==='bigint'?String(x):x)).digest('hex');
export function fingerprint(s:ActionSource){return hash([s.kind,s.source_id,s.owner_id,s.client_id,s.revision,s.title,s.due]);}
export function actionKey(s:ActionSource){return hash([s.kind,s.source_id,s.revision]);}
export function actionInput(raw:unknown){const x=obj(raw,['kind','source_id','fingerprint']);const f=txt(x.fingerprint,64);if(!/^[a-f0-9]{64}$/.test(f))throw Error('Неверная версия источника');return{kind:choice(x.kind,['deal.followup','service.response']),source_id:id(x.source_id),fingerprint:f};}
export function aiTaskInput(raw:unknown){const x=obj(raw,['source_hash','title','due']);const source_hash=txt(x.source_hash,64),title=txt(x.title,250),due=date(x.due);if(!/^[a-f0-9]{64}$/.test(source_hash)||!due)throw Error('Укажите версию источника и срок');return{source_hash,title,due};}
export function actionAccess(actor:{role:string;id:bigint},owner:bigint){return actor.role==='admin'||actor.role==='manager'&&actor.id===owner;}
export function actionDecision(s:ActionSource,expected:string,old:{fingerprint:string;owner_id:bigint;client_id:bigint}|null){const f=fingerprint(s);if(expected!==f)return 'stale';if(!old)return 'create';return old.fingerprint===f&&old.owner_id===s.owner_id&&old.client_id===s.client_id?'reuse':'conflict';}
export function dueSource(kind:'deal.followup'|'service.response',row:{id:bigint;owner_id:bigint;client_id:bigint;title:string;due:string;status:string;priority?:string;first_response?:string;next_action?:string},now:Date):ActionSource|null{
 if(!Number.isFinite(now.getTime()))throw Error('Invalid clock');const day=now.toISOString().slice(0,10);
 if(kind==='deal.followup'){
  if(['Успешна','Проиграна','Отложена'].includes(row.status)||!row.due)return null;
  try{if(date(row.due)>day)return null;}catch{return null;}
  return {kind,source_id:row.id,owner_id:row.owner_id,client_id:row.client_id,revision:row.due,title:('Контроль сделки: '+row.title).slice(0,250),due:row.due};
 }
 if(!['P1','P2'].includes(row.priority??'')||row.first_response!==''||['Решена','Закрыта'].includes(row.status)||!Number.isFinite(Date.parse(row.due))||Date.parse(row.due)>=now.getTime())return null;
 return {kind,source_id:row.id,owner_id:row.owner_id,client_id:row.client_id,revision:row.due,title:('Контроль первой реакции: '+row.title).slice(0,250),due:new Date(row.due).toISOString().slice(0,10)};
}
