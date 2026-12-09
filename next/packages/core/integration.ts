import {cdekKinds,cdekPayload} from './cdek';
import {messengerKinds,messengerPayload} from './messenger';
import {mailKinds,mailPayload} from './mail';
import {telephonyKinds,telephonyPayload} from './telephony';
import {cloudKinds,cloudPayload} from './cloud';
import {bitrixKinds,bitrixPayload} from './bitrix';
import {unfKinds,unfPayload} from './unf';
import {createHash} from 'node:crypto';
export const providers=['unf','bitrix','saures-cloud','telephony','email','telegram','max','cdek','ai'] as const;
export const directions=['inbound','outbound'] as const;
export const kinds=['ping','order.check',...unfKinds,...bitrixKinds,...cloudKinds,...telephonyKinds,...mailKinds,...messengerKinds,...cdekKinds] as const;
export const states=['queued','retry_wait','succeeded','failed','cancelled'] as const;
export type State=typeof states[number];
function exact(value:unknown,keys:string[]){if(!value||typeof value!=='object'||Array.isArray(value)||Object.keys(value).some(k=>!keys.includes(k)))throw Error('Недопустимые поля');return value as Record<string,unknown>}
function pick<T extends string>(value:unknown,choices:readonly T[]):T{if(typeof value!=='string'||!choices.includes(value as T))throw Error('Недопустимое значение');return value as T}
export function integrationInput(raw:unknown){const v=exact(raw,['provider','direction','event_key','kind','payload']);const provider=pick(v.provider,providers),direction=pick(v.direction,directions),kind=pick(v.kind,kinds);if(typeof v.event_key!=='string'||!/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(v.event_key))throw Error('Ключ события: DEMO-… (только синтетические данные)');let payload:string;
 if(kind==='ping'){const p=exact(v.payload,['fail_first']);if(!Number.isInteger(p.fail_first)||Number(p.fail_first)<0||Number(p.fail_first)>3)throw Error('fail_first: 0–3');payload=JSON.stringify({fail_first:p.fail_first});}
 else if(kind==='order.check'){if(provider!=='unf'||direction!=='outbound')throw Error('Проверка заказа доступна только для исходящего теста УНФ');const p=exact(v.payload,['order_id']);if(typeof p.order_id!=='string'||!/^\d{1,19}$/.test(p.order_id)||BigInt(p.order_id)<1n||BigInt(p.order_id)>9223372036854775807n)throw Error('Некорректный ID заказа');payload=JSON.stringify({order_id:String(BigInt(p.order_id))});}
 else if(kind.startsWith('bitrix.')){if(provider!=='bitrix')throw Error('Только Битрикс');payload=JSON.stringify(bitrixPayload(kind,direction,v.payload));}
 else if(kind.startsWith('cloud.')){if(provider!=='saures-cloud')throw Error('Только SAURES Cloud');payload=JSON.stringify(cloudPayload(kind,direction,v.payload));}
 else if(kind.startsWith('telephony.')){if(provider!=='telephony')throw Error('Только телефония');payload=JSON.stringify(telephonyPayload(kind,direction,v.payload));}
 else if(kind.startsWith('mail.')){if(provider!=='email')throw Error('Только почта');payload=JSON.stringify(mailPayload(kind,direction,v.payload));}
 else if(kind.startsWith('messenger.')){if(provider!=='telegram'&&provider!=='max')throw Error('Только Telegram или MAX');payload=JSON.stringify(messengerPayload(kind,direction,v.payload));}
 else if(kind.startsWith('cdek.')){if(provider!=='cdek')throw Error('Только СДЭК');payload=JSON.stringify(cdekPayload(kind,direction,v.payload));}
 else{if(provider!=='unf')throw Error('Только УНФ');payload=JSON.stringify(unfPayload(kind,direction,v.payload));}
 const hash=createHash('sha256').update(JSON.stringify([provider,direction,kind,payload])).digest('hex');return{provider,direction,event_key:v.event_key,kind,payload,payload_hash:hash};}
export function sameEvent(previousHash:string,newHash:string){return previousHash===newHash;}
export function runnable(state:string,attempts:number,nextAt:Date,now:Date){return ['queued','retry_wait'].includes(state)&&Number.isInteger(attempts)&&attempts>=0&&attempts<3&&nextAt<=now;}
export function attemptResult(attempt:number,outcome:'ok'|'transient'|'permanent',now:Date){if(!Number.isInteger(attempt)||attempt<1||attempt>3)throw Error('Недопустимый номер попытки');if(outcome==='ok')return{state:'succeeded' as State,next_at:now};if(outcome==='permanent'||attempt===3)return{state:'failed' as State,next_at:now};return{state:'retry_wait' as State,next_at:new Date(now.getTime()+[0,5000,15000][attempt])};}
export function simulatedPing(failFirst:number,attempt:number){return attempt<=failFirst?'transient':'ok';}
export function orderCheck(source:string){return source==='bitrix'||source==='bitrix-demo'?{decision:'match_existing_document',external_write:false}:{decision:'check_only',external_write:false};}
// Revalidate persisted envelope before dispatch. Corrupt records must never reach an adapter.
export function verifiedEventPayload(e:{provider:string;direction:string;kind:string;event_key:string;payload:string;payload_hash:string}):unknown {
 const payload:unknown=JSON.parse(e.payload);
 const normalized=integrationInput({provider:e.provider,direction:e.direction,kind:e.kind,event_key:e.event_key,payload});
 if(normalized.payload!==e.payload||!sameEvent(normalized.payload_hash,e.payload_hash))throw Error('Повреждённое событие');
 return payload;
}
