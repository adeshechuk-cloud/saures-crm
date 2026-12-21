import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {id,transport,taskReadScope} from '../../../packages/core';
import {pageNumber} from '../../../packages/contracts';
import {messengerScope,messengerProposal,messengerDraftInput,messengerDraftDecision} from '../../../packages/core/messenger';
import {closeMessengerUnknown,lockMessengerParent,prepareMessengerSend,readMessengerSendPreparation} from './messenger-send-state';
function val<T>(f:()=>T):T{try{return f()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
function staff(r:Request){if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException()}
async function get(t:Prisma.TransactionClient,r:Request,i:bigint){const m=await t.messengerMessage.findUnique({where:{id:i}});if(!m||!messengerScope(r.actor,m.owner_id))throw new NotFoundException();return m}
const draftConflict=()=>new ConflictException({statusCode:409,code:'MESSENGER_DRAFT_CONFLICT',message:'Черновик изменён; откройте сообщение заново'});
@Controller('api/pilot/messenger') @UseGuards(AuthGuard)
export class MessengerController {
 constructor(private db:Database){}
 @Get('chats') async chats(@Req() r:Request,@Query('page') raw?:string,@Query('channel') rawChannel?:string,@Query('q') rawQuery?:string){
  staff(r);const page=val(()=>pageNumber(raw,1,100000)),pageSize=50;
  const channel=rawChannel===undefined?'':rawChannel;
  if(channel!==''&&channel!=='telegram'&&channel!=='max')throw new BadRequestException('Некорректный канал');
  const q=val(()=>{if(rawQuery===undefined)return '';if(typeof rawQuery!=='string'||rawQuery.length>2000||/[\u0000\uD800-\uDFFF]/u.test(rawQuery))throw Error('Некорректный поиск');const value=rawQuery.trim();if(value.length>200)throw Error('Некорректный поиск');return value});
  // Rank all scoped inbound rows, not just matching ones: a match on older
  // history must never replace the canonical latest message of that exact group.
  // strpos is literal and parameters are bound, including %/_/\\ in a query.
  const rows=await this.db.$queryRaw<Record<string,unknown>[]>`
   WITH ranked AS (
    SELECT m.id,m.channel,m.account_alias,m.chat_alias,m.owner_id,m.client_id,m.received_at,m.task_id,
      left(m.body,180) AS preview,c.name AS client_name,c.kind AS client_kind,u.name AS owner_name,
      t.status AS task_status,
      row_number() OVER (PARTITION BY m.channel,m.account_alias,m.chat_alias,m.owner_id,m.client_id ORDER BY m.received_at DESC,m.id DESC) AS position,
      bool_or(${q}='' OR strpos(lower(m.account_alias),lower(${q}))>0 OR strpos(lower(m.chat_alias),lower(${q}))>0
       OR strpos(lower(m.body),lower(${q}))>0 OR strpos(lower(COALESCE(c.name,'')),lower(${q}))>0)
       OVER (PARTITION BY m.channel,m.account_alias,m.chat_alias,m.owner_id,m.client_id) AS matched
    FROM saures_pilot.pilot_messenger_messages m
    LEFT JOIN saures_pilot.clients c ON c.id=m.client_id AND c.merged_into IS NULL AND (${r.actor.role==='admin'} OR c.owner_id=${r.actor.id})
    LEFT JOIN saures_pilot.users u ON u.id=m.owner_id
    LEFT JOIN saures_pilot.tasks t ON t.id=m.task_id AND t.owner_id=m.owner_id AND t.client_id=m.client_id
    WHERE m.channel IN ('telegram','max') AND (${channel}='' OR m.channel=${channel})
      AND (${r.actor.role==='admin'} OR m.owner_id=${r.actor.id})
   )
   SELECT id,channel,account_alias,chat_alias,owner_id,client_id,received_at,task_id,preview,client_name,client_kind,owner_name,task_status
   FROM ranked WHERE position=1 AND matched ORDER BY received_at DESC,id DESC
   OFFSET ${(page-1)*pageSize} LIMIT ${pageSize+1}`;
  return transport({rows:rows.slice(0,pageSize),page,pageSize,hasMore:rows.length>pageSize});
 }
 @Get('messages') async list(@Req() r:Request,@Query('page') raw?:string,@Query('channel') channel?:string){staff(r);const p=val(()=>pageNumber(raw,1,100000));if(channel&&channel!=='telegram'&&channel!=='max')throw new BadRequestException('Неизвестный канал');const messages=await this.db.messengerMessage.findMany({where:{...(r.actor.role==='admin'?{}:{owner_id:r.actor.id}),...(channel?{channel}:{})},select:{id:true,channel:true,client_id:true,account_alias:true,chat_alias:true,received_at:true,task_id:true},skip:(p-1)*50,take:50,orderBy:[{received_at:'desc'},{id:'desc'}]});const tasks=await this.db.task.findMany({where:{id:{in:messages.map(m=>m.task_id)},...taskReadScope(r.actor)},select:{id:true,status:true}});return transport(messages.map(m=>({...m,task_status:tasks.find(t=>t.id===m.task_id)?.status??null})));}
 @Get('messages/:id') async detail(@Req() r:Request,@Param('id') raw:string){
  staff(r);const i=val(()=>id(raw));return transport(await this.db.$transaction(async t=>{
   const message=await get(t,r,i);const thread=await t.messengerMessage.findMany({where:{channel:message.channel,account_alias:message.account_alias,chat_alias:message.chat_alias,owner_id:message.owner_id,client_id:message.client_id},select:{id:true,body:true,received_at:true},take:50,orderBy:[{received_at:'desc'},{id:'desc'}]});
   const draft=await t.messengerDraft.findUnique({where:{message_id:i}});
   return {message,thread,draft,sendPreparation:await readMessengerSendPreparation(t,message,draft),task:await t.task.findFirst({where:{id:message.task_id,client_id:message.client_id,owner_id:message.owner_id,...taskReadScope(r.actor)},select:{id:true,status:true,due:true}}),proposal:messengerProposal(message.body,new Date().toISOString().slice(0,10))};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Get('messages/:id/send-preparation') async readPreparation(@Req() r:Request,@Param('id') raw:string){
  staff(r);const i=val(()=>id(raw));return transport(await this.db.$transaction(async t=>{
   const message=await get(t,r,i);return readMessengerSendPreparation(t,message,await t.messengerDraft.findUnique({where:{message_id:i}}));
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Post('messages/:id/send-preparation') async sendPreparation(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);return transport(await prepareMessengerSend(this.db,r,val(()=>id(raw)),body));}
 @Post('messages/:id/send-preparation/close-unknown') async closeUnknown(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);return transport(await closeMessengerUnknown(this.db,r,val(()=>id(raw)),body));}
 @Post('messages/:id/draft') async draft(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r);const i=val(()=>id(raw));
  try{return transport(await this.db.$transaction(async t=>{
   await verifyWriteActor(t,r);await lockMessengerParent(t,r,i);
   const p=val(()=>messengerDraftInput(body)),old=await t.messengerDraft.findUnique({where:{message_id:i}}),decision=messengerDraftDecision(old,p);
   if(decision==='duplicate')return old;
   if(decision==='conflict')throw draftConflict();
   const data={body:p.body,actor_id:r.actor.id,updated_at:new Date(),revision:p.revision+1n};
   if(old){const changed=await t.messengerDraft.updateMany({where:{message_id:i,revision:p.revision},data});if(changed.count!==1)throw draftConflict();}
   else await t.messengerDraft.create({data:{message_id:i,...data}});
   await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'messenger.draft',entity_id:i}});
   return t.messengerDraft.findUniqueOrThrow({where:{message_id:i}});
  },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}
  catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505'].includes(String(e.meta?.code)))))throw draftConflict();throw e}
 }
}
