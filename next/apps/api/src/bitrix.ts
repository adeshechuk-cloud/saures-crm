import {Prisma} from '@prisma/client';
import {bitrixMap,bitrixSnapshot,compositionHash,reconcileDecision,statusUpdate} from '../../../packages/core/bitrix';
import {mappingDecision,revisionDecision} from '../../../packages/core/unf';
// Executed inside the integration queue transaction. No remote API, no external writes.
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',external_write:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
export async function executeBitrix(t:Prisma.TransactionClient,kind:string,raw:unknown,hash:string,actor:bigint):Promise<Result>{
 if(kind==='bitrix.map'){
  const p=bitrixMap(raw),entity=p.entity,entity_id=BigInt(p.entity_id),external_id=p.external_id;
  const exists=entity==='client'?await t.client.findFirst({where:{id:entity_id,merged_into:null}}):await t.product.findUnique({where:{id:entity_id}});
  if(!exists)return fail('ENTITY_NOT_FOUND');
  const a=await t.bitrixMapping.findFirst({where:{entity,entity_id}}),b=await t.bitrixMapping.findFirst({where:{entity,external_id}});
  const decision=mappingDecision(a?.external_id??null,b?String(b.entity_id):null,p.entity_id,external_id);
  if(decision==='conflict')return fail('MAPPING_CONFLICT');
  if(decision==='apply')await t.bitrixMapping.create({data:{entity,entity_id,external_id}});
  return ok({decision,entity,entity_id,external_id});
 }
 if(kind==='bitrix.order.reconcile'){
  const p=raw as {external_id:string};const found=await t.order.findMany({where:{source:{in:['bitrix','bitrix-demo']},external_id:p.external_id},take:2});
  if(found.length>1)return fail('AMBIGUOUS_ORDER');const order=found[0];if(!order)return ok(reconcileDecision(false,false,false));
  const map=await t.unfMapping.findFirst({where:{entity:'order',entity_id:order.id}}),finance=await t.unfFinanceSnapshot.findUnique({where:{order_id:order.id}});
  return ok({...reconcileDecision(true,!!map,!!finance),order_id:order.id,external_id:p.external_id,unf_external_id:map?.external_id??null,site_payment:order.payment,unf_finance:finance?{invoiced:finance.invoiced,paid:finance.paid,realized:finance.realized}:null});
 }
 if(kind!=='bitrix.order.snapshot')return fail('UNKNOWN_KIND');
 const p=bitrixSnapshot(raw),revision=BigInt(p.revision),external_id=p.external_id,composition_hash=compositionHash(p);
 const old=await t.bitrixOrderSnapshot.findUnique({where:{external_id}});
 if(old){
  const order=await t.order.findUnique({where:{id:old.order_id}});if(!order||order.source!=='bitrix'||order.external_id!==external_id)return fail('ORDER_LINK_CONFLICT');
  const decision=revisionDecision(old,revision,hash);
  if(decision==='conflict')return fail('REVISION_CONFLICT');
  if(decision!=='apply')return ok({decision,order_id:order.id,revision:old.revision});
  if(old.composition_hash!==composition_hash)return fail('COMPOSITION_CHANGED');
  if(statusUpdate(order.status,p.status)!=='apply')return fail('CANCELLED_ORDER');
  await t.order.update({where:{id:order.id},data:{status:p.status,payment:p.payment,shipping:p.shipping}});
  await t.bitrixOrderSnapshot.update({where:{external_id},data:{revision,payload_hash:hash}});
  return ok({decision:'updated',order_id:order.id,revision});
 }
 if(await t.order.findFirst({where:{source:{in:['bitrix','bitrix-demo']},external_id}}))return fail('EXISTING_ORDER_REQUIRES_RECONCILIATION');
 const cm=await t.bitrixMapping.findFirst({where:{entity:'client',external_id:p.client_external_id}});if(!cm)return fail('CLIENT_MAPPING_REQUIRED');
 const client=await t.client.findFirst({where:{id:cm.entity_id,merged_into:null}});if(!client)return fail('CLIENT_NOT_FOUND');
 const items=[];for(const item of p.items){const m=await t.bitrixMapping.findFirst({where:{entity:'product',external_id:item.product_external_id}});if(!m)return fail('PRODUCT_MAPPING_REQUIRED');const prod=await t.product.findUnique({where:{id:m.entity_id}});if(!prod)return fail('PRODUCT_NOT_FOUND');items.push({product_id:prod.id,sku:prod.sku,name:prod.name,quantity:BigInt(item.quantity),unit_price:BigInt(item.unit_price),discount_bp:BigInt(item.discount_bp),line_total:BigInt(item.line_total)});}
 const owner=client.owner_id!==null?await t.user.findFirst({where:{id:client.owner_id,active:1n,role:{in:['admin','manager']}}}):null;const owner_id=owner?.id??actor;
 const order=await t.order.create({data:{client_id:client.id,owner_id,source:'bitrix',external_id,status:p.status,payment:p.payment,shipping:p.shipping,delivery_fee:BigInt(p.delivery_fee),total:BigInt(p.total),created:p.created+'T00:00:00.000Z'}});
 await t.orderItem.createMany({data:items.map(i=>({...i,order_id:order.id}))});
 const now=new Date().toISOString();const task=await t.task.create({data:{title:'Проверить интернет-заказ '+external_id,client_id:client.id,owner_id,due:now.slice(0,10),status:'Открыта',created:now,updated:now}});
 await t.bitrixOrderSnapshot.create({data:{external_id,order_id:order.id,revision,payload_hash:hash,composition_hash,task_id:task.id}});
 return ok({decision:'created',order_id:order.id,task_id:task.id,revision});
}
