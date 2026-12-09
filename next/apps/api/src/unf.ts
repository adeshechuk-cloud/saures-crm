import {Prisma} from '@prisma/client';
import {mappingDecision,revisionDecision,orderPreparation,paymentSummary} from '../../../packages/core/unf';
// Called inside the queue transaction. No external connection or write.
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',external_write:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
export async function executeUnf(t:Prisma.TransactionClient,kind:string,p:Record<string,string>,hash:string):Promise<Result>{
 if(kind==='unf.map'){
  const entity=p.entity,entity_id=BigInt(p.entity_id),external_id=p.external_id;
  const exists=entity==='client'?await t.client.findFirst({where:{id:entity_id,merged_into:null}}):entity==='product'?await t.product.findUnique({where:{id:entity_id}}):await t.order.findUnique({where:{id:entity_id}});
  if(!exists)return fail('ENTITY_NOT_FOUND');
  const a=await t.unfMapping.findFirst({where:{entity,entity_id}}),b=await t.unfMapping.findFirst({where:{entity,external_id}});
  const decision=mappingDecision(a?.external_id??null,b?String(b.entity_id):null,p.entity_id,external_id);
  if(decision==='conflict')return fail('MAPPING_CONFLICT');
  if(decision==='apply')await t.unfMapping.create({data:{entity,entity_id,external_id}});
  return ok({decision,entity,entity_id,external_id});
 }
 if(kind==='unf.order.prepare'){
  const order=await t.order.findUnique({where:{id:BigInt(p.order_id)}});if(!order)return fail('ORDER_NOT_FOUND');
  const mapping=await t.unfMapping.findFirst({where:{entity:'order',entity_id:order.id}});
  const client=await t.unfMapping.findFirst({where:{entity:'client',entity_id:order.client_id}});
  const items=await t.orderItem.findMany({where:{order_id:order.id}});
  const missing:string[]=[];for(const item of items){if(item.product_id===null||!await t.unfMapping.findFirst({where:{entity:'product',entity_id:item.product_id}}))missing.push(String(item.id));}
  const plan=orderPreparation(order.source,!!mapping);return ok({...plan,order_id:order.id,external_id:mapping?.external_id??null,client_mapped:!!client,missing_item_ids:missing,ready:plan.decision==='ready_for_manual_review'&&!!client&&items.length>0&&!missing.length&&order.status!=='Отменён'});
 }
 const entity=kind==='unf.product.snapshot'?'product':kind==='unf.finance.snapshot'?'order':null;if(!entity)return fail('UNKNOWN_KIND');
 const map=await t.unfMapping.findFirst({where:{entity,external_id:p.external_id}});if(!map)return fail('MAPPING_REQUIRED');const revision=BigInt(p.revision);
 if(entity==='product'){
  const product_id=map.entity_id;if(!await t.product.findUnique({where:{id:product_id}}))return fail('ENTITY_NOT_FOUND');
  const old=await t.unfProductSnapshot.findUnique({where:{product_id}}),decision=revisionDecision(old,revision,hash);
  if(decision==='conflict')return fail('REVISION_CONFLICT');
  if(decision==='apply'){const values={retail:BigInt(p.retail),dealer:BigInt(p.dealer),stock:BigInt(p.stock)};const data={revision,payload_hash:hash,...values};await t.unfProductSnapshot.upsert({where:{product_id},create:{product_id,...data},update:data});await t.product.update({where:{id:product_id},data:values});}
  return ok({decision,product_id,revision});
 }
 const order_id=map.entity_id;if(!await t.order.findUnique({where:{id:order_id}}))return fail('ENTITY_NOT_FOUND');
 const old=await t.unfFinanceSnapshot.findUnique({where:{order_id}}),decision=revisionDecision(old,revision,hash);if(decision==='conflict')return fail('REVISION_CONFLICT');
 if(decision==='apply'){const data={revision,payload_hash:hash,invoiced:BigInt(p.invoiced),paid:BigInt(p.paid),realized:BigInt(p.realized)};await t.unfFinanceSnapshot.upsert({where:{order_id},create:{order_id,...data},update:data});}
 const effective=await t.unfFinanceSnapshot.findUniqueOrThrow({where:{order_id}});return ok({decision,order_id,revision:effective.revision,invoiced:effective.invoiced,paid:effective.paid,realized:effective.realized,...paymentSummary(effective.invoiced,effective.paid)});
}
