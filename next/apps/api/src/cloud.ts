import {Prisma} from '@prisma/client';
import {cloudMap,cloudSnapshot,cloudEvent,cloudRevision,freshness} from '../../../packages/core/cloud';
import {mappingDecision} from '../../../packages/core/unf';
// No network requests or device-control commands. Called inside the queue transaction.
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',external_write:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
export async function executeCloud(t:Prisma.TransactionClient,kind:string,raw:unknown,hash:string):Promise<Result>{
 if(kind==='cloud.map'){
  const p=cloudMap(raw),device_id=BigInt(p.device_id),external_id=p.external_id;
  const d=await t.serviceDevice.findUnique({where:{id:device_id}});if(!d)return fail('DEVICE_NOT_FOUND');if(d.serial.toUpperCase()!==p.serial)return fail('SERIAL_MISMATCH');
  const a=await t.cloudMapping.findUnique({where:{device_id}}),b=await t.cloudMapping.findUnique({where:{external_id}});
  const decision=mappingDecision(a?.external_id??null,b?String(b.device_id):null,p.device_id,external_id);
  if(decision==='conflict')return fail('MAPPING_CONFLICT');if(decision==='apply')await t.cloudMapping.create({data:{device_id,external_id}});return ok({decision,device_id,external_id});
 }
 if(kind==='cloud.telemetry.snapshot'){
  const p=cloudSnapshot(raw),m=await t.cloudMapping.findUnique({where:{external_id:p.external_id}});if(!m)return fail('DEVICE_MAPPING_REQUIRED');
  const device_id=m.device_id,revision=BigInt(p.revision),observed_at=new Date(p.observed_at),old=await t.cloudTelemetry.findUnique({where:{device_id}});
  const decision=cloudRevision(old,revision,hash,observed_at);if(decision==='conflict')return fail('REVISION_CONFLICT');if(decision==='time_regression')return fail('OBSERVATION_TIME_REGRESSION');
  if(decision==='apply'){
   const data={revision,payload_hash:hash,observed_at,last_seen_at:p.last_seen_at===null?null:new Date(p.last_seen_at),reported_state:p.reported_state,battery_mv:p.battery_mv===null?null:BigInt(p.battery_mv),signal_dbm:p.signal_dbm===null?null:BigInt(p.signal_dbm),firmware:p.firmware};
   await t.cloudTelemetry.upsert({where:{device_id},create:{device_id,...data},update:data});
  }
  return ok({decision,device_id,revision:decision==='apply'?revision:old?.revision});
 }
 if(kind==='cloud.event'){
  const p=cloudEvent(raw),m=await t.cloudMapping.findUnique({where:{external_id:p.external_id}});if(!m)return fail('DEVICE_MAPPING_REQUIRED');
  const device_id=m.device_id,old=await t.cloudEvent.findFirst({where:{device_id,external_event_id:p.external_event_id}});
  if(old)return old.payload_hash===hash?ok({decision:'duplicate',device_id,event_id:old.id}):fail('EVENT_CONFLICT');
  const e=await t.cloudEvent.create({data:{device_id,external_event_id:p.external_event_id,occurred_at:new Date(p.occurred_at),code:p.code,severity:p.severity,payload_hash:hash}});
  return ok({decision:'created',device_id,event_id:e.id});
 }
 return fail('UNKNOWN_KIND');
}
export async function cloudDiagnostic(t:Prisma.TransactionClient,device_id:bigint,now=new Date()){
 const mapping=await t.cloudMapping.findUnique({where:{device_id}}),snapshot=await t.cloudTelemetry.findUnique({where:{device_id}});
 const events=await t.cloudEvent.findMany({where:{device_id},orderBy:[{occurred_at:'desc'},{id:'desc'}],take:50});
 return {mode:'simulation',network:false,mapping,snapshot,freshness:freshness(snapshot?.observed_at??null,now),freshness_threshold_hours:24,events};
}
