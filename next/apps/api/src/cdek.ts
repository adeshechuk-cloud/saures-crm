import {Prisma} from '@prisma/client';
import {quoteSnapshot,shipmentSnapshot,shipmentTransition,shipmentStates,quoteFresh} from '../../../packages/core/cdek';
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',external_write:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
// No calls to the carrier. Executed inside the integration queue transaction.
export async function executeCdek(t:Prisma.TransactionClient,kind:string,raw:unknown,hash:string):Promise<Result>{
 if(kind==='cdek.quote.snapshot'){
  const p=quoteSnapshot(raw),order_id=BigInt(p.order_id);const old=await t.cdekQuote.findUnique({where:{quote_ref:p.quote_ref}});
  if(old)return old.payload_hash===hash?ok({decision:'duplicate',quote_ref:p.quote_ref}):fail('QUOTE_CONFLICT');
  if(!await t.order.findUnique({where:{id:order_id}}))return fail('ORDER_NOT_FOUND');
  await t.cdekQuote.create({data:{...p,order_id,fee_kopecks:BigInt(p.fee_kopecks),min_days:BigInt(p.min_days),max_days:BigInt(p.max_days),quoted_at:new Date(p.quoted_at),expires_at:new Date(p.expires_at),payload_hash:hash}});
  return ok({decision:'created',quote_ref:p.quote_ref,order_id});
 }
 if(kind==='cdek.shipment.snapshot'){
  const p=shipmentSnapshot(raw),order_id=BigInt(p.order_id),revision=BigInt(p.revision),observed_at=new Date(p.observed_at);
  const old=await t.cdekShipment.findUnique({where:{shipment_ref:p.shipment_ref}});
  if(old&&(old.order_id!==order_id||old.tracking_ref!==p.tracking_ref||old.quote_ref!==p.quote_ref))return fail('SHIPMENT_IDENTITY_CONFLICT');
  if(old){const history=await t.cdekShipmentEvent.findFirst({where:{shipment_ref:p.shipment_ref,revision}});if(history)return history.payload_hash===hash?ok({decision:'duplicate',shipment_ref:p.shipment_ref}):fail('REVISION_CONFLICT');if(revision<old.revision)return ok({decision:'stale',shipment_ref:p.shipment_ref});if(revision===old.revision)return fail('REVISION_CONFLICT');if(observed_at<old.observed_at)return fail('OBSERVATION_TIME_REGRESSION');if(!shipmentTransition(old.status as typeof shipmentStates[number],p.status))return fail('STATUS_REGRESSION');}
  if(!await t.order.findUnique({where:{id:order_id}}))return fail('ORDER_NOT_FOUND');
  if(!old){if(await t.cdekShipment.findUnique({where:{order_id}})||await t.cdekShipment.findUnique({where:{tracking_ref:p.tracking_ref}}))return fail('SHIPMENT_MAPPING_CONFLICT');if(p.quote_ref!==null){const q=await t.cdekQuote.findUnique({where:{quote_ref:p.quote_ref}});if(!q||q.order_id!==order_id)return fail('QUOTE_MAPPING_CONFLICT');}}
  const data={...p,order_id,revision,observed_at,payload_hash:hash};if(old)await t.cdekShipment.update({where:{shipment_ref:p.shipment_ref},data});else await t.cdekShipment.create({data});
  await t.cdekShipmentEvent.create({data:{shipment_ref:p.shipment_ref,revision,observed_at,status:p.status,payload_hash:hash}});
  return ok({decision:old?'updated':'created',shipment_ref:p.shipment_ref,order_id,status:p.status});
 }
 return fail('UNKNOWN_KIND');
}
export async function logisticsDetail(t:Prisma.TransactionClient,order_id:bigint,now=new Date()){
 const quotes=await t.cdekQuote.findMany({where:{order_id},orderBy:{quoted_at:'desc'},take:50});const shipment=await t.cdekShipment.findUnique({where:{order_id}});const history=shipment?await t.cdekShipmentEvent.findMany({where:{shipment_ref:shipment.shipment_ref},orderBy:{revision:'desc'},take:50}):[];
 return {mode:'simulation',quotes:quotes.map(q=>({...q,freshness:quoteFresh(q.expires_at,now)})),shipment,history};
}
