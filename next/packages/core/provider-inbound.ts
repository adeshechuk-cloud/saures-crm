// Offline parsing only. No router, network, provider registration, CRM mapping or DB writes.
// BLOCKED_EXTERNAL: endpoint account/provider is trusted server routing, not request payload.
// Decimal int64 IDs are accepted as strings; unsafe JS JSON numbers are rejected (no lossy conversion).
import {createHash,timingSafeEqual} from 'node:crypto';

type Provider='telegram'|'max'|'westcall';
type Base={provider:Provider;accountId:string;secret:string};
type MessengerScope=Base&{provider:'telegram'|'max';dialogs:readonly {chatId:string;senderId:string}[]};
type CallScope=Base&{provider:'westcall';parties:readonly {user:string;phone:string}[]};
export type ProviderScope=MessengerScope|CallScope;
export type OfflineInput={provider:Provider;accountId:string;bodyJson:string;headerSecret?:unknown;operation?:unknown};
type Identity={provider:Provider;accountId:string;eventKey:string;entityKey:string;payloadHash:string};
export type OfflineEvent=Identity&({kind:'text_message';chatId:string;senderId:string;messageId:string;text:string}|{kind:'call_history';callId:string;status:'Success'|'Missed'});
const reject=(code:string):never=>{throw new Error(code)};
const digest=(value:string)=>createHash('sha256').update(value,'utf8').digest('hex');
const key=(parts:readonly string[])=>digest(JSON.stringify(parts));
function obj(value:unknown):Record<string,unknown>{
 if(value===null||typeof value!=='object'||Array.isArray(value))return reject('PAYLOAD_INVALID');
 return value as Record<string,unknown>;
}
function bounded(x:unknown,max:number):string{
 if(typeof x!=='string'||!x.trim()||x.length>max||x.includes('\0'))return reject('FIELD_INVALID');
 return x;
}
function account(x:unknown):string{
 const s=bounded(x,128);if(!/^[A-Za-z0-9._-]+$/.test(s))return reject('SCOPE_INVALID');return s;
}
function id(x:unknown,signed=false):string{
 if(typeof x==='number'){
  if(!Number.isSafeInteger(x))return reject('ID_PRECISION_UNSAFE');
  x=String(x);
 }
 if(typeof x!=='string'||!/^(-?[1-9][0-9]{0,18})$/.test(x))return reject('ID_INVALID');
 const n=BigInt(x);if(n>9223372036854775807n||n<(-9223372036854775808n)||(!signed&&n<1n))return reject('ID_INVALID');
 return x;
}
function secretOK(expected:unknown,provided:unknown){
 // Fixed-length digests avoid equality short-circuit by secret bytes; inputs must be bounded.
 if(typeof expected!=='string'||expected.length<16||expected.length>256||typeof provided!=='string'||provided.length>256) return false;
 // Hash UTF-16 code units rather than replacement-encoded malformed Unicode; equality stays exact.
 return timingSafeEqual(createHash('sha256').update(expected,'utf16le').digest(),createHash('sha256').update(provided,'utf16le').digest());
}
const numericMarker='\u0000saures_numeric_lexeme';
export class PreservedNumericLexeme {
 constructor(readonly raw:string){Object.freeze(this)}
}
function validateJsonLexemes(raw:string,preserveNonIntegerLexemes:boolean):string{
 // Validate the bounded wire representation before JS changes numeric precision or drops duplicate
 // object keys. No float/exponent syntax, unsafe integers or negative zero is supported here.
 const replacements:{start:number;end:number;value:string}[]=[];
 let i=0,nodes=0;
 const ws=()=>{while(i<raw.length&&' \t\r\n'.includes(raw[i]))i++};
 const invalid=()=>reject('PAYLOAD_INVALID');
 function str():string{
  if(raw[i++]!=='"')return invalid();
  const start=i-1;
  while(i<raw.length){
   const ch=raw[i++];
   if(ch==='\\'){if(i===raw.length)return invalid();i++;continue}
   if(ch==='"'){
    try{return JSON.parse(raw.slice(start,i)) as string}catch{return invalid()}
   }
  }
  return invalid();
 }
 function value(depth:number):void{
  if(++nodes>4096||depth>16)return reject('BODY_LIMIT');
  ws();const ch=raw[i];
  if(ch==='"'){str();return}
  if(ch==='{'){
   i++;ws();if(raw[i]==='}'){i++;return}
   const keys=new Set<string>();
   for(;;){
    ws();const k=str();
    if(keys.has(k))return reject('DUPLICATE_KEY');
    if(preserveNonIntegerLexemes&&k===numericMarker)return reject('RESERVED_KEY');
    keys.add(k);ws();if(raw[i++]!==':')return invalid();
    value(depth+1);ws();
    const delim=raw[i++];if(delim==='}')return;if(delim!==',')return invalid();
   }
  }
  if(ch==='['){
   i++;ws();if(raw[i]===']'){i++;return}
   for(;;){
    value(depth+1);ws();const delim=raw[i++];
    if(delim===']')return;if(delim!==',')return invalid();
   }
  }
  for(const literal of ['true','false','null'])if(raw.startsWith(literal,i)){i+=literal.length;return}
  if(ch==='-'||(ch!==undefined&&ch>='0'&&ch<='9')){
   const start=i;while(i<raw.length&&/[0-9.eE+\-]/.test(raw[i]))i++;
   const token=raw.slice(start,i);
   if(/[.eE]/.test(token)){
    if(!preserveNonIntegerLexemes)return reject('ID_PRECISION_UNSAFE');
    if(token.length>128||!/^-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?$/.test(token))return invalid();
    replacements.push({start,end:i,value:JSON.stringify({[numericMarker]:token})});return;
   }
   if(!/^-?(0|[1-9][0-9]*)$/.test(token))return invalid();
   if(token==='-0'||token.length>17)return reject('ID_PRECISION_UNSAFE');
   const n=BigInt(token);
   if(n< -9007199254740991n||n>9007199254740991n)return reject('ID_PRECISION_UNSAFE');
   return;
  }
  return invalid();
 }
 value(0);ws();if(i!==raw.length)return invalid();
 if(!replacements.length)return raw;
 const pieces:string[]=[];let cursor=0;
 for(const replacement of replacements){pieces.push(raw.slice(cursor,replacement.start),replacement.value);cursor=replacement.end}
 pieces.push(raw.slice(cursor));return pieces.join('');
}
// Optional mode for provider response frames with ignored decimal fields (e.g. confidence).
// Noninteger/exponent numbers become opaque PreservedNumericLexeme objects, NOT strings/numbers.
// Consumers must validate consumed fields without coercion; ignored decimal metadata stays exact.
export function parseBoundedProviderJson(raw:unknown,options:{preserveNonIntegerLexemes?:boolean}={}):Record<string,unknown>{
 if(typeof raw!=='string'||Buffer.byteLength(raw,'utf8')>65536)return reject('BODY_LIMIT');
 const validated=validateJsonLexemes(raw,options.preserveNonIntegerLexemes===true);
 try{return obj(JSON.parse(validated,options.preserveNonIntegerLexemes===true?(_key,v)=>{
  if(v!==null&&typeof v==='object'&&Object.hasOwn(v,numericMarker))return new PreservedNumericLexeme(v[numericMarker]);
  return v;
 }:undefined))}catch{return reject('PAYLOAD_INVALID')}
}
function canonical(value:unknown):string{
 // Conservative comparison of the entire accepted message object (not delivery envelope).
 // Any unrepresentable int64 or oversized/deep object is rejected, not rounded.
 let count=0;
 function visit(v:unknown,depth:number):string{
  if(++count>4096||depth>16)return reject('BODY_LIMIT');
  if(v===null||typeof v==='boolean'||typeof v==='string')return JSON.stringify(v);
  if(typeof v==='number'){
   if(!Number.isSafeInteger(v))return reject('ID_PRECISION_UNSAFE');
   return JSON.stringify(v);
  }
  if(Array.isArray(v))return '['+v.map(x=>visit(x,depth+1)).join(',')+']';
  const o=obj(v);
  return '{'+Object.keys(o).sort().map(k=>JSON.stringify(k)+':'+visit(o[k],depth+1)).join(',')+'}';
 }
 return visit(value,0);
}
function pairIn(entries:readonly {chatId:string;senderId:string}[],chatId:string,senderId:string){
 if(!Array.isArray(entries)||entries.length>128||!entries.some(p=>p.chatId===chatId&&p.senderId===senderId))return reject('DIALOG_NOT_ALLOWED');
}
function textMessage(scope:MessengerScope,deliveryId:string,chatId:string,senderId:string,messageId:string,text:unknown,message:unknown):OfflineEvent{
 pairIn(scope.dialogs,chatId,senderId);
 const normalizedText=bounded(text,8192);
 const entityKey=key([scope.provider,scope.accountId,'message',chatId,messageId]);
 const eventKey=key([scope.provider,scope.accountId,'message_created',deliveryId]);
 return {provider:scope.provider,accountId:scope.accountId,kind:'text_message',eventKey,entityKey,
  payloadHash:digest(canonical(message)),chatId,senderId,messageId,text:normalizedText};
}
export function normalizeProviderInbound(scope:ProviderScope,input:OfflineInput):OfflineEvent{
 if(account(scope.accountId)!==account(input.accountId)||scope.provider!==input.provider)return reject('SCOPE_MISMATCH');
 if(!['telegram','max','westcall'].includes(scope.provider))return reject('SCOPE_INVALID');
 if(scope.provider!=='westcall'&&!secretOK(scope.secret,input.headerSecret))return reject('AUTH_INVALID');
 const p=parseBoundedProviderJson(input.bodyJson);
 if(scope.provider==='westcall'){
  if(!secretOK(scope.secret,p.crm_token))return reject('AUTH_INVALID');
  // Operation is the configured history endpoint discriminator, not a guessed body field.
  if(input.operation!=='history')return reject('EVENT_UNSUPPORTED');
  const callId=bounded(p.callid,128),status=p.status;
  if(status!=='Success'&&status!=='Missed')return reject('EVENT_UNSUPPORTED');
  const user=bounded(p.user,128),phone=bounded(p.phone,64);
  if(!Array.isArray(scope.parties)||scope.parties.length>128||!scope.parties.some(x=>x.user===user&&x.phone===phone))return reject('PARTY_NOT_ALLOWED');
  // Known fields must exist, but provider-specific time/direction/duration are not interpreted.
  bounded(p.type,32);bounded(p.start,128);
  if(typeof p.duration==='number'){if(!Number.isSafeInteger(p.duration)||p.duration<0)return reject('FIELD_INVALID')}
  else if(typeof p.duration!=='string'||!/^[0-9]{1,10}$/.test(p.duration))return reject('FIELD_INVALID');
  if(p.link!==undefined)bounded(p.link,2048); // never return or open recording URI
  const data=Object.fromEntries(Object.entries(p).filter(([field])=>field!=='crm_token'));
  const entityKey=key([scope.provider,scope.accountId,'history',callId]);
  return {provider:scope.provider,accountId:scope.accountId,kind:'call_history',eventKey:entityKey,entityKey,payloadHash:digest(canonical(data)),callId,status};
 }
 if(scope.provider==='telegram'){
  // Limit to new text-bearing messages. No edits, channel posts or callback queries.
  if(Object.keys(p).some(k=>k!=='update_id'&&k!=='message')||!p.message)return reject('EVENT_UNSUPPORTED');
  const updateId=id(p.update_id),m=obj(p.message),chat=obj(m.chat),sender=obj(m.from);
  if(sender.is_bot!==false||['photo','video','document','audio','voice','sticker','animation','contact','location','poll'].some(k=>k in m)) return reject('EVENT_UNSUPPORTED');
  return textMessage(scope,updateId,id(chat.id,true),id(sender.id),id(m.message_id),m.text,m);
 }
 if(p.update_type!=='message_created')return reject('EVENT_UNSUPPORTED');
 const m=obj(p.message),recipient=obj(m.recipient),sender=obj(m.sender),body=obj(m.body);
 if(sender.is_bot!==false||body.attachments!==undefined&&(!Array.isArray(body.attachments)||body.attachments.length!==0))return reject('EVENT_UNSUPPORTED');
 // Require confirmed chat ID. Direct-user-only payload without chat ID is not a qualified shape.
 const chatId=id(recipient.chat_id,true),senderId=id(sender.user_id),mid=bounded(body.mid,128);
 return textMessage(scope,mid,chatId,senderId,mid,body.text,m);
}
export function classifyProviderReplay(previous:Pick<OfflineEvent,'eventKey'|'entityKey'|'payloadHash'>,next:Pick<OfflineEvent,'eventKey'|'entityKey'|'payloadHash'>):'distinct'|'duplicate'|'conflict'{
 if(previous.eventKey!==next.eventKey&&previous.entityKey!==next.entityKey)return 'distinct';
 return previous.payloadHash===next.payloadHash?'duplicate':'conflict';
}



