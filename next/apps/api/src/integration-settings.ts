import {demoDatabasePort} from '../../../packages/core/demo-db';
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,HttpCode,HttpException,InternalServerErrorException,NotFoundException,Param,Patch,Post,Req,ServiceUnavailableException,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {AuthGuard,Request} from './auth';
import {Database,requireDemo} from './db';
import {verifyWriteActor} from './domain-authority';
import {configAccountKey,configId,configLabel,configObject,configProvider,configRevision,credentialSlots,IntegrationKeyring,providerSettings,requiredSlots,secretOperations,settingsComplete,staffIds,type ConfigProvider,type ConfigSettings,type SecretOperation,type SecretPacket} from './integration-settings-data';

type T=Prisma.TransactionClient;
type CheckState='LOCAL_VALID'|'LOCAL_INCOMPLETE'|'LOCAL_KEY_UNAVAILABLE';
type Account={id:bigint;provider:ConfigProvider;account_key:string;label:string;settings:unknown;active:boolean;enabled_requested:boolean;revision:bigint;checked_revision:bigint|null;checked_at:Date|null;check_state:CheckState|null};
type Presence={account_id:bigint;slot:string};
type Assignment={account_id:bigint;user_id:bigint};
type SecretRow=Presence&SecretPacket;
const accountColumns=Prisma.sql`id,provider,account_key,label,settings,active,enabled_requested,revision,checked_revision,checked_at,check_state`;
const states:Record<CheckState,'complete'|'incomplete'|'unavailable'>={LOCAL_VALID:'complete',LOCAL_INCOMPLETE:'incomplete',LOCAL_KEY_UNAVAILABLE:'unavailable'};
const actions=['integration.settings.create','integration.settings.update','integration.settings.check.complete','integration.settings.check.incomplete','integration.settings.check.unavailable','integration.settings.intent.enable','integration.settings.intent.disable','integration.settings.archive','integration.settings.archive_clear','integration.settings.restore'] as const;
type Action=typeof actions[number];
const blocked='BLOCKED_EXTERNAL' as const;
const conflict=()=>new ConflictException({statusCode:409,code:'INTEGRATION_SETTINGS_CONFLICT',message:'Состояние настроек изменилось или несовместимо. Обновите карточку.'});
const unavailable=()=>new ServiceUnavailableException({statusCode:503,code:'INTEGRATION_KEY_UNAVAILABLE',message:'Локальный ключ хранения credentials недоступен.'});
// Express's JSON parser runs before authenticated controllers. SyntaxError
// messages may contain the offending request bytes. This handler is installed
// directly after body parsing and never forwards/logs a credential or local
// catalog source/pricing route error (real_preflight inputs are not public).
export function redactIntegrationBodyError(error:unknown,request:{path?:string},response:{statusCode:number;setHeader:(name:string,value:string)=>void;end:(body:string)=>void},next:(e:unknown)=>void){
 if(typeof request.path!=='string'||!/^\/api\/pilot\/(?:integrations\/settings|catalog\/pricing|sales\/deals\/[^/]+\/items)(?:\/|$)/i.test(request.path)){next(error);return}
 const status=!!error&&typeof error==='object'&&('status' in error&&error.status===413||'type' in error&&error.type==='entity.too.large')?413:400;
 response.statusCode=status;response.setHeader('Content-Type','application/json; charset=utf-8');
 response.end(JSON.stringify({statusCode:status,message:status===413?'Тело запроса слишком велико':'Некорректное тело запроса'}));
}
function parse<R>(f:()=>R):R{try{return f()}catch{throw new BadRequestException('Некорректные настройки интеграции')}}
function admin(r:Request){if(r.actor.role!=='admin')throw new ForbiddenException()}
async function transaction<R>(db:Database,r:Request,fn:(t:T)=>Promise<R>){
 admin(r);
 try{
  requireDemo();
  return await db.$transaction(async t=>{
   const [identity]=await t.$queryRaw<{ok:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AS ok`;
   if(identity?.ok!==true||(await t.meta.findUnique({where:{key:'mode'}}))?.value!=='demo')throw new ForbiddenException();
   await verifyWriteActor(t,r);return fn(t);
  },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable});
 }catch(e){
  if(e instanceof HttpException)throw e;
  if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503','23514'].includes(String(e.meta?.code)))))throw conflict();
  // Never expose or log raw Prisma, crypto or input errors from this surface.
  throw new InternalServerErrorException('Локальные настройки интеграции недоступны');
 }
}
async function row(t:T,i:bigint,lock=false){
 const result=await t.$queryRaw<Account[]>`SELECT ${accountColumns} FROM saures_pilot.pilot_integration_accounts WHERE id=${i}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
 if(result.length!==1)throw new NotFoundException();return result[0];
}
async function audit(t:T,r:Request,i:bigint,action:Action){await t.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id:i}})}
function metadata(a:Account,presence:Presence[],staff:Assignment[]){
 let settings:ConfigSettings;try{settings=providerSettings(configProvider(a.provider),a.settings);configAccountKey(a.account_key);configLabel(a.label)}catch{throw conflict()}
 const slots=credentialSlots[a.provider],own=presence.filter(p=>p.account_id===a.id);
 if(own.some(p=>!slots.includes(p.slot))||new Set(own.map(p=>p.slot)).size!==own.length)throw conflict();
 if(a.check_state===null?(a.checked_revision!==null||a.checked_at!==null):(!states[a.check_state]||a.checked_revision!==a.revision||a.checked_at===null))throw conflict();
 if(a.enabled_requested&&(!a.active||a.check_state!=='LOCAL_VALID'))throw conflict();
 return {id:String(a.id),provider:a.provider,account_key:a.account_key,label:a.label,settings,
  active:a.active,staff_user_ids:staff.filter(s=>s.account_id===a.id).map(s=>String(s.user_id)),
  secret_presence:Object.fromEntries(slots.map(s=>[s,own.some(p=>p.slot===s)])),revision:String(a.revision),enabled_requested:a.enabled_requested,
  local_check:{status:a.check_state===null?'not_checked':states[a.check_state],revision:a.checked_revision===null?null:String(a.checked_revision)},runtime:blocked,network:false as const};
}
async function presence(t:T,i?:bigint){return t.$queryRaw<Presence[]>`SELECT account_id,slot FROM saures_pilot.pilot_integration_account_secrets ${i===undefined?Prisma.empty:Prisma.sql`WHERE account_id=${i}`} ORDER BY account_id,slot`}
async function assignments(t:T,i?:bigint){return t.$queryRaw<Assignment[]>`SELECT account_id,user_id FROM saures_pilot.pilot_integration_account_staff ${i===undefined?Prisma.empty:Prisma.sql`WHERE account_id=${i}`} ORDER BY account_id,user_id`}
async function accountDto(t:T,a:Account){return metadata(a,await presence(t,a.id),await assignments(t,a.id))}
function keyAvailable(){try{const k=IntegrationKeyring.load();k.dispose();return true}catch{return false}}
function requireRevision(a:Account,expected:bigint){if(a.revision!==expected||a.revision>=9223372036854775807n)throw conflict()}
async function requireStaff(t:T,ids:bigint[]){
 if(!ids.length)return;
 const found=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.users WHERE id IN (${Prisma.join(ids)}) AND active=1 AND role IN ('admin','manager') ORDER BY id FOR SHARE`;
 if(found.length!==ids.length||found.some((r,i)=>r.id!==ids[i]))throw new BadRequestException('Недопустимый сотрудник');
}
async function saveStaff(t:T,i:bigint,ids:bigint[]|undefined){
 if(ids===undefined)return;await requireStaff(t,ids);
 await t.$executeRaw`DELETE FROM saures_pilot.pilot_integration_account_staff WHERE account_id=${i}`;
 for(const uid of ids)if(await t.$executeRaw`INSERT INTO saures_pilot.pilot_integration_account_staff(account_id,user_id) VALUES (${i},${uid})`!==1)throw conflict();
}
function binding(a:Account,slot:string){return {account_id:a.id,provider:a.provider,account_key:a.account_key,slot}}
async function saveSecrets(t:T,a:Account,settings:ConfigSettings,ops:Map<string,SecretOperation>){
 const existing=await presence(t,a.id),next=new Set(existing.map(p=>p.slot));
 if(existing.some(p=>!credentialSlots[a.provider].includes(p.slot)))throw conflict();
 for(const [slot,op] of ops){if(op.op==='clear')next.delete(slot);else next.add(slot)}
 if(a.provider==='speechkit'&&[...next].some(s=>s!==settings.auth_kind))throw new BadRequestException('Очистите credentials другого типа SpeechKit');
 let keyring:IntegrationKeyring|undefined;
 try{
  if([...ops.values()].some(op=>op.op==='replace')){try{keyring=IntegrationKeyring.load()}catch{throw unavailable()}}
  for(const [slot,op] of ops){
   if(op.op==='clear'){await t.$executeRaw`DELETE FROM saures_pilot.pilot_integration_account_secrets WHERE account_id=${a.id} AND slot=${slot}`;continue}
   const p=keyring!.encrypt(binding(a,slot),op.value);
   const count=await t.$executeRaw`INSERT INTO saures_pilot.pilot_integration_account_secrets(account_id,slot,key_id,wrap_nonce,wrapped_dek,wrap_tag,data_nonce,ciphertext,data_tag)
    VALUES (${a.id},${slot},${p.key_id},${p.wrap_nonce},${p.wrapped_dek},${p.wrap_tag},${p.data_nonce},${p.ciphertext},${p.data_tag})
    ON CONFLICT(account_id,slot) DO UPDATE SET key_id=excluded.key_id,wrap_nonce=excluded.wrap_nonce,wrapped_dek=excluded.wrapped_dek,wrap_tag=excluded.wrap_tag,data_nonce=excluded.data_nonce,ciphertext=excluded.ciphertext,data_tag=excluded.data_tag`;
   if(count!==1)throw conflict();
  }
 }finally{keyring?.dispose()}
}
async function localCheck(t:T,a:Account):Promise<CheckState>{
 const s=providerSettings(a.provider,a.settings),secrets=await t.$queryRaw<SecretRow[]>`SELECT account_id,slot,key_id,wrap_nonce,wrapped_dek,wrap_tag,data_nonce,ciphertext,data_tag FROM saures_pilot.pilot_integration_account_secrets WHERE account_id=${a.id} ORDER BY slot`;
 let keyring:IntegrationKeyring;
 try{keyring=IntegrationKeyring.load()}catch{return 'LOCAL_KEY_UNAVAILABLE'}
 try{
  if(secrets.some(p=>!credentialSlots[a.provider].includes(p.slot)||!keyring.authentic(binding(a,p.slot),p)))return 'LOCAL_KEY_UNAVAILABLE';
  const slots=requiredSlots(a.provider,s);
  if(!settingsComplete(a.provider,s)||secrets.length!==slots.length||slots.some(k=>!secrets.some(p=>p.slot===k)))return 'LOCAL_INCOMPLETE';
  return 'LOCAL_VALID';
 }finally{keyring.dispose()}
}
@Controller('api/pilot/integrations/settings') @UseGuards(AuthGuard)
export class IntegrationSettingsController{
 constructor(private readonly db:Database){}
 @Get() async list(@Req() r:Request){return transaction(this.db,r,async t=>{
  const accounts=await t.$queryRaw<Account[]>`SELECT ${accountColumns} FROM saures_pilot.pilot_integration_accounts ORDER BY provider,account_key,id`,p=await presence(t),s=await assignments(t);
  return {accounts:accounts.map(a=>metadata(a,p,s)),runtime:blocked,network:false,key_available:keyAvailable()};
 })}
 @Get('staff') async staff(@Req() r:Request){return transaction(this.db,r,async t=>{
  const rows=await t.$queryRaw<{id:bigint;name:string;role:'admin'|'manager'}[]>`SELECT id,name,role FROM saures_pilot.users WHERE active=1 AND role IN ('admin','manager') ORDER BY name,id`;
  return {staff:rows.map(u=>({id:String(u.id),name:u.name,role:u.role}))};
 })}
 @Get(':id') async detail(@Req() r:Request,@Param('id') raw:string){admin(r);const i=parse(()=>configId(raw));return transaction(this.db,r,async t=>accountDto(t,await row(t,i)))}
 @Get(':id/events') async events(@Req() r:Request,@Param('id') raw:string){admin(r);const i=parse(()=>configId(raw));return transaction(this.db,r,async t=>{
  await row(t,i);
  const events=await t.$queryRaw<{id:bigint;action:Action;actor_id:bigint;created_at:Date}[]>`SELECT id,action,actor_id,created_at FROM saures_pilot.pilot_audit WHERE entity_id=${i} AND action IN (${Prisma.join(actions)}) ORDER BY id DESC LIMIT 50`;
  return {events:events.map(e=>({id:String(e.id),action:e.action,actor_id:String(e.actor_id),created_at:e.created_at.toISOString()}))};
 })}
 @Post() async create(@Req() r:Request,@Body() body:unknown){
  admin(r);const input=parse(()=>{const x=configObject(body,['provider','account_key','label','settings'],['secrets','staff_user_ids']),provider=configProvider(x.provider);return {provider,account_key:configAccountKey(x.account_key),label:configLabel(x.label),settings:providerSettings(provider,x.settings),ops:secretOperations(provider,x.secrets===undefined?{}:x.secrets),staff:x.staff_user_ids===undefined?undefined:staffIds(x.staff_user_ids)}});
  return transaction(this.db,r,async t=>{
   const [a]=await t.$queryRaw<Account[]>`INSERT INTO saures_pilot.pilot_integration_accounts(provider,account_key,label,settings) VALUES (${input.provider},${input.account_key},${input.label},${JSON.stringify(input.settings)}::jsonb) ON CONFLICT(provider,account_key) DO NOTHING RETURNING ${accountColumns}`;
   if(!a)throw conflict();await saveStaff(t,a.id,input.staff);await saveSecrets(t,a,input.settings,input.ops);await audit(t,r,a.id,'integration.settings.create');return accountDto(t,a);
  });
 }
 @Patch(':id') async update(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  admin(r);const i=parse(()=>configId(raw)),x=parse(()=>configObject(body,['revision','label','settings'],['secrets','staff_user_ids'])),expected=parse(()=>configRevision(x.revision));
  return transaction(this.db,r,async t=>{
   const a=await row(t,i,true);requireRevision(a,expected);if(!a.active)throw conflict();
   const input=parse(()=>({label:configLabel(x.label),settings:providerSettings(a.provider,x.settings),ops:secretOperations(a.provider,x.secrets===undefined?{}:x.secrets),staff:x.staff_user_ids===undefined?undefined:staffIds(x.staff_user_ids)}));
   await saveStaff(t,a.id,input.staff);await saveSecrets(t,a,input.settings,input.ops);
   const [updated]=await t.$queryRaw<Account[]>`UPDATE saures_pilot.pilot_integration_accounts SET label=${input.label},settings=${JSON.stringify(input.settings)}::jsonb,revision=revision+1,enabled_requested=false,checked_revision=NULL,checked_at=NULL,check_state=NULL WHERE id=${i} AND revision=${expected} AND active RETURNING ${accountColumns}`;
   if(!updated)throw conflict();await audit(t,r,i,'integration.settings.update');return accountDto(t,updated);
  });
 }
 @Post(':id/check') @HttpCode(200) async check(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  admin(r);const i=parse(()=>configId(raw)),x=parse(()=>configObject(body,['revision'])),expected=parse(()=>configRevision(x.revision));
  return transaction(this.db,r,async t=>{
   const a=await row(t,i,true);requireRevision(a,expected);if(!a.active)throw conflict();const state=await localCheck(t,a);
   const [updated]=await t.$queryRaw<Account[]>`UPDATE saures_pilot.pilot_integration_accounts SET revision=revision+1,checked_revision=revision+1,checked_at=now(),check_state=${state},enabled_requested=enabled_requested AND ${state==='LOCAL_VALID'} WHERE id=${i} AND revision=${expected} AND active RETURNING ${accountColumns}`;
   if(!updated)throw conflict();await audit(t,r,i,`integration.settings.check.${states[state]}`);return accountDto(t,updated);
  });
 }
 @Post(':id/intent') @HttpCode(200) async intent(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  admin(r);const i=parse(()=>configId(raw)),x=parse(()=>configObject(body,['revision','enabled_requested'])),expected=parse(()=>configRevision(x.revision)),enabled=x.enabled_requested;
  if(typeof enabled!=='boolean')throw new BadRequestException();
  return transaction(this.db,r,async t=>{
   const a=await row(t,i,true);requireRevision(a,expected);if(!a.active)throw conflict();
   if(enabled&&(a.check_state!=='LOCAL_VALID'||a.checked_revision!==a.revision||await localCheck(t,a)!=='LOCAL_VALID'))throw conflict();
   const [updated]=await t.$queryRaw<Account[]>`UPDATE saures_pilot.pilot_integration_accounts SET enabled_requested=${enabled},revision=revision+1,checked_revision=CASE WHEN checked_revision IS NULL THEN NULL ELSE revision+1 END WHERE id=${i} AND revision=${expected} AND active RETURNING ${accountColumns}`;
   if(!updated)throw conflict();await audit(t,r,i,enabled?'integration.settings.intent.enable':'integration.settings.intent.disable');return accountDto(t,updated);
  });
 }
 private async lifecycle(r:Request,raw:string,body:unknown,active:boolean){
  admin(r);const i=parse(()=>configId(raw)),x=parse(()=>configObject(body,['revision'],active?[]:['clear_secrets'])),expected=parse(()=>configRevision(x.revision));
  if(x.clear_secrets!==undefined&&typeof x.clear_secrets!=='boolean')throw new BadRequestException();
  return transaction(this.db,r,async t=>{
   const a=await row(t,i,true);requireRevision(a,expected);if(a.active===active)throw conflict();
   if(!active&&x.clear_secrets===true)await t.$executeRaw`DELETE FROM saures_pilot.pilot_integration_account_secrets WHERE account_id=${i}`;
   const [updated]=await t.$queryRaw<Account[]>`UPDATE saures_pilot.pilot_integration_accounts SET active=${active},enabled_requested=false,revision=revision+1,checked_revision=NULL,checked_at=NULL,check_state=NULL WHERE id=${i} AND revision=${expected} AND active=${!active} RETURNING ${accountColumns}`;
   if(!updated)throw conflict();await audit(t,r,i,active?'integration.settings.restore':x.clear_secrets===true?'integration.settings.archive_clear':'integration.settings.archive');return accountDto(t,updated);
  });
 }
 @Post(':id/archive') @HttpCode(200) archive(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.lifecycle(r,raw,body,false)}
 @Post(':id/restore') @HttpCode(200) restore(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.lifecycle(r,raw,body,true)}
}
