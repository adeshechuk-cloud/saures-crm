import {Prisma} from '@prisma/client';
import {MessengerChannel,messengerMap,messengerMessage} from '../../../packages/core/messenger';
type Result={outcome:'ok'|'permanent';error_code:string|null;result:string|null};
const fail=(error_code:string):Result=>({outcome:'permanent',error_code,result:null});
const ok=(data:Record<string,unknown>):Result=>({outcome:'ok',error_code:null,result:JSON.stringify({mode:'simulation',network:false,...data},(_,v)=>typeof v==='bigint'?String(v):v)});
// Only synthetic private-chat messages, inside the caller's serializable transaction.
export async function executeMessenger(t:Prisma.TransactionClient,channel:MessengerChannel,kind:string,raw:unknown,hash:string):Promise<Result>{
 if(kind==='messenger.map'){
  const p=messengerMap(raw),entity_id=BigInt(p.entity_id);
  const valid=p.entity==='account'?await t.user.findFirst({where:{id:entity_id,active:1n,role:{in:['admin','manager']}}}):await t.client.findFirst({where:{id:entity_id,merged_into:null}});
  if(!valid)return fail('MAPPING_TARGET_UNAVAILABLE');
  if(p.entity==='chat'&&!await t.messengerMapping.findFirst({where:{channel,entity:'account',account_alias:p.account_alias,chat_alias:''}}))return fail('ACCOUNT_MAPPING_REQUIRED');
  const old=await t.messengerMapping.findFirst({where:{channel,entity:p.entity,account_alias:p.account_alias,chat_alias:p.chat_alias}});
  if(old)return old.entity_id===entity_id?ok({decision:'duplicate'}):fail('MAPPING_CONFLICT');
  await t.messengerMapping.create({data:{...p,entity_id,channel}});return ok({decision:'created'});
 }
 if(kind==='messenger.message.received'){
  const p=messengerMessage(raw),scope={channel,account_alias:p.account_alias,chat_alias:p.chat_alias};
  const old=await t.messengerMessage.findFirst({where:{...scope,external_id:p.external_id}});
  if(old)return old.payload_hash===hash?ok({decision:'duplicate',message_id:old.id,task_id:old.task_id}):fail('MESSAGE_CONFLICT');
  const account=await t.messengerMapping.findFirst({where:{channel,entity:'account',account_alias:p.account_alias,chat_alias:''}}),chat=await t.messengerMapping.findFirst({where:{...scope,entity:'chat'}});
  if(!account||!chat)return fail('MAPPING_REQUIRED');const owner_id=account.entity_id,client_id=chat.entity_id;
  if(!await t.user.findFirst({where:{id:owner_id,active:1n,role:{in:['admin','manager']}}})||!await t.client.findFirst({where:{id:client_id,merged_into:null}}))return fail('MAPPING_TARGET_UNAVAILABLE');
  const previous=await t.messengerMessage.findFirst({where:scope});if(previous&&(previous.owner_id!==owner_id||previous.client_id!==client_id))return fail('CHAT_CONFLICT');
  const stamp=new Date().toISOString();const task=await t.task.create({data:{title:'Обработать сообщение мессенджера',client_id,owner_id,due:stamp.slice(0,10),status:'Открыта',created:stamp,updated:stamp}});
  const message=await t.messengerMessage.create({data:{...p,channel,received_at:new Date(p.received_at),client_id,owner_id,task_id:task.id,payload_hash:hash}});
  return ok({decision:'created',message_id:message.id,task_id:task.id});
 }
 return fail('UNKNOWN_KIND');
}
