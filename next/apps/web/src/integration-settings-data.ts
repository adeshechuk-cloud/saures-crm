import {isId,nextRevision} from './custom-fields-data';
export const providers=['email','westcall','speechkit','max','telegram'] as const;
export type Provider=typeof providers[number];
export const providerLabels:Record<Provider,string>={email:'Электронная почта · IMAP / SMTP',westcall:'WestCall · телефония',speechkit:'Yandex SpeechKit',max:'MAX · бот',telegram:'Telegram · бот'};
export const descriptions:Record<Provider,string>={
 email:'Хранение отдельных настроек IMAP и SMTP для каждого почтового аккаунта.',
 westcall:'Подготовка входящего CRM-токена. Приём звонков и получение записей не подключены.',
 speechkit:'Подготовка авторизации распознавания. Отправка аудио не выполняется.',
 max:'Поддерживается настройка бота. Личная учётная запись и её история не поддерживаются.',
 telegram:'Поддерживается настройка бота. Личная учётная запись и её история не поддерживаются.'
};
export const secretLabels:Record<string,string>={imap_password:'Пароль IMAP',smtp_password:'Пароль SMTP',bot_token:'Токен бота',webhook_secret:'Секрет webhook',crm_token:'CRM-токен',api_key:'API-ключ',iam_token:'IAM-токен'};
export const slots:Record<Provider,readonly string[]>={email:['imap_password','smtp_password'],westcall:['crm_token'],speechkit:['api_key','iam_token'],max:['bot_token','webhook_secret'],telegram:['bot_token','webhook_secret']};
export type Settings=Record<string,string|number>;
export type SecretChange={op:'clear'}|{op:'replace';value:string};
export type SecretChanges=Record<string,SecretChange>;
export const checks=['not_checked','complete','incomplete','unavailable'] as const;
export type Check=typeof checks[number];
export type Account={id:string;provider:Provider;account_key:string;label:string;settings:Settings;secret_presence:Record<string,boolean>;revision:string;enabled_requested:boolean;local_check:{status:Check;revision:string|null};active:boolean;staff_user_ids:string[];runtime:'BLOCKED_EXTERNAL';network:false};
export type Staff={id:string;name:string;role:'admin'|'manager'};
export type Inventory={accounts:Account[];runtime:'BLOCKED_EXTERNAL';network:false;key_available:boolean};
const obj=(x:unknown):x is Record<string,unknown>=>!!x&&typeof x==='object'&&!Array.isArray(x);
const exact=(x:Record<string,unknown>,keys:readonly string[])=>Object.keys(x).length===keys.length&&keys.every(k=>Object.hasOwn(x,k));
const idList=(v:unknown):v is string[]=>Array.isArray(v)&&v.length<=100&&v.every(isId)&&new Set(v).size===v.length;
const equalIds=(a:string[],b:string[])=>a.length===b.length&&a.every(id=>b.includes(id));
export const isProvider=(v:unknown):v is Provider=>typeof v==='string'&&(providers as readonly string[]).includes(v);
export const validKey=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9._:-]{1,128}$/.test(v);
const clean=(v:unknown,max:number):v is string=>typeof v==='string'&&v.length<=max&&!/[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v);
export const validLabel=(v:unknown):v is string=>clean(v,120)&&v.length>0&&v===v.trim();
export function defaults(p:Provider):Settings{
 if(p==='email')return {email:'',imap_host:'',imap_port:993,imap_username:'',smtp_host:'',smtp_port:465,smtp_username:''};
 if(p==='speechkit')return {auth_kind:'api_key',folder_id:''};
 return {};
}
function host(v:unknown):string|null{
 if(!clean(v,253))return null;if(!v)return '';
 const s=v.toLowerCase(),parts=s.split('.');
 return parts.length>=2&&parts.every(x=>/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(x))&&/[a-z]/.test(parts.at(-1)!)&&!['localhost','local','internal','lan','home'].includes(parts.at(-1)!)?s:null;
}
function mailbox(v:unknown):string|null{
 if(!clean(v,254))return null;if(!v)return '';
 const parts=v.split('@'),local=parts[0],domain=host(parts[1]);
 return parts.length===2&&!!domain&&/^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$/.test(local)&&!local.startsWith('.')&&!local.endsWith('.')&&!local.includes('..')?local+'@'+domain:null;
}
export function normalizedSettings(p:Provider,v:unknown):Settings|null{
 if(!obj(v)||!exact(v,Object.keys(defaults(p))))return null;
 if(p==='email'){
  const email=mailbox(v.email),imap_host=host(v.imap_host),smtp_host=host(v.smtp_host);
  if(email===null||imap_host===null||smtp_host===null||!clean(v.imap_username,254)||!clean(v.smtp_username,254)||v.imap_port!==993||v.smtp_port!==465&&v.smtp_port!==587)return null;
  return {email,imap_host,imap_port:993,imap_username:v.imap_username,smtp_host,smtp_port:v.smtp_port,smtp_username:v.smtp_username};
 }
 if(p==='speechkit')return (v.auth_kind==='api_key'||v.auth_kind==='iam_token')&&typeof v.folder_id==='string'&&/^[A-Za-z0-9_-]{0,128}$/.test(v.folder_id)?{auth_kind:v.auth_kind,folder_id:v.folder_id}:null;
 return {};
}
export function validSettings(p:Provider,v:unknown):v is Settings{
 const normalized=normalizedSettings(p,v);return !!normalized&&obj(v)&&Object.keys(normalized).every(k=>normalized[k]===v[k]);
}
const validSecret=(p:Provider,k:string,v:unknown)=>clean(v,4096)&&v.length>0&&new TextEncoder().encode(v).byteLength<=4096&&(p==='email'||(p==='telegram'&&k==='webhook_secret'?/^[A-Za-z0-9_-]{1,256}$/.test(v):/^[!-~]+$/.test(v)));
export const validChanges=(p:Provider,v:SecretChanges)=>Object.entries(v).every(([k,c])=>slots[p].includes(k)&&(c.op==='clear'||c.op==='replace'&&validSecret(p,k,c.value)));
export function readAccount(v:unknown):Account|null{
 if(!obj(v)||!exact(v,['id','provider','account_key','label','settings','secret_presence','revision','enabled_requested','local_check','active','staff_user_ids','runtime','network'])||!isId(v.id)||!isProvider(v.provider)||!validKey(v.account_key)||!validLabel(v.label)||!validSettings(v.provider,v.settings)||!isId(v.revision)||typeof v.enabled_requested!=='boolean'||typeof v.active!=='boolean'||!idList(v.staff_user_ids)||v.runtime!=='BLOCKED_EXTERNAL'||v.network!==false)return null;
 const p=v.secret_presence,c=v.local_check;
 if(!obj(p)||!exact(p,slots[v.provider])||!Object.values(p).every(x=>typeof x==='boolean')||!obj(c)||!exact(c,['status','revision'])||!(checks as readonly unknown[]).includes(c.status)||!(c.status==='not_checked'?c.revision===null:c.revision===v.revision)||v.enabled_requested&&(c.status!=='complete'||c.revision!==v.revision)||!v.active&&(v.enabled_requested||c.status!=='not_checked'))return null;
 return v as unknown as Account;
}
export function readInventory(v:unknown):Inventory|null{
 if(!obj(v)||!exact(v,['accounts','runtime','network','key_available'])||v.runtime!=='BLOCKED_EXTERNAL'||v.network!==false||typeof v.key_available!=='boolean'||!Array.isArray(v.accounts))return null;
 const accounts:Account[]=[],ids=new Set<string>(),keys=new Set<string>();
 for(const raw of v.accounts){const a=readAccount(raw);if(!a||ids.has(a.id)||keys.has(a.provider+':'+a.account_key))return null;ids.add(a.id);keys.add(a.provider+':'+a.account_key);accounts.push(a)}
 return {accounts,runtime:'BLOCKED_EXTERNAL',network:false,key_available:v.key_available};
}
export function readStaff(v:unknown):Staff[]|null{
 if(!obj(v)||!exact(v,['staff'])||!Array.isArray(v.staff))return null;
 const staff:Staff[]=[],ids=new Set<string>();
 for(const r of v.staff){if(!obj(r)||!exact(r,['id','name','role'])||!isId(r.id)||!clean(r.name,512)||!r.name.trim()||r.role!=='admin'&&r.role!=='manager'||ids.has(r.id))return null;ids.add(r.id);staff.push(r as Staff)}
 return staff;
}
export type Draft={provider:Provider;account_key:string;label:string;settings:Settings;secrets:SecretChanges;staff_user_ids:string[];base:Account|null};
export const startDraft=(p:Provider,a:Account|null=null):Draft=>({provider:p,account_key:a?.account_key??'',label:a?.label??'',settings:a?{...a.settings}:defaults(p),secrets:{},staff_user_ids:[...(a?.staff_user_ids??[])],base:a});
const equalSettings=(a:Settings,b:Settings)=>Object.keys(a).length===Object.keys(b).length&&Object.keys(a).every(k=>Object.hasOwn(b,k)&&a[k]===b[k]);
export const dirtyDraft=(d:Draft)=>!d.base||d.label!==d.base.label||!equalSettings(d.settings,d.base.settings)||!equalIds(d.staff_user_ids,d.base.staff_user_ids)||Object.keys(d.secrets).length>0;
const plannedPresence=(d:Draft,k:string)=>d.secrets[k]?d.secrets[k].op==='replace':d.base?.secret_presence[k]??false;
export const mismatchedSpeechSecret=(d:Draft)=>d.provider==='speechkit'&&slots.speechkit.some(k=>k!==d.settings.auth_kind&&plannedPresence(d,k));
export function saveBody(d:Draft){
 const settings=normalizedSettings(d.provider,d.settings);
 if(!validKey(d.account_key)||!validLabel(d.label)||!settings||!validChanges(d.provider,d.secrets)||!idList(d.staff_user_ids)||mismatchedSpeechSecret(d))return null;
 return {label:d.label,settings,secrets:d.secrets,...(!d.base||!equalIds(d.staff_user_ids,d.base.staff_user_ids)?{staff_user_ids:d.staff_user_ids}:{}),...(d.base?{revision:d.base.revision}:{provider:d.provider,account_key:d.account_key})};
}
const sameConfig=(a:Account,b:Account)=>a.id===b.id&&a.provider===b.provider&&a.account_key===b.account_key&&a.label===b.label&&equalSettings(a.settings,b.settings)&&equalIds(a.staff_user_ids,b.staff_user_ids);
const sameAccount=(a:Account,b:Account)=>sameConfig(a,b)&&a.active===b.active&&slots[a.provider].every(k=>a.secret_presence[k]===b.secret_presence[k]);
export function saveAck(raw:unknown,d:Draft):Account|null{
 const a=readAccount(raw),b=d.base,s=normalizedSettings(d.provider,d.settings);
 if(!a||!a.active||!s||a.provider!==d.provider||a.account_key!==d.account_key||a.label!==d.label||!equalSettings(a.settings,s)||!equalIds(a.staff_user_ids,d.staff_user_ids)||(b?a.id!==b.id||!nextRevision(b.revision,a.revision):a.revision!=='1')||a.enabled_requested||a.local_check.status!=='not_checked')return null;
 if(!slots[d.provider].every(k=>a.secret_presence[k]===plannedPresence(d,k)))return null;
 return a;
}
export function checkAck(raw:unknown,b:Account):Account|null{
 const a=readAccount(raw);
 if(!a||!sameAccount(a,b)||!nextRevision(b.revision,a.revision)||a.local_check.status==='not_checked'||a.enabled_requested!==(b.enabled_requested&&a.local_check.status==='complete'))return null;
 return a;
}
export function intentAck(raw:unknown,b:Account,want:boolean):Account|null{
 const a=readAccount(raw);
 if(!a||!sameAccount(a,b)||!nextRevision(b.revision,a.revision)||a.enabled_requested!==want||a.local_check.status!==b.local_check.status)return null;
 return a;
}
export function archiveAck(raw:unknown,b:Account,active:boolean,clear=false):Account|null{
 const a=readAccount(raw);
 if(!a||!sameConfig(a,b)||!nextRevision(b.revision,a.revision)||a.active!==active||a.enabled_requested||a.local_check.status!=='not_checked'||!slots[b.provider].every(k=>a.secret_presence[k]===(clear?false:b.secret_presence[k])))return null;
 return a;
}
const prefix='integration.settings.';
export const eventLabels:Record<string,string>={create:'Создание',update:'Изменение настроек','check.complete':'Локальная проверка: формально готово','check.incomplete':'Локальная проверка: неполные настройки','check.unavailable':'Локальная проверка недоступна','intent.enable':'Запрошено будущее включение','intent.disable':'Запрос отменён',archive:'В архив (секреты сохранены)',archive_clear:'В архив (секреты удалены)',restore:'Восстановление'};
export type IntegrationEvent={id:string;action:string;actor_id:string;created_at:string};
export function readEvents(v:unknown):IntegrationEvent[]|null{
 if(!obj(v)||!exact(v,['events'])||!Array.isArray(v.events)||v.events.length>50)return null;
 const events:IntegrationEvent[]=[];let last:bigint|null=null;
 for(const r of v.events){
  if(!obj(r)||!exact(r,['id','action','actor_id','created_at'])||!isId(r.id)||!isId(r.actor_id)||typeof r.action!=='string'||!r.action.startsWith(prefix)||!Object.hasOwn(eventLabels,r.action.slice(prefix.length))||typeof r.created_at!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(r.created_at)||!Number.isFinite(Date.parse(r.created_at))||new Date(r.created_at).toISOString()!==r.created_at||last!==null&&BigInt(r.id)>=last)return null;
  events.push(r as IntegrationEvent);last=BigInt(r.id);
 }
 return events;
}
export const eventLabel=(action:string)=>eventLabels[action.slice(prefix.length)]??'Событие';
