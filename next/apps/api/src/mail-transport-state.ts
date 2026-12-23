import {demoDatabasePort} from '../../../packages/core/demo-db';
import {BadRequestException,ConflictException,ForbiddenException,NotFoundException} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {createHash,randomBytes} from 'node:crypto';
import {requireDemo,type Database} from './db';
import type {Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {integrationInput} from '../../../packages/core/integration';
import {mailMessage,mailScope} from '../../../packages/core/mail';
import {executeMail} from './mail';

// Synthetic-only persistence boundary. No provider I/O; no automatic dispatch.
// The internal fixture runner is responsible for a complete scanned IMAP range
// and the explicit synthetic alias mapping, never passing real mail addresses.
type T=Prisma.TransactionClient;
type Cursor={mailbox_alias:string;owner_id:bigint;uidvalidity:bigint;last_uid:bigint;revision:bigint;previous_last_uid:bigint|null;batch_sha256:string|null};
type Receipt={uid:bigint;disposition:'message'|'hole';raw_sha256:string|null;payload_sha256:string|null;message_id:bigint|null};
type Status='awaiting_provider'|'claimed'|'unknown'|'simulated_accepted'|'simulated_rejected';
type SendRow={message_id:bigint;draft_revision:bigint;owner_id:bigint;client_id:bigint;mailbox_alias:string;sender_alias:string;subject:string;body:string;snapshot_sha256:string;request_id:string;prepared_at:Date;status:Status;claim_token:string|null;wire_sha256:string|null;expired:boolean|null};
type ReviewReason='unverified_outcome'|'duplicate_risk'|'operator_closed';
type ReviewRow={reason:ReviewReason;reviewed_at:Date};
const conflict=(code:string)=>new ConflictException({statusCode:409,code,message:'Состояние локального транспорта изменилось. Требуется проверка.'});
const bad=():never=>{throw new BadRequestException('Некорректная синтетическая операция почты')};
const hash=(v:unknown)=>createHash('sha256').update(JSON.stringify(v)).digest('hex');
function exact(v:unknown,keys:string[]){if(!v||typeof v!=='object'||Array.isArray(v)||Object.getPrototypeOf(v)!==Object.prototype||Object.keys(v).sort().join('|')!==[...keys].sort().join('|'))return bad();return v as Record<string,unknown>}
function alias(v:unknown){if(typeof v!=='string'||!/^DEMO-[A-Za-z0-9._-]{1,90}$/.test(v))return bad();return v}
function digest(v:unknown){if(typeof v!=='string'||!/^[a-f0-9]{64}$/.test(v))return bad();return v}
function uid(v:unknown,min=1){if(typeof v!=='number'||!Number.isSafeInteger(v)||v<min||v>4294967295)return bad();return BigInt(v)}
function revision(v:unknown,min=0n){if(typeof v!=='string'||!/^(0|[1-9][0-9]{0,18})$/.test(v))return bad();const n=BigInt(v);if(n<min||n>9223372036854775806n)return bad();return n}
function staff(r:Request){if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException()}
async function serial<T>(db:Database,r:Request,code:string,action:(t:TClient)=>Promise<T>){
 staff(r);requireDemo();try{return await db.$transaction(async t=>{
  const [identity]=await t.$queryRaw<{ok:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AS ok`;
  if(identity?.ok!==true||(await t.meta.findUnique({where:{key:'mode'}}))?.value!=='demo')throw new ForbiddenException('Только изолированная синтетическая база');
  await verifyWriteActor(t,r);return action(t);
 },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable})}
 catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503'].includes(String(e.meta?.code)))))throw conflict(code);throw e}
}
type TClient=T;
async function audit(t:T,r:Request,action:string,i:bigint){await t.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id:i}})}
async function mailboxOwner(t:T,r:Request,mailbox:string){
 const mapping=await t.mailMapping.findFirst({where:{entity:'mailbox',alias:mailbox}});
 if(!mapping||!mailScope(r.actor,mapping.entity_id))throw new NotFoundException();
 if(!await t.user.findFirst({where:{id:mapping.entity_id,active:1n,role:{in:['admin','manager']}}}))throw conflict('MAIL_MAPPING_CONFLICT');
 return mapping.entity_id;
}
async function senderClient(t:T,sender:string){
 const mapping=await t.mailMapping.findFirst({where:{entity:'sender',alias:sender}});
 if(!mapping||!await t.client.findFirst({where:{id:mapping.entity_id,merged_into:null}}))throw conflict('MAIL_MAPPING_CONFLICT');
 return mapping.entity_id;
}
async function cursorRow(t:T,mailbox:string){return (await t.$queryRaw<Cursor[]>`SELECT mailbox_alias,owner_id,uidvalidity,last_uid,revision,previous_last_uid,batch_sha256 FROM saures_pilot.pilot_mail_imap_cursors WHERE mailbox_alias=${mailbox} FOR UPDATE`)[0]??null}
export async function initializeImapCursor(db:Database,r:Request,raw:unknown){
 if(r.actor.role!=='admin')throw new ForbiddenException();
 return serial(db,r,'MAIL_CURSOR_CONFLICT',async t=>{
  const p=exact(raw,['mailbox_alias','uidvalidity']),mailbox=alias(p.mailbox_alias),epoch=uid(p.uidvalidity),owner=await mailboxOwner(t,r,mailbox),old=await cursorRow(t,mailbox);
  if(old){if(old.owner_id!==owner||old.uidvalidity!==epoch)throw conflict('MAIL_CURSOR_RESET_REQUIRED');return old}
  const rows=await t.$queryRaw<Cursor[]>`INSERT INTO saures_pilot.pilot_mail_imap_cursors(mailbox_alias,owner_id,uidvalidity) VALUES (${mailbox},${owner},${epoch}) ON CONFLICT(mailbox_alias) DO NOTHING RETURNING mailbox_alias,owner_id,uidvalidity,last_uid,revision,previous_last_uid,batch_sha256`;
  if(rows.length!==1)throw conflict('MAIL_CURSOR_CONFLICT');await audit(t,r,'mail.imap.initialize',owner);return rows[0];
 });
}

type BatchEntry={uid:bigint;rawHash:string|null;payload:ReturnType<typeof mailMessage>|null;payloadHash:string|null};
function batchEntries(raw:Record<string,unknown>,mailbox:string,epoch:bigint,last:bigint,through:bigint){
 if(through<=last||through-last>50n||!Array.isArray(raw.messages)||!Array.isArray(raw.holes)||raw.messages.length+raw.holes.length!==Number(through-last))return bad();
 const all=new Map<bigint,BatchEntry>();
 function add(e:BatchEntry){if(e.uid<=last||e.uid>through||all.has(e.uid))return bad();all.set(e.uid,e)}
 for(const h of raw.holes)add({uid:uid(h),rawHash:null,payload:null,payloadHash:null});
 for(const rawMessage of raw.messages){
  const p=exact(rawMessage,['uid','external_key','raw_sha256','sender_alias','thread_id','received_at','subject','body']);const n=uid(p.uid),key=digest(p.external_key);
  // Python _digest JSON tuple format uses ASCII DEMO aliases and bounded integers.
  if(key!==hash(['imap-uid-v1',mailbox,Number(epoch),Number(n)]))return bad();
  let payload:ReturnType<typeof mailMessage>,payloadHash:string;
  try{payload=mailMessage({mailbox_alias:mailbox,sender_alias:p.sender_alias,external_id:'DEMO-'+key,thread_id:p.thread_id,received_at:p.received_at,subject:p.subject,body:p.body});payloadHash=integrationInput({provider:'email',direction:'inbound',kind:'mail.message.received',event_key:payload.external_id,payload}).payload_hash}catch{return bad()}
  add({uid:n,rawHash:digest(p.raw_sha256),payload,payloadHash});
 }
 return [...all.values()].sort((a,b)=>a.uid<b.uid?-1:1);
}
export async function commitImapBatch(db:Database,r:Request,raw:unknown){
 return serial(db,r,'MAIL_CURSOR_CONFLICT',async t=>{
  const p=exact(raw,['mailbox_alias','uidvalidity','expected_last_uid','expected_revision','scanned_through','holes','messages']),mailbox=alias(p.mailbox_alias),owner=await mailboxOwner(t,r,mailbox),current=await cursorRow(t,mailbox);
  if(!current||current.owner_id!==owner)throw conflict('MAIL_CURSOR_REQUIRED');
  const epoch=uid(p.uidvalidity),last=uid(p.expected_last_uid,0),rev=revision(p.expected_revision),through=uid(p.scanned_through);
  if(current.uidvalidity!==epoch)throw conflict('MAIL_CURSOR_RESET_REQUIRED');
  const replay=current.last_uid===through&&current.revision===rev+1n;
  if(replay&&current.previous_last_uid!==last)throw conflict('MAIL_CURSOR_CONFLICT');
  if(!replay&&(current.last_uid!==last||current.revision!==rev))throw conflict('MAIL_CURSOR_CONFLICT');
  const entries=batchEntries(p,mailbox,epoch,last,through),batchHash=hash(['imap-batch-v1',mailbox,String(epoch),String(last),String(rev),String(through),entries.map(e=>[String(e.uid),e.payload?'message':'hole',e.rawHash,e.payloadHash])]);
  if(replay&&current.batch_sha256!==batchHash)throw conflict('MAIL_RECEIPT_CONFLICT');let projected=0;
  for(const entry of entries){
   let messageId:bigint|null=null;
   if(entry.payload){
    const client=await senderClient(t,entry.payload.sender_alias),where={mailbox_alias:mailbox,external_id:entry.payload.external_id};
    let stored=await t.mailMessage.findFirst({where});
    if(stored&&(stored.owner_id!==owner||stored.client_id!==client||stored.payload_hash!==entry.payloadHash))throw conflict('MAIL_MESSAGE_CONFLICT');
    if(!replay){
     const result=await executeMail(t,'mail.message.received',entry.payload,entry.payloadHash!);
     if(result.outcome!=='ok')throw conflict('MAIL_MESSAGE_CONFLICT');
     stored=await t.mailMessage.findFirst({where});
    }
    if(!stored||stored.owner_id!==owner||stored.client_id!==client||stored.payload_hash!==entry.payloadHash)throw conflict('MAIL_MESSAGE_CONFLICT');
    messageId=stored.id;projected++;
   }
   const disposition=entry.payload?'message':'hole';
   if(replay){
    const [old]=await t.$queryRaw<Receipt[]>`SELECT uid,disposition,raw_sha256,payload_sha256,message_id FROM saures_pilot.pilot_mail_imap_receipts WHERE mailbox_alias=${mailbox} AND uidvalidity=${epoch} AND uid=${entry.uid}`;
    if(!old||old.disposition!==disposition||old.raw_sha256!==entry.rawHash||old.payload_sha256!==entry.payloadHash||old.message_id!==messageId)throw conflict('MAIL_RECEIPT_CONFLICT');
   }else{
    const count=await t.$executeRaw`INSERT INTO saures_pilot.pilot_mail_imap_receipts(mailbox_alias,uidvalidity,uid,disposition,raw_sha256,payload_sha256,message_id) VALUES (${mailbox},${epoch},${entry.uid},${disposition},${entry.rawHash},${entry.payloadHash},${messageId}) ON CONFLICT(mailbox_alias,uidvalidity,uid) DO NOTHING`;
    if(count!==1)throw conflict('MAIL_RECEIPT_CONFLICT');
   }
  }
  if(!replay){
   const n=await t.$executeRaw`UPDATE saures_pilot.pilot_mail_imap_cursors SET last_uid=${through},previous_last_uid=${last},batch_sha256=${batchHash},revision=revision+1,updated_at=clock_timestamp() WHERE mailbox_alias=${mailbox} AND uidvalidity=${epoch} AND last_uid=${last} AND revision=${rev} AND owner_id=${owner}`;
   if(n!==1)throw conflict('MAIL_CURSOR_CONFLICT');await audit(t,r,'mail.imap.commit',owner);
  }
  return {decision:replay?'duplicate':'committed',mailbox_alias:mailbox,uidvalidity:epoch,last_uid:through,revision:rev+1n,projected,holes:entries.length-projected,simulation:true,network:false};
 });
}

const SEND_CODE='MAIL_SEND_PREPARATION_CONFLICT';
async function scopedMessage(t:T,r:Request,i:bigint){const m=await t.mailMessage.findUnique({where:{id:i}});if(!m||!mailScope(r.actor,m.owner_id))throw new NotFoundException();return m}
async function binding(t:T,r:Request,m:Awaited<ReturnType<typeof scopedMessage>>){
 if(await mailboxOwner(t,r,alias(m.mailbox_alias))!==m.owner_id||await senderClient(t,alias(m.sender_alias))!==m.client_id)throw conflict(SEND_CODE);
}
function snapshot(m:Awaited<ReturnType<typeof scopedMessage>>,d:{revision:bigint;subject:string;body:string}){
 return hash(['smtp-draft-v1',String(m.id),String(d.revision),String(m.owner_id),String(m.client_id),m.mailbox_alias,m.sender_alias,d.subject,d.body]);
}
function sameBinding(row:SendRow,m:Awaited<ReturnType<typeof scopedMessage>>){return row.message_id===m.id&&row.owner_id===m.owner_id&&row.client_id===m.client_id&&row.mailbox_alias===m.mailbox_alias&&row.sender_alias===m.sender_alias}
async function lockedDraft(t:T,i:bigint){return (await t.$queryRaw<{revision:bigint;subject:string;body:string}[]>`SELECT revision,subject,body FROM saures_pilot.pilot_mail_drafts WHERE message_id=${i} FOR SHARE`)[0]??null}
const sendColumns=Prisma.sql`message_id,draft_revision,owner_id,client_id,mailbox_alias,sender_alias,subject,body,snapshot_sha256,request_id,prepared_at,status,claim_token,wire_sha256,(claim_expires_at<=clock_timestamp()) AS expired`;
async function sendRow(t:T,i:bigint,lock=false){return (await t.$queryRaw<SendRow[]>`SELECT ${sendColumns} FROM saures_pilot.pilot_mail_send_preparations WHERE message_id=${i}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`)[0]??null}
function reviewReason(v:unknown):ReviewReason{if(v!=='unverified_outcome'&&v!=='duplicate_risk'&&v!=='operator_closed')return bad();return v}
async function reviewRow(t:T,i:bigint){return (await t.$queryRaw<ReviewRow[]>`SELECT reason,reviewed_at FROM saures_pilot.pilot_mail_unknown_reviews WHERE message_id=${i}`)[0]??null}
function publicState(row:SendRow,currentRevision:bigint|null,review:ReviewRow|null=null){return {status:row.status==='claimed'&&row.expired?'unknown':row.status,request_id:row.request_id,draft_revision:String(row.draft_revision),prepared_at:row.prepared_at.toISOString(),draft_current:currentRevision===row.draft_revision,review:review?{decision:'closed_without_resend',reason:review.reason,reviewed_at:review.reviewed_at.toISOString()}:null,network:false,simulation:true}}
async function readPublicState(t:T,row:SendRow,currentRevision:bigint|null){return publicState(row,currentRevision,row.status==='unknown'?await reviewRow(t,row.message_id):null)}
// Caller MUST have already checked the exact message scope in the same transaction.
export async function readSendPreparation(t:T,m:Awaited<ReturnType<typeof scopedMessage>>,currentRevision:bigint|null){const row=await sendRow(t,m.id);if(!row)return null;if(!sameBinding(row,m))throw conflict(SEND_CODE);return readPublicState(t,row,currentRevision)}
export async function prepareSend(db:Database,r:Request,i:bigint,raw:unknown){
 return serial(db,r,SEND_CODE,async t=>{
  const m=await scopedMessage(t,r,i);const p=exact(raw,['revision']),expected=revision(p.revision,1n);await binding(t,r,m);
  const old=await sendRow(t,i,true),d=await lockedDraft(t,i);if(!d||d.revision!==expected)throw conflict(SEND_CODE);
  const h=snapshot(m,d);
  if(old){if(!sameBinding(old,m)||old.draft_revision!==expected||old.snapshot_sha256!==h)throw conflict(SEND_CODE);return readPublicState(t,old,d.revision)}
  const rows=await t.$queryRaw<SendRow[]>`INSERT INTO saures_pilot.pilot_mail_send_preparations(message_id,draft_revision,owner_id,client_id,mailbox_alias,sender_alias,subject,body,snapshot_sha256,request_id,prepared_by,status) VALUES (${i},${expected},${m.owner_id},${m.client_id},${m.mailbox_alias},${m.sender_alias},${d.subject},${d.body},${h},${'DEMO-SMTP-'+h},${r.actor.id},'awaiting_provider') ON CONFLICT(message_id) DO NOTHING RETURNING ${sendColumns}`;
  if(rows.length!==1)throw conflict(SEND_CODE);await audit(t,r,'mail.send.prepare',i);return publicState(rows[0],d.revision);
 });
}

// These two one-shot functions are internal synthetic-runner interfaces, not HTTP routes.
// A wire hash is supplied only by the trusted fixture builder; this state machine
// cannot qualify or submit actual SMTP bytes or reconcile a real provider response.
async function expireClaim(t:T,r:Request,row:SendRow){
 if(row.status!=='claimed'||!row.expired)return row;
 const rows=await t.$queryRaw<SendRow[]>`UPDATE saures_pilot.pilot_mail_send_preparations SET status='unknown',outcome_at=clock_timestamp() WHERE message_id=${row.message_id} AND status='claimed' AND claim_token=${row.claim_token} AND wire_sha256=${row.wire_sha256} AND claim_expires_at<=clock_timestamp() RETURNING ${sendColumns}`;
 if(rows.length!==1)throw conflict(SEND_CODE);await audit(t,r,'mail.send.unknown',row.message_id);return rows[0];
}
export async function claimSyntheticSend(db:Database,r:Request,i:bigint,raw:unknown){
 return serial(db,r,SEND_CODE,async t=>{
  const m=await scopedMessage(t,r,i),p=exact(raw,['request_id','wire_sha256']);const wire=digest(p.wire_sha256);
  let row=await sendRow(t,i,true);if(!row||!sameBinding(row,m)||p.request_id!==row.request_id||(row.status!=='awaiting_provider'&&row.wire_sha256!==wire))throw conflict(SEND_CODE);
  row=await expireClaim(t,r,row);
  if(row.status!=='awaiting_provider')return {status:row.status,allowSyntheticAttempt:false,network:false,simulation:true};
  await binding(t,r,m);const d=await lockedDraft(t,i);
  if(!d||d.revision!==row.draft_revision||snapshot(m,d)!==row.snapshot_sha256||snapshot(m,{revision:row.draft_revision,subject:row.subject,body:row.body})!==row.snapshot_sha256||row.request_id!=='DEMO-SMTP-'+row.snapshot_sha256)throw conflict(SEND_CODE);
  const token=randomBytes(32).toString('hex');
  const n=await t.$executeRaw`UPDATE saures_pilot.pilot_mail_send_preparations SET status='claimed',claim_token=${token},wire_sha256=${wire},claimed_at=clock_timestamp(),claim_expires_at=clock_timestamp()+interval '5 minutes' WHERE message_id=${i} AND status='awaiting_provider' AND request_id=${row.request_id} AND snapshot_sha256=${row.snapshot_sha256}`;
  if(n!==1)throw conflict(SEND_CODE);await audit(t,r,'mail.send.claim',i);return {status:'claimed',allowSyntheticAttempt:true,claim_token:token,request_id:row.request_id,wire_sha256:wire,network:false,simulation:true};
 });
}
export async function recordSyntheticSendOutcome(db:Database,r:Request,i:bigint,raw:unknown){
 return serial(db,r,SEND_CODE,async t=>{
  const m=await scopedMessage(t,r,i),p=exact(raw,['request_id','claim_token','wire_sha256','outcome']);const token=digest(p.claim_token),wire=digest(p.wire_sha256);
  if(p.outcome!=='unknown'&&p.outcome!=='simulated_accepted'&&p.outcome!=='simulated_rejected')return bad();
  let row=await sendRow(t,i,true);if(!row||!sameBinding(row,m)||p.request_id!==row.request_id||row.claim_token!==token||row.wire_sha256!==wire)throw conflict(SEND_CODE);
  row=await expireClaim(t,r,row);
  if(row.status!=='claimed'){
   if(row.status==='unknown'||row.status===p.outcome)return {status:row.status,network:false,simulation:true};throw conflict(SEND_CODE);
  }
  const rows=await t.$queryRaw<SendRow[]>`UPDATE saures_pilot.pilot_mail_send_preparations SET status=CASE WHEN claim_expires_at<=clock_timestamp() THEN 'unknown' ELSE ${p.outcome} END,outcome_at=clock_timestamp() WHERE message_id=${i} AND status='claimed' AND claim_token=${token} AND wire_sha256=${wire} AND request_id=${row.request_id} RETURNING ${sendColumns}`;
  if(rows.length!==1)throw conflict(SEND_CODE);await audit(t,r,'mail.send.'+rows[0].status,i);return {status:rows[0].status,network:false,simulation:true};
 });
}

// Review is a separate immutable receipt, not a delivery outcome or permission
// to retry. Lock the same parent as claim/outcome, before the draft/read receipt.
export async function closeUnknownSend(db:Database,r:Request,i:bigint,raw:unknown){
 return serial(db,r,SEND_CODE,async t=>{
  const m=await scopedMessage(t,r,i),p=exact(raw,['request_id','reason']),reason=reviewReason(p.reason);
  let row=await sendRow(t,i,true);if(!row||!sameBinding(row,m)||p.request_id!==row.request_id)throw conflict(SEND_CODE);
  row=await expireClaim(t,r,row);if(row.status!=='unknown')throw conflict(SEND_CODE);
  const old=await reviewRow(t,i),d=await lockedDraft(t,i);
  if(old){if(old.reason!==reason)throw conflict(SEND_CODE);return publicState(row,d?.revision??null,old)}
  const rows=await t.$queryRaw<ReviewRow[]>`INSERT INTO saures_pilot.pilot_mail_unknown_reviews(message_id,actor_id,reason) VALUES (${i},${r.actor.id},${reason}) ON CONFLICT(message_id) DO NOTHING RETURNING reason,reviewed_at`;
  if(rows.length!==1)throw conflict(SEND_CODE);await audit(t,r,'mail.send.close_unknown',i);return publicState(row,d?.revision??null,rows[0]);
 });
}

// Internal, trusted synthetic fixture only; no SMTP client, addresses, tokens,
// networking, provider response or background retry. This is a deterministic
// fixture plan over persisted content, NOT an RFC SMTP message or delivery claim.
export type SyntheticSmtpPlan=Readonly<{request_id:string;draft_revision:string;mailbox_alias:string;sender_alias:string;subject:string;body:string;snapshot_sha256:string;wire_sha256:string;simulation:true;network:false}>;
type FixturePort=(plan:SyntheticSmtpPlan)=>unknown|Promise<unknown>;
async function readSyntheticSmtpPlan(db:Database,r:Request,i:bigint){
 return serial(db,r,SEND_CODE,async t=>{
  const m=await scopedMessage(t,r,i);let row=await sendRow(t,i,true);if(!row||!sameBinding(row,m))throw conflict(SEND_CODE);
  row=await expireClaim(t,r,row);
  if(row.status!=='awaiting_provider')return {status:row.status,plan:null};
  await binding(t,r,m);const d=await lockedDraft(t,i);
  if(!d||d.revision!==row.draft_revision||snapshot(m,d)!==row.snapshot_sha256||snapshot(m,{revision:row.draft_revision,subject:row.subject,body:row.body})!==row.snapshot_sha256||row.request_id!=='DEMO-SMTP-'+row.snapshot_sha256)throw conflict(SEND_CODE);
  const wire_sha256=hash(['smtp-fixture-wire-v1',row.request_id,row.snapshot_sha256,row.mailbox_alias,row.sender_alias,row.subject,row.body]);
  const plan:SyntheticSmtpPlan=Object.freeze({request_id:row.request_id,draft_revision:String(row.draft_revision),mailbox_alias:row.mailbox_alias,sender_alias:row.sender_alias,subject:row.subject,body:row.body,snapshot_sha256:row.snapshot_sha256,wire_sha256,simulation:true,network:false});
  return {status:row.status,plan};
 });
}
export async function runSyntheticSmtp(db:Database,r:Request,i:bigint,port:FixturePort){
 if(typeof port!=='function')return bad();
 const ready=await readSyntheticSmtpPlan(db,r,i);
 if(!ready.plan)return {status:ready.status,attempted:false,simulation:true,network:false};
 const plan=ready.plan;
 const claim=await claimSyntheticSend(db,r,i,{request_id:plan.request_id,wire_sha256:plan.wire_sha256});
 if(!claim.allowSyntheticAttempt)return {status:claim.status,attempted:false,simulation:true,network:false};
 let result:unknown;let timer:ReturnType<typeof setTimeout>|undefined;
 try{
  result=await Promise.race([Promise.resolve().then(()=>port(plan)),new Promise(resolve=>{timer=setTimeout(()=>resolve('unknown'),1000)})]);
 }catch{result='unknown'}finally{if(timer!==undefined)clearTimeout(timer)}
 const outcome=result==='simulated_accepted'||result==='simulated_rejected'?result:'unknown';
 // If recording fails, propagate the error: never report success. The durable
 // claim remains fenced and only expiry/manual review can close ambiguity.
 const state=await recordSyntheticSendOutcome(db,r,i,{request_id:plan.request_id,wire_sha256:plan.wire_sha256,claim_token:claim.claim_token,outcome});
 return {...state,attempted:true};
}
