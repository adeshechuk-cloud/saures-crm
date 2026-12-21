import {createCipheriv,createDecipheriv,randomBytes} from 'node:crypto';

export const configProviders=['email','telegram','max','westcall','speechkit'] as const;
export type ConfigProvider=typeof configProviders[number];
export const credentialSlots:Record<ConfigProvider,readonly string[]>={
 email:['imap_password','smtp_password'],telegram:['bot_token','webhook_secret'],
 max:['bot_token','webhook_secret'],westcall:['crm_token'],speechkit:['api_key','iam_token']
};
export type ConfigSettings=Record<string,string|number>;
export type SecretOperation={op:'replace';value:string}|{op:'clear'};
const bad=():never=>{throw Error('Invalid integration configuration')};
const text=(v:unknown,max:number):v is string=>typeof v==='string'&&v.length<=max&&!/[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v);
const plain=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v)&&Object.getPrototypeOf(v)===Object.prototype;
export function configObject(v:unknown,required:readonly string[],optional:readonly string[]=[]){
 if(!plain(v)||required.some(k=>!Object.hasOwn(v,k))||Object.keys(v).some(k=>!required.includes(k)&&!optional.includes(k)))return bad();
 return v;
}
export function configProvider(v:unknown):ConfigProvider{
 if(typeof v!=='string'||!configProviders.includes(v as ConfigProvider))return bad();return v as ConfigProvider;
}
export function configId(v:unknown):bigint{
 if(typeof v!=='string'||!/^[1-9][0-9]{0,18}$/.test(v)||BigInt(v)>9223372036854775807n)return bad();return BigInt(v);
}
export function configRevision(v:unknown):bigint{const n=configId(v);if(n===9223372036854775807n)return bad();return n}
export function configLabel(v:unknown){if(!text(v,120)||!v.trim())return bad();return v.trim()}
export function configAccountKey(v:unknown){if(typeof v!=='string'||!/^[A-Za-z0-9._:-]{1,128}$/.test(v))return bad();return v}
function hostname(v:unknown){
 if(!text(v,253))return bad();if(v==='')return '';
 const s=v.toLowerCase(),parts=s.split('.');
 if(parts.length<2||parts.some(x=>!/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(x))||!/[a-z]/.test(parts.at(-1)!)||['localhost','local','internal','lan','home'].includes(parts.at(-1)!))return bad();
 return s;
}
function mailbox(v:unknown){
 if(!text(v,254))return bad();if(v==='')return '';
 const parts=v.split('@');if(parts.length!==2||!parts[1]||!/^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}$/.test(parts[0])||parts[0].startsWith('.')||parts[0].endsWith('.')||parts[0].includes('..'))return bad();
 return parts[0]+'@'+hostname(parts[1]);
}
export function providerSettings(p:ConfigProvider,v:unknown):ConfigSettings{
 if(p==='email'){
  const x=configObject(v,['email','imap_host','imap_port','imap_username','smtp_host','smtp_port','smtp_username']);
  if(x.imap_port!==993||x.smtp_port!==465&&x.smtp_port!==587||!text(x.imap_username,254)||!text(x.smtp_username,254))return bad();
  return {email:mailbox(x.email),imap_host:hostname(x.imap_host),imap_port:993,imap_username:x.imap_username,smtp_host:hostname(x.smtp_host),smtp_port:x.smtp_port,smtp_username:x.smtp_username};
 }
 if(p==='speechkit'){
  const x=configObject(v,['auth_kind','folder_id']);if(x.auth_kind!=='api_key'&&x.auth_kind!=='iam_token'||typeof x.folder_id!=='string'||!/^[A-Za-z0-9_-]{0,128}$/.test(x.folder_id))return bad();
  return {auth_kind:x.auth_kind,folder_id:x.folder_id};
 }
 configObject(v,[]);return {};
}
export function validSecret(p:ConfigProvider,slot:string,v:unknown):v is string{
 if(!credentialSlots[p].includes(slot)||!text(v,4096)||!v.length||Buffer.byteLength(v,'utf8')>4096)return false;
 if(p==='email')return true; // passwords are byte-exact, never trimmed
 if(p==='telegram'&&slot==='webhook_secret')return /^[A-Za-z0-9_-]{1,256}$/.test(v);
 return /^[!-~]+$/.test(v); // local format only; not a provider authentication check
}
export function secretOperations(p:ConfigProvider,v:unknown):Map<string,SecretOperation>{
 const x=configObject(v,[],credentialSlots[p]),out=new Map<string,SecretOperation>();
 for(const [slot,raw] of Object.entries(x)){
  if(!plain(raw))return bad();
  if(raw.op==='clear'){configObject(raw,['op']);out.set(slot,{op:'clear'})}
  else if(raw.op==='replace'){configObject(raw,['op','value']);if(!validSecret(p,slot,raw.value))return bad();out.set(slot,{op:'replace',value:raw.value})}
  else return bad();
 }
 return out;
}
export function staffIds(v:unknown):bigint[]{
 if(!Array.isArray(v)||v.length>100)return bad();const ids=Array.from(v,configId);if(new Set(ids).size!==ids.length)return bad();return ids.sort((a,b)=>a<b?-1:a>b?1:0);
}
export function requiredSlots(p:ConfigProvider,s:ConfigSettings):readonly string[]{
 if(p==='speechkit')return [String(s.auth_kind)];return credentialSlots[p];
}
export function settingsComplete(p:ConfigProvider,s:ConfigSettings){
 if(p==='email')return ['email','imap_host','imap_username','smtp_host','smtp_username'].every(k=>typeof s[k]==='string'&&String(s[k]).trim().length>0);
 return true;
}

export type SecretBinding={account_id:bigint;provider:ConfigProvider;account_key:string;slot:string};
export type SecretPacket={key_id:string;wrap_nonce:Uint8Array;wrapped_dek:Uint8Array;wrap_tag:Uint8Array;data_nonce:Uint8Array;ciphertext:Uint8Array;data_tag:Uint8Array};
const keyId=(v:unknown):v is string=>typeof v==='string'&&/^[A-Za-z0-9_-]{1,32}$/.test(v);
function aad(b:SecretBinding,key:string,purpose:'wrap'|'data'){
 return Buffer.from(JSON.stringify(['saures.crm.integration.secret.v1',purpose,String(b.account_id),b.provider,b.account_key,b.slot,key]),'utf8');
}
function seal(key:Buffer,context:Buffer,bytes:Buffer){
 const nonce=randomBytes(12),cipher=createCipheriv('aes-256-gcm',key,nonce);cipher.setAAD(context);
 return {nonce,bytes:Buffer.concat([cipher.update(bytes),cipher.final()]),tag:cipher.getAuthTag()};
}
function open(key:Buffer,context:Buffer,nonce:Uint8Array,tag:Uint8Array,encrypted:Uint8Array){
 if(nonce.byteLength!==12||tag.byteLength!==16)throw Error('Credential unavailable');
 const decipher=createDecipheriv('aes-256-gcm',key,nonce);decipher.setAAD(context);decipher.setAuthTag(tag);
 return Buffer.concat([decipher.update(encrypted),decipher.final()]);
}
/** Separate operator-owned keyring, no generated fallback, no network. */
export class IntegrationKeyring{
 private constructor(private readonly active:string,private readonly keys:Map<string,Buffer>){}
 static load(env:Record<string,string|undefined>=process.env){
  const raw=env.SAURES_INTEGRATION_KEYRING,active=env.SAURES_INTEGRATION_ACTIVE_KEY_ID;
  if(!raw||raw.length>65536||!keyId(active))throw Error('Credential key unavailable');
  let obj:unknown;try{obj=JSON.parse(raw)}catch{throw Error('Credential key unavailable')}
  if(!plain(obj)||Object.keys(obj).length>32||!Object.hasOwn(obj,active))throw Error('Credential key unavailable');
  const keys=new Map<string,Buffer>();
  try{
   for(const [id,value] of Object.entries(obj)){
    if(!keyId(id)||typeof value!=='string'||!/^[A-Za-z0-9+/]{43}=$/.test(value))throw Error('Credential key unavailable');
    const bytes=Buffer.from(value,'base64');if(bytes.length!==32||bytes.toString('base64')!==value){bytes.fill(0);throw Error('Credential key unavailable')}keys.set(id,bytes);
   }
   return new IntegrationKeyring(active,keys);
  }catch{for(const k of keys.values())k.fill(0);throw Error('Credential key unavailable')}
 }
 dispose(){for(const key of this.keys.values())key.fill(0);this.keys.clear()}
 encrypt(b:SecretBinding,value:string):SecretPacket{
  if(!validSecret(b.provider,b.slot,value))throw Error('Credential unavailable');
  const kek=this.keys.get(this.active);if(!kek)throw Error('Credential key unavailable');
  const dek=randomBytes(32),plaintext=Buffer.from(value,'utf8');
  try{
   const wrap=seal(kek,aad(b,this.active,'wrap'),dek),data=seal(dek,aad(b,this.active,'data'),plaintext);
   return {key_id:this.active,wrap_nonce:wrap.nonce,wrapped_dek:wrap.bytes,wrap_tag:wrap.tag,data_nonce:data.nonce,ciphertext:data.bytes,data_tag:data.tag};
  }finally{dek.fill(0);plaintext.fill(0)}
 }
 authentic(b:SecretBinding,p:SecretPacket):boolean{
  let dek:Buffer|undefined,plaintext:Buffer|undefined;
  try{
   const kek=this.keys.get(p.key_id);if(!kek||p.wrapped_dek.byteLength!==32||p.ciphertext.byteLength<1||p.ciphertext.byteLength>8192)return false;
   dek=open(kek,aad(b,p.key_id,'wrap'),p.wrap_nonce,p.wrap_tag,p.wrapped_dek);
   if(dek.length!==32)return false;
   plaintext=open(dek,aad(b,p.key_id,'data'),p.data_nonce,p.data_tag,p.ciphertext);
   const value=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(plaintext);return validSecret(b.provider,b.slot,value);
  }catch{return false}finally{dek?.fill(0);plaintext?.fill(0)}
 }
}
