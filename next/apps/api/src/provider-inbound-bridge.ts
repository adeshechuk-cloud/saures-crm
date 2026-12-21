// Internal synthetic fixture bridge only. No HTTP route, polling, socket, bot send or provider receipt.
// Configure the allowlisted fixture and DEMO aliases independently of the untrusted incoming body;
// NEVER compute fixture.eventKey/entityKey/payloadHash from an arbitrary live provider event on import.
import {createHash} from 'node:crypto';
import {Prisma} from '@prisma/client';
import type {Request} from './auth';
import {requireDemo,type Database} from './db';
import {verifyWriteActor} from './domain-authority';
import {executeMessenger} from './messenger';
import {executeTelephony} from './telephony';
import {messengerMessage} from '../../../packages/core/messenger';
import {completedCall} from '../../../packages/core/telephony';
import {normalizeProviderInbound,parseBoundedProviderJson,type OfflineEvent,type OfflineInput,type ProviderScope} from '../../../packages/core/provider-inbound';

type BaseFixture={mode:'synthetic-fixture';accountId:string;externalId:string;eventKey:string;entityKey:string;payloadHash:string};
type MessengerFixture=BaseFixture&{provider:'telegram'|'max';accountAlias:string;chatAlias:string;chatId:string;senderId:string;messageId:string;receivedAt:string};
type CallFixture=BaseFixture&{provider:'westcall';callId:string;user:string;phone:string;rawType:string;employeeAlias:string;clientAlias:string;status:'Success'|'Missed';direction:'incoming'|'outgoing';occurred:string;duration:number};
export type ProviderBridgeFixture=MessengerFixture|CallFixture;
type Prepared=
 {kind:'message';payload:ReturnType<typeof messengerMessage>;fixture:MessengerFixture;owner:bigint;client:bigint}|
 {kind:'call';payload:ReturnType<typeof completedCall>;fixture:CallFixture;owner:bigint;client:bigint};
type EntityRow={entity_key:string;payload_hash:string;binding_hash:string;external_id:string;owner_id:bigint;client_id:bigint;messenger_message_id:bigint|null;call_id:bigint|null;matched_event_key:string|null};
const fail=(code:string):never=>{throw new Error(code)};
const digest=(s:string)=>createHash('sha256').update(s,'utf8').digest('hex');
const isDemo=(v:unknown):v is string=>typeof v==='string'&&/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(v);
function demo(v:unknown){if(!isDemo(v))return fail('SYNTHETIC_FIXTURE_REQUIRED');return v}
function hash(v:unknown){if(typeof v!=='string'||!/^[a-f0-9]{64}$/.test(v))return fail('SYNTHETIC_FIXTURE_REQUIRED');return v}
function bigintId(v:unknown){if(typeof v!=='string'||!/^([1-9][0-9]{0,18})$/.test(v)||BigInt(v)>9223372036854775807n)return fail('PROJECTION_INVALID');return BigInt(v)}
function fixtureMatches(f:ProviderBridgeFixture,e:OfflineEvent){
 if(!f||f.mode!=='synthetic-fixture'||f.provider!==e.provider||demo(f.accountId)!==e.accountId)return fail('SYNTHETIC_FIXTURE_REQUIRED');
 if(hash(f.eventKey)!==e.eventKey||hash(f.entityKey)!==e.entityKey||hash(f.payloadHash)!==e.payloadHash)return fail('PROVIDER_FIXTURE_CONFLICT');
 demo(f.externalId);
}
async function ownerAccess(t:Prisma.TransactionClient,r:Request,owner:bigint,client:bigint){
 if(r.actor.role!=='admin'&&(r.actor.role!=='manager'||r.actor.id!==owner))return fail('PROVIDER_SCOPE_FORBIDDEN');
 // Conservative fixture qualification: a mapped client must belong to the owning active staff
 // member. No cross-owner synthetic projection or import into a merged/unassigned client.
 const [user,row]=await Promise.all([
  t.user.findFirst({where:{id:owner,active:1n,role:{in:['admin','manager']}}}),
  t.client.findFirst({where:{id:client,merged_into:null,owner_id:owner}})
 ]);
 if(!user||!row)return fail('MAPPING_TARGET_UNAVAILABLE');
}
async function prepare(t:Prisma.TransactionClient,r:Request,f:ProviderBridgeFixture,e:OfflineEvent,input:OfflineInput):Promise<Prepared>{
 fixtureMatches(f,e);
 if(e.kind==='text_message'&&f.provider!=='westcall'){
  if(demo(f.accountAlias)!==f.accountId||f.chatId!==e.chatId||f.senderId!==e.senderId||f.messageId!==e.messageId)return fail('PROVIDER_FIXTURE_CONFLICT');
  const payload=messengerMessage({account_alias:f.accountAlias,chat_alias:demo(f.chatAlias),external_id:f.externalId,received_at:f.receivedAt,body:e.text});
  const [account,chat]=await Promise.all([
   t.messengerMapping.findFirst({where:{channel:f.provider,entity:'account',account_alias:f.accountAlias,chat_alias:''}}),
   t.messengerMapping.findFirst({where:{channel:f.provider,entity:'chat',account_alias:f.accountAlias,chat_alias:f.chatAlias}})
  ]);
  if(!account||!chat)return fail('MAPPING_REQUIRED');
  await ownerAccess(t,r,account.entity_id,chat.entity_id);
  return {kind:'message',payload,fixture:f,owner:account.entity_id,client:chat.entity_id};
 }
 if(e.kind==='call_history'&&f.provider==='westcall'){
  // Authenticate via normalizer first; only exact confirmed fixture metadata qualifies.
  // Vendor time/type mapping remains unqualified. Require the fixture to provide explicit
  // UTC ISO start and duration matching raw fields; never synthesize provider call metadata.
  const raw=parseBoundedProviderJson(input.bodyJson);
  if(f.callId!==e.callId||f.status!==e.status||f.user!==raw.user||f.phone!==raw.phone||
   f.rawType!==raw.type||f.occurred!==raw.start||typeof f.duration!=='number'||
   (raw.duration!==f.duration&&raw.duration!==String(f.duration)))return fail('PROVIDER_FIXTURE_CONFLICT');
  const payload=completedCall({external_id:f.externalId,employee_alias:demo(f.employeeAlias),client_alias:demo(f.clientAlias),direction:f.direction,
   outcome:f.status==='Success'?'answered':'missed',occurred:f.occurred,duration:f.duration,recording_ref:null});
  const [employee,client]=await Promise.all([
   t.telephonyMapping.findFirst({where:{entity:'employee',alias:payload.employee_alias}}),
   t.telephonyMapping.findFirst({where:{entity:'client',alias:payload.client_alias}})
  ]);
  if(!employee||!client)return fail('MAPPING_REQUIRED');
  await ownerAccess(t,r,employee.entity_id,client.entity_id);
  return {kind:'call',payload,fixture:f,owner:employee.entity_id,client:client.entity_id};
 }
 return fail('PROVIDER_FIXTURE_CONFLICT');
}
function binding(p:Prepared){
 // The payload is the validated existing DEMO projection DTO, built in a fixed order.
 return digest(JSON.stringify([p.kind,p.fixture.provider,p.payload,String(p.owner),String(p.client)]));
}
async function findEntities(t:Prisma.TransactionClient,e:OfflineEvent){
 return t.$queryRaw<EntityRow[]>`SELECT a.entity_key,a.payload_hash,a.binding_hash,a.external_id,a.owner_id,a.client_id,
 a.messenger_message_id,a.call_id,r.event_key AS matched_event_key
 FROM saures_pilot.pilot_provider_inbound_entities a
 LEFT JOIN saures_pilot.pilot_provider_inbound_receipts r
 ON r.provider=a.provider AND r.account_id=a.account_id AND r.entity_key=a.entity_key AND r.event_key=${e.eventKey}
 WHERE a.provider=${e.provider} AND a.account_id=${e.accountId} AND (a.entity_key=${e.entityKey} OR r.event_key=${e.eventKey})`;
}
async function projectionMatches(t:Prisma.TransactionClient,p:Prepared,e:OfflineEvent,messageId:bigint|null,callId:bigint|null){
 if(p.kind==='message'&&messageId!==null&&callId===null){
  const m=await t.messengerMessage.findUnique({where:{id:messageId}});
  if(m&&m.channel===e.provider&&m.account_alias===p.payload.account_alias&&m.chat_alias===p.payload.chat_alias&&m.external_id===p.payload.external_id&&
    m.owner_id===p.owner&&m.client_id===p.client&&m.payload_hash===e.payloadHash&&m.body===p.payload.body&&m.received_at.toISOString()===p.payload.received_at)return;
 }
 if(p.kind==='call'&&callId!==null&&messageId===null){
  const link=await t.telephonyCall.findUnique({where:{external_id:p.payload.external_id}}),call=await t.call.findUnique({where:{id:callId}});
  if(link&&call&&link.call_id===callId&&link.payload_hash===e.payloadHash&&link.recording_ref===null&&call.provider==='telephony-pilot'&&
    call.external_id===p.payload.external_id&&call.owner_id===p.owner&&call.client_id===p.client&&call.direction===p.payload.direction&&
    call.outcome===p.payload.outcome&&call.occurred===p.payload.occurred&&call.duration===BigInt(p.payload.duration))return;
 }
 return fail('PROVIDER_PROJECTION_CONFLICT');
}
async function receipt(t:Prisma.TransactionClient,e:OfflineEvent,r:Request,projectionId:bigint,decision:'created'|'replay'){
 const wrote=await t.$executeRaw`INSERT INTO saures_pilot.pilot_provider_inbound_receipts(provider,account_id,event_key,entity_key,received_by)
 VALUES (${e.provider},${e.accountId},${e.eventKey},${e.entityKey},${r.actor.id})`;
 if(wrote!==1)return fail('PROVIDER_RECEIPT_WRITE_FAILED');
 await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'provider.inbound.'+e.provider+'.'+decision,entity_id:projectionId}});
}
function result(e:OfflineEvent,decision:'created'|'duplicate',messageId:bigint|null,callId:bigint|null){
 return {mode:'simulation' as const,network:false as const,provider:e.provider,decision,eventKey:e.eventKey,entityKey:e.entityKey,
  messageId:messageId===null?null:String(messageId),callId:callId===null?null:String(callId)};
}
/** SERVER-INTERNAL only: trusted fixture configuration + authenticated session; no endpoint. */
export async function applySyntheticProviderInbound(db:Database,r:Request,scope:ProviderScope,input:OfflineInput,fixture:ProviderBridgeFixture){
 requireDemo();
 if(!r||!['admin','manager'].includes(r.actor.role))return fail('PROVIDER_SCOPE_FORBIDDEN');
 demo(scope.accountId);
 return db.$transaction(async t=>{
  // Bind the guard to the actual injected transaction connection before actor/domain writes.
  const [mode]=await t.$queryRaw<{demo:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND (SELECT value FROM saures_pilot.meta WHERE key='mode')='demo' AS demo`;
  if(mode?.demo!==true)return fail('SYNTHETIC_DATABASE_REQUIRED');
  await verifyWriteActor(t,r);
  const event=normalizeProviderInbound(scope,input),p=await prepare(t,r,fixture,event,input),bindingHash=binding(p);
  const old=await findEntities(t,event);
  if(old.length){
   // Event identity and entity identity can disagree. Do not select one candidate arbitrarily.
   const a=old[0];
   if(old.length!==1||a.entity_key!==event.entityKey||a.payload_hash!==event.payloadHash||a.binding_hash!==bindingHash||
     a.owner_id!==p.owner||a.client_id!==p.client||a.external_id!==p.payload.external_id)return fail('PROVIDER_EVENT_CONFLICT');
   await projectionMatches(t,p,event,a.messenger_message_id,a.call_id);
   if(a.matched_event_key===null)await receipt(t,event,r,(a.messenger_message_id??a.call_id)!, 'replay');
   return result(event,'duplicate',a.messenger_message_id,a.call_id);
  }
  const projected=p.kind==='message'
   ?await executeMessenger(t,p.fixture.provider,'messenger.message.received',p.payload,event.payloadHash)
   :await executeTelephony(t,'telephony.call.completed',p.payload,event.payloadHash);
  if(projected.outcome!=='ok'||!projected.result)return fail('PROVIDER_PROJECTION_REJECTED');
  const value=JSON.parse(projected.result);
  // A preexisting projection without a durable bridge identity requires operator reconciliation,
  // not silent adoption. Any error throws and rolls back projection + receipt + audit together.
  if(value?.decision!=='created'||value.mode!=='simulation'||value.network!==false)return fail('PROVIDER_PROJECTION_CONFLICT');
  const messageId=p.kind==='message'?bigintId(value.message_id):null,callId=p.kind==='call'?bigintId(value.call_id):null;
  await projectionMatches(t,p,event,messageId,callId);
  const wrote=await t.$executeRaw`INSERT INTO saures_pilot.pilot_provider_inbound_entities
  (provider,account_id,entity_key,payload_hash,binding_hash,external_id,owner_id,client_id,messenger_message_id,call_id)
  VALUES (${event.provider},${event.accountId},${event.entityKey},${event.payloadHash},${bindingHash},${p.payload.external_id},${p.owner},${p.client},${messageId},${callId})`;
  if(wrote!==1)return fail('PROVIDER_ENTITY_WRITE_FAILED');
  await receipt(t,event,r,(messageId??callId)!, 'created');
  return result(event,'created',messageId,callId);
 },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable});
}

