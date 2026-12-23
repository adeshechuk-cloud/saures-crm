import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {searchQuery,searchId} from './search-query';
import {AuthGuard,Request} from './auth';
import {id,transport,taskReadScope} from '../../../packages/core';
import {pageNumber} from '../../../packages/contracts';
import {mailScope,mailProposal,mailDraftInput,draftDecision} from '../../../packages/core/mail';
import {verifyWriteActor} from './domain-authority';
import {prepareSend,readSendPreparation,closeUnknownSend} from './mail-transport-state';
function draftConflict(){return new ConflictException({statusCode:409,code:'MAIL_DRAFT_CONFLICT',message:'Черновик изменён; откройте письмо заново'})}
function val<T>(f:()=>T):T{try{return f()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
function staff(r:Request){if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException()}
async function get(t:Prisma.TransactionClient,r:Request,i:bigint){const m=await t.mailMessage.findUnique({where:{id:i}});if(!m||!mailScope(r.actor,m.owner_id))throw new NotFoundException();return m}
@Controller('api/pilot/mail') @UseGuards(AuthGuard)
export class MailController {
 constructor(private db:Database){}
 @Get('messages') async list(@Req() r:Request,@Query('page') raw?:string,@Query('q') rawQ?:string){
  staff(r);const skip=val(()=>(pageNumber(raw,1,100000)-1)*50),q=val(()=>searchQuery(rawQ)),all=r.actor.role==='admin';
  const select={id:true,client_id:true,owner_id:true,mailbox_alias:true,thread_id:true,subject:true,received_at:true,task_id:true} as const;
  const messages=q?await this.db.$queryRaw<Prisma.MailMessageGetPayload<{select:typeof select}>[]>`
   SELECT m.id,m.client_id,m.owner_id,m.mailbox_alias,m.thread_id,m.subject,m.received_at,m.task_id
   FROM saures_pilot.pilot_mail_messages m LEFT JOIN saures_pilot.clients c ON c.id=m.client_id AND c.merged_into IS NULL AND (${all} OR c.owner_id=${r.actor.id})
   WHERE (${all} OR m.owner_id=${r.actor.id})
    AND (m.id=${searchId(q)} OR strpos(lower(m.subject),lower(${q}))>0 OR strpos(lower(COALESCE(c.name,'')),lower(${q}))>0)
   ORDER BY m.received_at DESC,m.id DESC OFFSET ${skip} LIMIT 50`:await this.db.mailMessage.findMany({where:all?{}:{owner_id:r.actor.id},select,skip,take:50,orderBy:[{received_at:'desc'},{id:'desc'}]});
  const tasks=await this.db.task.findMany({where:{id:{in:messages.map(m=>m.task_id)},...taskReadScope(r.actor)},select:{id:true,status:true}});
  return transport(messages.map(m=>({...m,task_status:tasks.find(t=>t.id===m.task_id)?.status??null})));
 }
 @Get('messages/:id') async detail(@Req() r:Request,@Param('id') raw:string){staff(r);const i=val(()=>id(raw));return transport(await this.db.$transaction(async t=>{const message=await get(t,r,i);const thread=await t.mailMessage.findMany({where:{mailbox_alias:message.mailbox_alias,thread_id:message.thread_id,owner_id:message.owner_id,client_id:message.client_id},select:{id:true,subject:true,received_at:true},take:50,orderBy:[{received_at:'desc'},{id:'desc'}]});const draft=await t.mailDraft.findUnique({where:{message_id:i}});return {message,thread,draft,sendPreparation:await readSendPreparation(t,message,draft?.revision??null),task:await t.task.findFirst({where:{id:message.task_id,...taskReadScope(r.actor)},select:{id:true,status:true,due:true}}),proposal:mailProposal(message.subject,message.body,new Date().toISOString().slice(0,10))};},{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));}
 @Post('messages/:id/send-preparation') async sendPreparation(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);return transport(await prepareSend(this.db,r,val(()=>id(raw)),body));}
 @Post('messages/:id/send-preparation/close-unknown') async closeUnknown(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);return transport(await closeUnknownSend(this.db,r,val(()=>id(raw)),body));}
 @Post('messages/:id/draft') async draft(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r);const i=val(()=>id(raw));
  try{return transport(await this.db.$transaction(async t=>{
   await verifyWriteActor(t,r);
   await get(t,r,i);
   const p=val(()=>mailDraftInput(body)),old=await t.mailDraft.findUnique({where:{message_id:i}}),decision=draftDecision(old,p);
   if(decision==='duplicate')return old;
   if(decision==='conflict')throw draftConflict();
   const data={subject:p.subject,body:p.body,actor_id:r.actor.id,updated_at:new Date(),revision:p.revision+1n};
   if(old){
    const changed=await t.mailDraft.updateMany({where:{message_id:i,revision:p.revision},data});
    if(changed.count!==1)throw draftConflict();
   }else await t.mailDraft.create({data:{message_id:i,...data}});
   await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'mail.draft',entity_id:i}});
   return t.mailDraft.findUniqueOrThrow({where:{message_id:i}});
  },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){
   if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034'].includes(e.code))throw draftConflict();throw e
  }
 }
}
