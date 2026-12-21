import {createHash,randomUUID} from 'node:crypto';
import {BadRequestException,ConflictException,ForbiddenException,NotFoundException} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database,requireDemo} from './db';
import type {Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {recognitionInputs,recognitionState} from './speechkit-preparation';
import {callScope} from '../../../packages/core';
import {parseBoundedProviderJson} from '../../../packages/core/provider-inbound';
import {operationRequest,operationState,parseRecognitionStream,recognitionRequest,resultRequest} from '../../../packages/core/speechkit-provider';

type RunStatus='unknown'|'pending'|'ready'|'failed'|'rejected'|'stored';
type Run={call_id:bigint;claim_token:string;claimed_by:bigint;mode:'synthetic-fixture';status:RunStatus;operation_id:string|null};
type FixtureMetadata=Readonly<{callId:string;sha256:string;mime:string;bytes:number;durationSeconds:number}>;
type FixtureOperation={httpStatus:number|null;bodyJson:string};
// Only injected fixture implementations may use this internal service. No transport,
// credentials, endpoint exposure, scheduler or production adapter is registered.
// submit receives metadata ONLY, not audio bytes, request body or a URL.
export type SyntheticSpeechkitPort={kind:'synthetic-fixture';submit(meta:FixtureMetadata):Promise<FixtureOperation>;poll(operationId:string):Promise<FixtureOperation>;result(operationId:string):Promise<Iterable<Uint8Array>>};
const conflict=()=>new ConflictException('Синтетическая заявка отсутствует или состояние изменилось');
const fixtureId=(v:unknown):v is string=>typeof v==='string'&&/^DEMO-[A-Za-z0-9_-]{1,120}$/.test(v);
function guard(request:Request,port:SyntheticSpeechkitPort){
 requireDemo();
 if(process.env.SAURES_SYNTHETIC_SPEECHKIT_TEST!=='1'||port?.kind!=='synthetic-fixture'||!['admin','manager'].includes(request.actor.role))throw new ForbiddenException();
}
const tx=<T>(db:Database,fn:(t:Prisma.TransactionClient)=>Promise<T>)=>db.$transaction(fn,{isolationLevel:Prisma.TransactionIsolationLevel.Serializable});
async function audit(t:Prisma.TransactionClient,r:Request,callId:bigint,action:string){
 await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'call.recognition.synthetic.'+action,entity_id:callId}});
}
async function lockReviewCall(t:Prisma.TransactionClient,r:Request,i:bigint){
 // Actual connected database, not just startup environment, must be the demo.
 const [mode]=await t.$queryRaw<{demo:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND (SELECT value FROM saures_pilot.meta WHERE key='mode')='demo' AS demo`;
 if(mode?.demo!==true)throw new ForbiddenException();
 await verifyWriteActor(t,r);
 const call=await t.call.findUnique({where:{id:i}});
 if(!call||!callScope(r.actor,call.owner_id))throw new NotFoundException();
 const locked=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.calls WHERE id=${i} AND owner_id=${call.owner_id} FOR UPDATE`;
 if(locked.length!==1)throw conflict();
 return call;
}
async function lockSnapshot(t:Prisma.TransactionClient,r:Request,i:bigint){
 const call=await lockReviewCall(t,r,i);
 const reviewed=!!await t.pilotCallResult.findUnique({where:{call_id:i}});
 const {audio,job}=await recognitionInputs(t,i,true);
 if(!job||job.requested_by!==r.actor.id||!audio||recognitionState(call,reviewed,audio,job).status!=='awaiting_provider')throw conflict();
 // Revalidate the identity links from the durable job and prevent concurrent
 // disabling/merging during the short database phase.
 const owner=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.users WHERE id=${call.owner_id} AND active=1 AND role IN ('admin','manager') FOR SHARE`;
 if(owner.length!==1)throw conflict();
 if(call.client_id!==null){
  const client=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.clients WHERE id=${call.client_id} AND merged_into IS NULL FOR SHARE`;
  if(client.length!==1)throw conflict();
 }
 return {call,audio,job};
}
async function lockRun(t:Prisma.TransactionClient,i:bigint){
 const rows=await t.$queryRaw<Run[]>`SELECT call_id,claim_token,claimed_by,mode,status,operation_id FROM saures_pilot.pilot_speechkit_runs WHERE call_id=${i} FOR UPDATE`;
 return rows[0]??null;
}
const reviewReasons=['unverified_outcome','duplicate_risk','operator_closed'] as const;
type ReviewReason=typeof reviewReasons[number];
type UnknownReview={run_id:string;call_revision:bigint;actor_id:bigint;reason:ReviewReason;reviewed_at:Date};
// Opaque identity for the exact run including its known-operation snapshot; this
// never reveals the claim token or the provider operation identifier.
const runId=(run:Run)=>createHash('sha256').update(JSON.stringify(['speechkit-unknown-review-v1',String(run.call_id),run.claim_token,run.operation_id])).digest('hex');
async function readReview(t:Prisma.TransactionClient,i:bigint){
 const rows=await t.$queryRaw<UnknownReview[]>`SELECT run_id,call_revision,actor_id,reason,reviewed_at FROM saures_pilot.pilot_speechkit_unknown_reviews WHERE call_id=${i}`;
 return rows[0]??null;
}
function reviewGuard(r:Request){requireDemo();if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException();}
function reviewView(run:Run,revision:bigint,review:UnknownReview|null){
 if(review&&review.run_id!==runId(run))throw conflict();
 return {state:review?'closed' as const:'unknown' as const,outcome:'UNKNOWN' as const,call_revision:String(review?.call_revision??revision),run_id:runId(run),has_known_operation:fixtureId(run.operation_id),...(review?{decision:'close_without_resend' as const,reason:review.reason,closed_at:review.reviewed_at.toISOString()}:{})};
}
function reviewInput(input:unknown){
 if(!input||typeof input!=='object'||Array.isArray(input))throw new BadRequestException();
 const x=input as Record<string,unknown>;
 if(Object.keys(x).sort().join(',')!=='call_revision,decision,reason,run_id'||x.decision!=='close_without_resend'||!reviewReasons.includes(x.reason as ReviewReason)||typeof x.run_id!=='string'||!(/^[a-f0-9]{64}$/.test(x.run_id))||typeof x.call_revision!=='string'||!(/^(0|[1-9][0-9]{0,18})$/.test(x.call_revision))||BigInt(x.call_revision)>9223372036854775807n)throw new BadRequestException();
 return {reason:x.reason as ReviewReason,runId:x.run_id,revision:BigInt(x.call_revision)};
}
export async function getSyntheticSpeechkitUnknownReview(db:Database,r:Request,i:bigint){
 reviewGuard(r);
 return tx(db,async t=>{
  const call=await lockReviewCall(t,r,i),run=await lockRun(t,i);
  if(!run||run.mode!=='synthetic-fixture'||run.status!=='unknown')return {state:'not_available' as const};
  return reviewView(run,call.revision,await readReview(t,i));
 });
}
export async function closeSyntheticSpeechkitUnknownReview(db:Database,r:Request,i:bigint,input:unknown){
 reviewGuard(r);const expected=reviewInput(input);
 return tx(db,async t=>{
  const call=await lockReviewCall(t,r,i),run=await lockRun(t,i);
  if(!run||run.mode!=='synthetic-fixture'||run.status!=='unknown'||runId(run)!==expected.runId)throw conflict();
  const old=await readReview(t,i);
  if(old){if(old.run_id!==expected.runId||old.reason!==expected.reason||old.call_revision!==expected.revision)throw conflict();return reviewView(run,call.revision,old);}
  if(call.revision!==expected.revision)throw conflict();
  const rows=await t.$queryRaw<UnknownReview[]>`INSERT INTO saures_pilot.pilot_speechkit_unknown_reviews(call_id,run_id,call_revision,actor_id,reason)
   VALUES(${i},${expected.runId},${call.revision},${r.actor.id},${expected.reason}) ON CONFLICT(call_id) DO NOTHING
   RETURNING run_id,call_revision,actor_id,reason,reviewed_at`;
  if(rows.length!==1)throw conflict();await audit(t,r,i,'unknown.close_without_resend');
  return reviewView(run,call.revision,rows[0]);
 });
}
function assertRun(r:Request,run:Run|null){
 if(!run||run.mode!=='synthetic-fixture'||run.claimed_by!==r.actor.id)throw conflict();
 return run;
}
function sameRun(a:Run,b:Run){return a.claim_token===b.claim_token&&a.status===b.status&&a.operation_id===b.operation_id;}
function publicState(run:Run,closed=false){return {status:run.status,operationId:run.operation_id,mode:run.mode,retrySubmit:false as const,...(closed?{closed:true as const}:{})};}
function parsedOperation(input:FixtureOperation|undefined,expectedId?:string){
 try{return operationState(input?.httpStatus??null,parseBoundedProviderJson(input?.bodyJson??'',{preserveNonIntegerLexemes:true}),expectedId);}
 catch{return {status:'UNKNOWN' as const,operationId:expectedId??null,retrySafe:false as const};}
}
async function saveOperation(db:Database,r:Request,i:bigint,before:Run,input:FixtureOperation|undefined){
 const result=parsedOperation(input,before.operation_id??undefined);
 return tx(db,async t=>{
  await lockSnapshot(t,r,i);const current=assertRun(r,await lockRun(t,i));
  if(await readReview(t,i))return publicState(current,true);
  if(!sameRun(current,before))return publicState(current); // competing poll; never regress a newer state
  let status:RunStatus='unknown',operationId=before.operation_id;
  // Only an unambiguous synthetic operation ID qualifies for polling.
  if(result.status!=='UNKNOWN'&&fixtureId(result.operationId)){
   status=result.status==='succeeded'?'ready':result.status;operationId=result.operationId;
  }
  if(status===current.status&&operationId===current.operation_id)return publicState(current);
  const rows=await t.$queryRaw<Run[]>`UPDATE saures_pilot.pilot_speechkit_runs SET status=${status},operation_id=${operationId},updated_at=now()
   WHERE call_id=${i} AND claim_token=${current.claim_token}::uuid AND status=${current.status} AND operation_id IS NOT DISTINCT FROM ${current.operation_id}::text
   RETURNING call_id,claim_token,claimed_by,mode,status,operation_id`;
  if(rows.length!==1)throw conflict();await audit(t,r,i,status);return publicState(rows[0]);
 });
}
/** An explicit one-shot claim commits UNKNOWN before the hypothetical submit.
 * Crash, exception or lost acknowledgement cannot cause a second submit. */
export async function submitSyntheticSpeechkit(db:Database,r:Request,i:bigint,port:SyntheticSpeechkitPort){
 guard(r,port);
 const work=await tx(db,async t=>{
  const {call,audio,job}=await lockSnapshot(t,r,i);
  const old=await lockRun(t,i);if(old)return {old:assertRun(r,old),closed:!!await readReview(t,i),fresh:null} as const;
  const item=await t.callAudio.findUnique({where:{call_id:i}});
  if(!item||item.mime!==audio.mime||item.sha256!==job.audio_sha256)throw conflict();
  // Reuse R16 planner to verify exact bytes and hash locally. Discard its body.
  // No request object or audio ever crosses the injected synthetic port.
  const meta=Object.freeze({callId:String(i),sha256:audio.sha256,mime:audio.mime,bytes:Number(audio.byte_length),durationSeconds:Number(call.duration)});
  recognitionRequest({mime:meta.mime,sha256:meta.sha256,byteLength:meta.bytes,durationSeconds:meta.durationSeconds,content:item.content});
  const token=randomUUID();
  const rows=await t.$queryRaw<Run[]>`INSERT INTO saures_pilot.pilot_speechkit_runs(call_id,claim_token,claimed_by,mode,status)
   VALUES(${i},${token}::uuid,${r.actor.id},'synthetic-fixture','unknown') ON CONFLICT(call_id) DO NOTHING
   RETURNING call_id,claim_token,claimed_by,mode,status,operation_id`;
  if(rows.length!==1)throw conflict();await audit(t,r,i,'claim');
  return {old:null,closed:false,fresh:{run:rows[0],meta}} as const;
 });
 if(work.old)return publicState(work.old,work.closed);
 let result:FixtureOperation|undefined;try{result=await port.submit(work.fresh.meta);}catch{ /* Durable unknown; never submit again. */ }
 return saveOperation(db,r,i,work.fresh.run,result);
}
/** Explicit poll only after an unambiguously known operation ID. No POST fallback. */
export async function pollSyntheticSpeechkit(db:Database,r:Request,i:bigint,port:SyntheticSpeechkitPort){
 guard(r,port);
 const {run,closed}=await tx(db,async t=>{await lockSnapshot(t,r,i);const run=assertRun(r,await lockRun(t,i));return {run,closed:!!await readReview(t,i)};});
 if(closed)return publicState(run,true);
 if(!fixtureId(run.operation_id)||!['pending','unknown'].includes(run.status))return publicState(run);
 operationRequest(run.operation_id); // Validate fixed provider plan locally; no I/O.
 let result:FixtureOperation|undefined;try{result=await port.poll(run.operation_id);}catch{ /* Unknown with known ID remains poll-only. */ }
 return saveOperation(db,r,i,run,result);
}
/** Explicit result collection; atomically store synthetic transcript and receipt
 * only while the original authorized call/audio/revision remain unchanged. */
export async function collectSyntheticSpeechkit(db:Database,r:Request,i:bigint,port:SyntheticSpeechkitPort){
 guard(r,port);
 const {run,closed}=await tx(db,async t=>{await lockSnapshot(t,r,i);const run=assertRun(r,await lockRun(t,i));return {run,closed:!!await readReview(t,i)};});
 if(closed)return publicState(run,true);
 if(run.status!=='ready'||!fixtureId(run.operation_id))return publicState(run);
 resultRequest(run.operation_id);
 let transcript:string|null=null;try{transcript=parseRecognitionStream(await port.result(run.operation_id)).text;}catch{ /* No valid complete result. */ }
 return tx(db,async t=>{
  const {call}=await lockSnapshot(t,r,i),current=assertRun(r,await lockRun(t,i));
  if(await readReview(t,i))return publicState(current,true);
  if(!sameRun(current,run))return publicState(current);
  const status:RunStatus=transcript===null?'rejected':'stored';
  const hash=transcript===null?null:createHash('sha256').update(transcript,'utf8').digest('hex');
  if(transcript!==null){
   const {count}=await t.call.updateMany({where:{id:i,owner_id:call.owner_id,client_id:call.client_id,revision:call.revision,duration:call.duration,outcome:'answered',status:call.status,transcript:'',transcript_source:''},data:{transcript,transcript_source:'speechkit-demo',status:'Расшифрован',revision:{increment:1n},updated:new Date().toISOString()}});
   if(count!==1)throw conflict();
  }
  const rows=await t.$queryRaw<Run[]>`UPDATE saures_pilot.pilot_speechkit_runs SET status=${status},result_text=${transcript},result_sha256=${hash},updated_at=now()
   WHERE call_id=${i} AND claim_token=${run.claim_token}::uuid AND operation_id=${run.operation_id} AND status='ready'
   RETURNING call_id,claim_token,claimed_by,mode,status,operation_id`;
  if(rows.length!==1)throw conflict();await audit(t,r,i,status);return publicState(rows[0]);
 });
}

