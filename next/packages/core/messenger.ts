import {callScope,callProposal} from './index';
export const messengerKinds=['messenger.map','messenger.message.received'] as const;
export type MessengerChannel='telegram'|'max';
function strict(v:unknown,keys:string[]){if(!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).sort().join('|')!==[...keys].sort().join('|'))throw Error('Неверные поля мессенджера');return v as Record<string,unknown>}
function demo(v:unknown){if(typeof v!=='string'||!/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(v))throw Error('Только DEMO-ID');return v}
function positive(v:unknown){if(typeof v!=='string'||!/^\d{1,19}$/.test(v)||BigInt(v)<1n||BigInt(v)>9223372036854775807n)throw Error('Неверный ID');return String(BigInt(v))}
function text(v:unknown,max:number){if(typeof v!=='string'||!v.trim()||v.length>max||/\u0000/.test(v))throw Error('Недопустимый текст');return v.trim()}
function stamp(v:unknown){if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(v)||!Number.isFinite(Date.parse(v))||new Date(v).toISOString()!==v)throw Error('Дата: UTC ISO');return v}
export function messengerMap(raw:unknown){const p=strict(raw,['entity','entity_id','account_alias','chat_alias']);if(p.entity!=='account'&&p.entity!=='chat')throw Error('Тип сопоставления');if(p.entity==='account'&&p.chat_alias!=='')throw Error('Для аккаунта chat_alias пустой');return{entity:p.entity,entity_id:positive(p.entity_id),account_alias:demo(p.account_alias),chat_alias:p.entity==='account'?'':demo(p.chat_alias)}}
export function messengerMessage(raw:unknown){const p=strict(raw,['account_alias','chat_alias','external_id','received_at','body']);return{account_alias:demo(p.account_alias),chat_alias:demo(p.chat_alias),external_id:demo(p.external_id),received_at:stamp(p.received_at),body:text(p.body,12000)}}
export function messengerPayload(kind:string,direction:string,raw:unknown){if(direction!=='inbound')throw Error('Только входящий тест мессенджера');if(kind==='messenger.map')return messengerMap(raw);if(kind==='messenger.message.received')return messengerMessage(raw);throw Error('Операция мессенджера')}
export const messengerScope=callScope;
export function messengerProposal(body:string,today:string){const p=callProposal(body,'answered',today);return{kind:p.kind,models:p.models,evidence:p.evidence,next_action:p.kind==='Комментарий'?'Уточнить содержание сообщения':p.next_action,engine:'rules',needs_review:true,body:'Добрый день! Уточним детали Вашего обращения.'}}
export function messengerDraftInput(raw:unknown){const p=strict(raw,['revision','body']);if(typeof p.revision!=='string'||!/^\d{1,9}$/.test(p.revision))throw Error('Неверная ревизия');return{revision:BigInt(p.revision),body:text(p.body,4000)}}
export function messengerDraftDecision(old:{revision:bigint;body:string}|null,p:ReturnType<typeof messengerDraftInput>){if(old&&old.body===p.body)return 'duplicate';return (old?.revision??0n)===p.revision?'apply':'conflict'}
