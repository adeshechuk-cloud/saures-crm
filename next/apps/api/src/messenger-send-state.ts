import {demoDatabasePort} from '../../../packages/core/demo-db';
// Synthetic Bot API draft snapshot and one-shot local fixture fence. Never a real send.
// No provider contact, tokens, arbitrary recipient or personal-account access.
import {createHash,randomBytes} from 'node:crypto';
import {BadRequestException,ConflictException,ForbiddenException,NotFoundException} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import type {Request} from './auth';
import {requireDemo,type Database} from './db';
import {verifyWriteActor} from './domain-authority';
import {messengerScope} from '../../../packages/core/messenger';

type T=Prisma.TransactionClient;
type Message={id:bigint;channel:string;owner_id:bigint;client_id:bigint;account_alias:string;chat_alias:string};
type Draft={revision:bigint;body:string};
type Status='awaiting_provider'|'claimed'|'unknown'|'simulated_accepted'|'simulated_rejected';
type Outcome='unknown'|'simulated_accepted'|'simulated_rejected';
type Reason='unverified_outcome'|'duplicate_risk'|'operator_closed';
type Row={message_id:bigint;draft_revision:bigint;channel:string;owner_id:bigint;client_id:bigint;account_alias:string;chat_alias:string;body:string;snapshot_sha256:string;request_id:string;prepared_at:Date;status:Status;claim_token:string|null;fixture_id:string|null;fixture_sha256:string|null;claimed_by:bigint|null;expired:boolean|null};
type Review={decision:'closed_without_resend';reason:Reason;reviewed_at:Date};
type FixtureMetadata=Readonly<{request_id:string;snapshot_sha256:string;fixture_id:string;fixture_sha256:string;channel:string}>;
type Claim={allowSyntheticAttempt:false;status:Status;network:false;simulation:true}|{allowSyntheticAttempt:true;status:'claimed';claim_token:string;metadata:FixtureMetadata;network:false;simulation:true};
export type SyntheticBotPort={kind:'synthetic-fixture';fixture_id:string;attempt(meta:FixtureMetadata):Promise<unknown>};
const CODE='MESSENGER_SEND_CONFLICT';
const conflict=()=>new ConflictException({statusCode:409,code:CODE,message:'Локальная подготовка мессенджера изменилась. Требуется проверка.'});
const bad=():never=>{throw new BadRequestException('Некорректная синтетическая операция мессенджера')};
const hash=(v:unknown)=>createHash('sha256').update(JSON.stringify(v),'utf8').digest('hex');
function exact(v:unknown,keys:string[]){if(!v||typeof v!=='object'||Array.isArray(v)||Object.getPrototypeOf(v)!==Object.prototype||Object.keys(v).sort().join('|')!==[...keys].sort().join('|'))return bad();return v as Record<string,unknown>}
function demo(v:unknown){if(typeof v!=='string'||!/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(v))return bad();return v}
function requestId(v:unknown){if(typeof v!=='string'||!/^DEMO-BOT-[a-f0-9]{64}$/.test(v))return bad();return v}
function digest(v:unknown){if(typeof v!=='string'||!/^[a-f0-9]{64}$/.test(v))return bad();return v}
function revision(v:unknown){if(typeof v!=='string'||!(/^[1-9][0-9]{0,18}$/).test(v)||BigInt(v)>9223372036854775806n)return bad();return BigInt(v)}
function reason(v:unknown):Reason{if(v!=='unverified_outcome'&&v!=='duplicate_risk'&&v!=='operator_closed')return bad();return v}
function outcome(v:unknown):Outcome{if(v!=='unknown'&&v!=='simulated_accepted'&&v!=='simulated_rejected')return bad();return v}
async function serial<X>(db:Database,r:Request,fn:(t:T)=>Promise<X>){
 requireDemo();if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException();
 try{return await db.$transaction(async t=>{
  const [identity]=await t.$queryRaw<{demo:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo'
   AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AND (SELECT value FROM saures_pilot.meta WHERE key='mode')='demo' AS demo`;
  if(identity?.demo!==true)throw new ForbiddenException('Только изолированная синтетическая база');
  await verifyWriteActor(t,r);return fn(t);
 },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable})}
 catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503'].includes(String(e.meta?.code)))))throw conflict();throw e}
}
async function audit(t:T,r:Request,action:string,i:bigint){await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'messenger.send.'+action,entity_id:i}})}
export async function lockMessengerParent(t:T,r:Request,i:bigint){
 const m=await t.messengerMessage.findUnique({where:{id:i}});
 if(!m||!messengerScope(r.actor,m.owner_id))throw new NotFoundException();
 const rows=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.pilot_messenger_messages WHERE id=${i} AND owner_id=${m.owner_id}
  AND client_id=${m.client_id} AND channel=${m.channel} AND account_alias=${m.account_alias} AND chat_alias=${m.chat_alias} FOR UPDATE`;
 if(rows.length!==1)throw conflict();return m;
}
async function binding(t:T,m:Message){
 if((m.channel!=='telegram'&&m.channel!=='max')||!/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(m.account_alias)||!/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(m.chat_alias))throw conflict();
 const account=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.pilot_messenger_mappings WHERE channel=${m.channel} AND entity='account' AND account_alias=${m.account_alias} AND chat_alias='' AND entity_id=${m.owner_id} FOR SHARE`;
 const chat=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.pilot_messenger_mappings WHERE channel=${m.channel} AND entity='chat' AND account_alias=${m.account_alias} AND chat_alias=${m.chat_alias} AND entity_id=${m.client_id} FOR SHARE`;
 const user=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.users WHERE id=${m.owner_id} AND active=1 AND role IN ('admin','manager') FOR SHARE`;
 const client=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.clients WHERE id=${m.client_id} AND owner_id=${m.owner_id} AND merged_into IS NULL FOR SHARE`;
 if(account.length!==1||chat.length!==1||user.length!==1||client.length!==1)throw conflict();
}
function snapshot(m:Message,d:Draft){return hash(['bot-draft-v1',String(m.id),m.channel,m.account_alias,m.chat_alias,String(m.owner_id),String(m.client_id),String(d.revision),d.body])}
function same(row:Row,m:Message){
 if(row.message_id!==m.id||row.channel!==m.channel||row.owner_id!==m.owner_id||row.client_id!==m.client_id||row.account_alias!==m.account_alias||row.chat_alias!==m.chat_alias||
 row.snapshot_sha256!==snapshot(m,{revision:row.draft_revision,body:row.body})||row.request_id!=='DEMO-BOT-'+row.snapshot_sha256)throw conflict();
}
function current(row:Row,m:Message,d:Draft|null){return d!==null&&d.revision===row.draft_revision&&snapshot(m,d)===row.snapshot_sha256}
const columns=Prisma.sql`message_id,draft_revision,channel,owner_id,client_id,account_alias,chat_alias,body,snapshot_sha256,request_id,prepared_at,status,claim_token,fixture_id,fixture_sha256,claimed_by,(claim_expires_at<=clock_timestamp()) AS expired`;
async function sendRow(t:T,i:bigint,lock=false){return (await t.$queryRaw<Row[]>`SELECT ${columns} FROM saures_pilot.pilot_messenger_send_preparations WHERE message_id=${i}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`)[0]??null}
async function draftRow(t:T,i:bigint){return (await t.$queryRaw<Draft[]>`SELECT revision,body FROM saures_pilot.pilot_messenger_drafts WHERE message_id=${i} FOR SHARE`)[0]??null}
async function reviewRow(t:T,i:bigint){return (await t.$queryRaw<Review[]>`SELECT decision,reason,reviewed_at FROM saures_pilot.pilot_messenger_unknown_reviews WHERE message_id=${i}`)[0]??null}
function publicState(row:Row,m:Message,d:Draft|null,review:Review|null){return {status:row.status==='claimed'&&row.expired?'unknown':row.status,request_id:row.request_id,draft_revision:String(row.draft_revision),prepared_at:row.prepared_at.toISOString(),draft_current:current(row,m,d),network:false as const,simulation:true as const,review:review?{decision:review.decision,reason:review.reason,reviewed_at:review.reviewed_at.toISOString()}:null}}
async function state(t:T,row:Row,m:Message,d:Draft|null){const review=await reviewRow(t,m.id);if(review&&row.status!=='unknown')throw conflict();return publicState(row,m,d,review)}
/** Caller already checked message scope inside the SAME read transaction. No state mutation. */
export async function readMessengerSendPreparation(t:T,m:Message,d:Draft|null){
 const row=await sendRow(t,m.id);if(!row)return null;same(row,m);return state(t,row,m,d);
}
export async function prepareMessengerSend(db:Database,r:Request,i:bigint,raw:unknown){
 return serial(db,r,async t=>{
  const m=await lockMessengerParent(t,r,i),p=exact(raw,['draft_revision']),rev=revision(p.draft_revision);
  await binding(t,m);const d=await draftRow(t,i);
  if(!d||d.revision!==rev||!d.body.trim()||d.body.length>4000||d.body.includes('\0'))throw conflict();
  const old=await sendRow(t,i,true),h=snapshot(m,d);
  if(old){same(old,m);if(!current(old,m,d))throw conflict();return state(t,old,m,d)}
  const rows=await t.$queryRaw<Row[]>`INSERT INTO saures_pilot.pilot_messenger_send_preparations
   (message_id,draft_revision,channel,owner_id,client_id,account_alias,chat_alias,body,snapshot_sha256,request_id,prepared_by,status)
   VALUES (${i},${d.revision},${m.channel},${m.owner_id},${m.client_id},${m.account_alias},${m.chat_alias},${d.body},${h},${'DEMO-BOT-'+h},${r.actor.id},'awaiting_provider') ON CONFLICT(message_id) DO NOTHING RETURNING ${columns}`;
  if(rows.length!==1)throw conflict();await audit(t,r,'prepare',i);return state(t,rows[0],m,d);
 });
}
async function expire(t:T,r:Request,row:Row){
 if(row.status!=='claimed'||!row.expired)return row;
 const rows=await t.$queryRaw<Row[]>`UPDATE saures_pilot.pilot_messenger_send_preparations SET status='unknown',outcome_at=clock_timestamp()
 WHERE message_id=${row.message_id} AND status='claimed' AND claim_expires_at<=clock_timestamp() RETURNING ${columns}`;
 if(rows.length!==1)throw conflict();await audit(t,r,'unknown',row.message_id);return rows[0];
}
/** Operator closes uncertainty without changing the historical outcome or permitting resend. */
export async function closeMessengerUnknown(db:Database,r:Request,i:bigint,raw:unknown){
 return serial(db,r,async t=>{
  const m=await lockMessengerParent(t,r,i),p=exact(raw,['request_id','reason']),req=requestId(p.request_id),why=reason(p.reason);
  await binding(t,m);let row=await sendRow(t,i,true);if(!row)throw conflict();same(row,m);if(row.request_id!==req)throw conflict();row=await expire(t,r,row);
  if(row.status!=='unknown')throw conflict();
  const old=await reviewRow(t,i),d=await draftRow(t,i);
  if(old){if(old.reason!==why)throw conflict();return publicState(row,m,d,old)}
  const reviews=await t.$queryRaw<Review[]>`INSERT INTO saures_pilot.pilot_messenger_unknown_reviews(message_id,request_id,decision,reason,reviewed_by)
   VALUES (${i},${req},'closed_without_resend',${why},${r.actor.id}) ON CONFLICT(message_id) DO NOTHING RETURNING decision,reason,reviewed_at`;
  if(reviews.length!==1)throw conflict();await audit(t,r,'unknown.close_without_resend',i);return publicState(row,m,d,reviews[0]);
 });
}
function fixtureGate(){if(process.env.SAURES_SYNTHETIC_BOT_TEST!=='1')throw new ForbiddenException('Только явный синтетический fixture')}
function fixtureHash(row:Row,fixture:string){return hash(['bot-fixture-v1',row.request_id,row.snapshot_sha256,fixture])}
/** Internal only; no controller route. Atomic one-time claim before a metadata-only synthetic fixture. */
export async function claimSyntheticBotSend(db:Database,r:Request,i:bigint,raw:unknown):Promise<Claim>{
 fixtureGate();
 return serial(db,r,async t=>{
  const m=await lockMessengerParent(t,r,i),p=exact(raw,['request_id','fixture_id']),req=requestId(p.request_id),fixture=demo(p.fixture_id);
  await binding(t,m);let row=await sendRow(t,i,true);if(!row)throw conflict();same(row,m);if(row.request_id!==req)throw conflict();
  const proof=fixtureHash(row,fixture);row=await expire(t,r,row);
  if(row.status!=='awaiting_provider'){
   if(row.fixture_id!==fixture||row.fixture_sha256!==proof)throw conflict();
   return {status:row.status,allowSyntheticAttempt:false,network:false,simulation:true};
  }
  if(await reviewRow(t,i))throw conflict();
  if(!current(row,m,await draftRow(t,i)))throw conflict();
  const token=randomBytes(32).toString('hex');
  const n=await t.$executeRaw`UPDATE saures_pilot.pilot_messenger_send_preparations SET status='claimed',claim_token=${token},fixture_id=${fixture},fixture_sha256=${proof},claimed_by=${r.actor.id},claimed_at=clock_timestamp(),claim_expires_at=clock_timestamp()+interval '5 minutes'
  WHERE message_id=${i} AND status='awaiting_provider' AND request_id=${req} AND snapshot_sha256=${row.snapshot_sha256}`;
  if(n!==1)throw conflict();await audit(t,r,'claim',i);
  return {status:'claimed',allowSyntheticAttempt:true,claim_token:token,metadata:Object.freeze({request_id:req,snapshot_sha256:row.snapshot_sha256,fixture_id:fixture,fixture_sha256:proof,channel:row.channel}),network:false,simulation:true};
 });
}
/** Internal only; results are simulated statuses, never provider receipts/IDs. */
export async function recordSyntheticBotOutcome(db:Database,r:Request,i:bigint,raw:unknown){
 fixtureGate();
 return serial(db,r,async t=>{
  const m=await lockMessengerParent(t,r,i),p=exact(raw,['request_id','claim_token','fixture_sha256','outcome']),req=requestId(p.request_id),token=digest(p.claim_token),proof=digest(p.fixture_sha256),desired=outcome(p.outcome);
  await binding(t,m);let row=await sendRow(t,i,true);if(!row)throw conflict();same(row,m);
  if(row.request_id!==req||row.claim_token!==token||row.fixture_sha256!==proof||row.claimed_by!==r.actor.id)throw conflict();
  row=await expire(t,r,row);
  if(row.status!=='claimed'){
   if(row.status==='unknown'||row.status===desired)return state(t,row,m,await draftRow(t,i));throw conflict();
  }
  const rows=await t.$queryRaw<Row[]>`UPDATE saures_pilot.pilot_messenger_send_preparations SET status=CASE WHEN claim_expires_at<=clock_timestamp() THEN 'unknown' ELSE ${desired} END,outcome_at=clock_timestamp()
   WHERE message_id=${i} AND status='claimed' AND claim_token=${token} AND fixture_sha256=${proof} AND request_id=${req} RETURNING ${columns}`;
  if(rows.length!==1)throw conflict();await audit(t,r,rows[0].status,i);return state(t,rows[0],m,await draftRow(t,i));
 });
}
/** Opt-in test hook. Called once only if durable claim committed; port receives metadata, never message body or recipient. */
export async function runSyntheticBotFixture(db:Database,r:Request,i:bigint,req:unknown,port:SyntheticBotPort){
 fixtureGate();if(!port||port.kind!=='synthetic-fixture'||typeof port.attempt!=='function')return bad();
 const claim=await claimSyntheticBotSend(db,r,i,{request_id:req,fixture_id:demo(port.fixture_id)});
 if(!claim.allowSyntheticAttempt)return claim;
 // Same one-second bounded synthetic fixture wait as mail; late resolution is ignored.
 let response:unknown;let timer:ReturnType<typeof setTimeout>|undefined;
 try{response=await Promise.race([Promise.resolve().then(()=>port.attempt(claim.metadata)),new Promise(resolve=>{timer=setTimeout(()=>resolve('unknown'),1000)})])}
 catch{response='unknown'}finally{if(timer!==undefined)clearTimeout(timer)}
 const result:Outcome=response==='simulated_accepted'||response==='simulated_rejected'?response:'unknown';
 return recordSyntheticBotOutcome(db,r,i,{request_id:claim.metadata.request_id,claim_token:claim.claim_token,fixture_sha256:claim.metadata.fixture_sha256,outcome:result});
}

