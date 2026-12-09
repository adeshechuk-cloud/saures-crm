import {Prisma} from '@prisma/client';
import {phoneMap,completedCall,phoneTranscript,callbackRequired,transcriptDecision} from '../../../packages/core/telephony';
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',network:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
// Executed inside the integration queue transaction. No calls, audio retrieval or messages.
export async function executeTelephony(t:Prisma.TransactionClient,kind:string,raw:unknown,hash:string):Promise<Result>{
 if(kind==='telephony.map'){
  const p=phoneMap(raw),entity_id=BigInt(p.entity_id);
  const valid=p.entity==='employee'?await t.user.findFirst({where:{id:entity_id,active:1n,role:{in:['admin','manager']}}}):await t.client.findFirst({where:{id:entity_id,merged_into:null}});
  if(!valid)return fail('MAPPING_TARGET_UNAVAILABLE');const old=await t.telephonyMapping.findFirst({where:{entity:p.entity,alias:p.alias}});
  if(old)return old.entity_id===entity_id?ok({decision:'duplicate'}):fail('MAPPING_CONFLICT');
  await t.telephonyMapping.create({data:{entity:p.entity,entity_id,alias:p.alias}});return ok({decision:'created'});
 }
 if(kind==='telephony.call.completed'){
  const p=completedCall(raw);const old=await t.telephonyCall.findUnique({where:{external_id:p.external_id}});
  if(old)return old.payload_hash===hash?ok({decision:'duplicate',call_id:old.call_id,task_id:old.task_id}):fail('CALL_CONFLICT');
  const employee=await t.telephonyMapping.findFirst({where:{entity:'employee',alias:p.employee_alias}}),client=await t.telephonyMapping.findFirst({where:{entity:'client',alias:p.client_alias}});
  if(!employee||!client)return fail('MAPPING_REQUIRED');const owner_id=employee.entity_id,client_id=client.entity_id;
  if(!await t.user.findFirst({where:{id:owner_id,active:1n,role:{in:['admin','manager']}}})||!await t.client.findFirst({where:{id:client_id,merged_into:null}}))return fail('MAPPING_TARGET_UNAVAILABLE');
  if(await t.call.findFirst({where:{provider:'telephony-pilot',external_id:p.external_id}}))return fail('EXISTING_CALL_RECONCILE');
  const stamp=new Date().toISOString();const call=await t.call.create({data:{provider:'telephony-pilot',external_id:p.external_id,direction:p.direction,outcome:p.outcome,occurred:p.occurred,duration:BigInt(p.duration),owner_id,client_id,transcript:'',transcript_source:'',status:'Новый',revision:0n,created:stamp,updated:stamp}});
  const task_id=callbackRequired(p.direction,p.outcome)?(await t.task.create({data:{title:'Перезвонить · звонок '+p.external_id,client_id,owner_id,due:stamp.slice(0,10),status:'Открыта',created:stamp,updated:stamp}})).id:null;
  await t.telephonyCall.create({data:{external_id:p.external_id,call_id:call.id,task_id,payload_hash:hash,recording_ref:p.recording_ref,transcript_hash:null}});return ok({decision:'created',call_id:call.id,task_id});
 }
 if(kind==='telephony.transcript'){
  const p=phoneTranscript(raw),link=await t.telephonyCall.findUnique({where:{external_id:p.external_id}});if(!link)return fail('CALL_REQUIRED');
  const call=await t.call.findUnique({where:{id:link.call_id}});if(!call)return fail('CALL_NOT_FOUND');
  const d=transcriptDecision(link.transcript_hash,hash,call.status,call.transcript,call.outcome);
  if(d==='duplicate')return ok({decision:d,call_id:call.id});if(d!=='apply')return fail(d==='conflict'?'TRANSCRIPT_CONFLICT':'TRANSCRIPT_BLOCKED');
  await t.call.update({where:{id:call.id},data:{transcript:p.transcript,transcript_source:'telephony-demo',status:'Расшифрован',revision:{increment:1n},updated:new Date().toISOString()}});
  await t.telephonyCall.update({where:{external_id:p.external_id},data:{transcript_hash:hash}});return ok({decision:'applied',call_id:call.id});
 }
 return fail('UNKNOWN_KIND');
}
