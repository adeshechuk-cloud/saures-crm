import {Prisma} from '@prisma/client';
import {mailMap,mailMessage} from '../../../packages/core/mail';
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',network:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
// Only synthetic events; the caller owns the serializable transaction.
export async function executeMail(t:Prisma.TransactionClient,kind:string,raw:unknown,hash:string):Promise<Result>{
 if(kind==='mail.map'){
  const p=mailMap(raw),entity_id=BigInt(p.entity_id);
  const valid=p.entity==='mailbox'?await t.user.findFirst({where:{id:entity_id,active:1n,role:{in:['admin','manager']}}}):await t.client.findFirst({where:{id:entity_id,merged_into:null}});
  if(!valid)return fail('MAPPING_TARGET_UNAVAILABLE');const old=await t.mailMapping.findFirst({where:{entity:p.entity,alias:p.alias}});
  if(old)return old.entity_id===entity_id?ok({decision:'duplicate'}):fail('MAPPING_CONFLICT');
  await t.mailMapping.create({data:{entity:p.entity,entity_id,alias:p.alias}});return ok({decision:'created'});
 }
 if(kind==='mail.message.received'){
  const p=mailMessage(raw),old=await t.mailMessage.findFirst({where:{mailbox_alias:p.mailbox_alias,external_id:p.external_id}});
  if(old)return old.payload_hash===hash?ok({decision:'duplicate',message_id:old.id,task_id:old.task_id}):fail('MESSAGE_CONFLICT');
  const mailbox=await t.mailMapping.findFirst({where:{entity:'mailbox',alias:p.mailbox_alias}}),sender=await t.mailMapping.findFirst({where:{entity:'sender',alias:p.sender_alias}});
  if(!mailbox||!sender)return fail('MAPPING_REQUIRED');const owner_id=mailbox.entity_id,client_id=sender.entity_id;
  if(!await t.user.findFirst({where:{id:owner_id,active:1n,role:{in:['admin','manager']}}})||!await t.client.findFirst({where:{id:client_id,merged_into:null}}))return fail('MAPPING_TARGET_UNAVAILABLE');
  const thread=await t.mailMessage.findFirst({where:{mailbox_alias:p.mailbox_alias,thread_id:p.thread_id}});
  if(thread&&(thread.client_id!==client_id||thread.owner_id!==owner_id))return fail('THREAD_CONFLICT');
  const stamp=new Date().toISOString();const task=await t.task.create({data:{title:'Обработать письмо · '+p.external_id,client_id,owner_id,due:stamp.slice(0,10),status:'Открыта',created:stamp,updated:stamp}});
  const message=await t.mailMessage.create({data:{...p,received_at:new Date(p.received_at),client_id,owner_id,task_id:task.id,payload_hash:hash}});
  return ok({decision:'created',message_id:message.id,task_id:task.id});
 }
 return fail('UNKNOWN_KIND');
}
