import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Post,Query,Req,StreamableFile,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {callInput,callProposal,callReview,callScope,id,obj,txt,num,transport,serviceDeadline} from '../../../packages/core';
import {pageNumber} from '../../../packages/contracts';
const now=()=>new Date().toISOString();
function val<T>(f:()=>T):T{try{return f()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
function staff(r:Request){if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException()}
async function tx<T>(db:Database,f:(t:Prisma.TransactionClient)=>Promise<T>){try{return transport(await db.$transaction(f,{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034','P2003'].includes(e.code))throw new ConflictException('Конфликт данных, повторите запрос');throw e}}
async function get(t:Prisma.TransactionClient,r:Request,i:bigint){const a=await t.call.findUnique({where:{id:i}});if(!a||!callScope(r.actor,a.owner_id))throw new NotFoundException();return a}
async function audit(t:Prisma.TransactionClient,r:Request,i:bigint,action:string){await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'call.'+action,entity_id:i}})}
@Controller('api/pilot/communication') @UseGuards(AuthGuard)
export class CommunicationController{
 constructor(private db:Database){}
 @Get('calls') async list(@Req() r:Request,@Query('page') p?:string){staff(r);return transport(await this.db.call.findMany({where:r.actor.role==='admin'?{}:{owner_id:r.actor.id},select:{id:true,client_id:true,owner_id:true,direction:true,outcome:true,occurred:true,duration:true,status:true,revision:true,provider:true},orderBy:{id:'desc'},skip:val(()=>(pageNumber(p,1,100000)-1)*50),take:50}))}
 @Get('calls/:id') async detail(@Req() r:Request,@Param('id') raw:string){
  staff(r);
  const i=val(()=>id(raw));
  const call=await get(this.db,r,i);
  const [origin,recording,result,drafts]=await Promise.all([
   this.db.legacyCallDetail.findUnique({where:{id:i},select:{phone:true}}),
   this.db.callAudio.findUnique({where:{call_id:i},select:{mime:true}}),
   this.db.pilotCallResult.findUnique({where:{call_id:i}}),
   this.db.callDraft.findMany({where:{call_id:i},orderBy:{id:'asc'}}),
  ]);
  return transport({call:origin?.phone?{...call,phone:origin.phone}:call,hasAudio:!!recording,result,drafts});
 }
 @Get('calls/:id/audio') async audio(@Req() r:Request,@Param('id') raw:string){
  staff(r);
  const i=val(()=>id(raw));
  const recording=await this.db.$transaction(async t=>{
   await get(t,r,i);
   const item=await t.callAudio.findUnique({where:{call_id:i}});
   if(!item)throw new NotFoundException('Аудиозапись отсутствует');
   await audit(t,r,i,'listen');
   return item;
  });
  return new StreamableFile(Buffer.from(recording.content),{type:recording.mime});
 }
 @Post('calls') async create(@Req() r:Request,@Body() body:unknown){staff(r);const x=val(()=>callInput(body));return tx(this.db,async t=>{await verifyWriteActor(t,r);const key=String(r.actor.id)+'-'+x.external_id;const old=await t.call.findFirst({where:{provider:'manual-pilot',external_id:key}});if(old){if(old.client_id!==x.client_id||old.direction!==x.direction||old.outcome!==x.outcome||old.duration!==x.duration||old.transcript!==x.transcript)throw new ConflictException('Ключ звонка уже использован');return old}if(x.client_id!==null&&!await t.client.findFirst({where:{id:x.client_id,merged_into:null}}))throw new BadRequestException('Клиент не найден');const a=await t.call.create({data:{...x,external_id:key,provider:'manual-pilot',owner_id:r.actor.id,occurred:now(),created:now(),updated:now(),transcript_source:x.transcript?'manual':'',status:'Новый',revision:0n}});await audit(t,r,a.id,'create');return a})}
 @Post('calls/:id/transcript') async transcript(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);const i=val(()=>id(raw)),x=val(()=>{const v=obj(body,['revision','transcript']);return{revision:num(v.revision,0n,1000000000n),transcript:txt(v.transcript,30000)}});return tx(this.db,async t=>{await verifyWriteActor(t,r);const a=await get(t,r,i);if(a.status==='Принят'||a.outcome==='missed'||a.revision!==x.revision)throw new ConflictException('Звонок принят, пропущен или изменён');const row=await t.call.update({where:{id:i},data:{transcript:x.transcript,transcript_source:'manual',revision:{increment:1},status:'Расшифрован',updated:now()}});await audit(t,r,i,'transcript');return row})}
 @Post('calls/:id/client') async client(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);const i=val(()=>id(raw)),x=val(()=>{const v=obj(body,['revision','client_id']);return{revision:num(v.revision,0n,1000000000n),client_id:id(v.client_id)}});return tx(this.db,async t=>{await verifyWriteActor(t,r);const a=await get(t,r,i);if(a.status==='Принят'||a.revision!==x.revision)throw new ConflictException('Звонок принят или изменён');if(a.provider==='telephony-pilot'&&a.client_id!==x.client_id)throw new ConflictException('Клиент импортированного звонка фиксирован; требуется сверка');if(!await t.client.findFirst({where:{id:x.client_id,merged_into:null}}))throw new BadRequestException('Клиент не найден');if(await t.serviceTicket.findFirst({where:{call_id:i,client_id:{not:x.client_id}}}))throw new ConflictException('Звонок связан с другим клиентом');const row=await t.call.update({where:{id:i},data:{client_id:x.client_id,revision:{increment:1},updated:now()}});await audit(t,r,i,'client');return row})}
 @Get('calls/:id/proposal') async proposal(@Req() r:Request,@Param('id') raw:string){staff(r);const a=await get(this.db,r,val(()=>id(raw)));if(a.status==='Принят'||(!a.transcript&&a.outcome!=='missed'))throw new ConflictException('Нужна непринятая расшифровка');return transport({revision:a.revision,...callProposal(a.transcript,a.outcome,now().slice(0,10))})}
 @Post('calls/:id/apply') async apply(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);const i=val(()=>id(raw)),x=val(()=>callReview(body));return tx(this.db,async t=>{await verifyWriteActor(t,r);const a=await get(t,r,i);const old=await t.pilotCallResult.findUnique({where:{call_id:i}});if(old)return old;if(a.status==='Принят'||a.revision!==x.revision||(!a.transcript&&a.outcome!=='missed'))throw new ConflictException('Звонок принят, изменён или отсутствует расшифровка');if(a.outcome==='missed'&&x.kind!=='Пропущенный'||a.outcome!=='missed'&&x.kind==='Пропущенный')throw new BadRequestException('Тип не соответствует результату звонка');const cid=a.client_id,owner=a.owner_id,stamp=now();const linked=['Лид','Сделка','Поддержка','Монтаж'].includes(x.kind);if(linked&&cid===null)throw new BadRequestException('Нужен существующий клиент');if(cid!==null&&!await t.client.findFirst({where:{id:cid,merged_into:null}}))throw new BadRequestException('Клиент недоступен');let lead_id:bigint|null=null,deal_id:bigint|null=null,ticket_id:bigint|null=null,request_id:bigint|null=null,task_id:bigint|null=null;
 if(cid!==null&&x.kind==='Лид'){if(await t.lead.findFirst({where:{client_id:cid,status:{in:['Новый','Квалифицирован']}}}))throw new ConflictException('Есть активный лид: обработайте его в продажах, здесь выберите комментарий');lead_id=(await t.lead.create({data:{client_id:cid,owner_id:owner,title:x.title,pipeline:'B2B',source:'Телефония',need:x.comment,status:'Новый',reason:'',created:stamp,updated:stamp}})).id}
 if(cid!==null&&x.kind==='Сделка'){if(await t.deal.findFirst({where:{client_id:cid,stage:{notIn:['Успешна','Проиграна']}}}))throw new ConflictException('Есть активная сделка: обработайте её в продажах, здесь выберите комментарий');deal_id=(await t.deal.create({data:{client_id:cid,owner_id:owner,title:x.title,pipeline:'B2B',stage:'Выявление потребностей',need:x.comment,amount:0n,probability:0n,next_action:x.next_action,next_due:x.next_due,reason:'',created:stamp,updated:stamp}})).id}
 if(cid!==null&&x.kind==='Поддержка'){const existing=await t.serviceTicket.findFirst({where:{call_id:i}});if(existing){if(existing.client_id!==cid)throw new ConflictException('Историческая связь не совпадает с клиентом');ticket_id=existing.id}else{ticket_id=(await t.serviceTicket.create({data:{client_id:cid,owner_id:owner,call_id:i,title:x.title,description:x.comment,category:'Другое',priority:'P3',status:'Новая',first_due:serviceDeadline(new Date(stamp),'P3'),created:stamp,updated:stamp}})).id;await t.serviceHistory.create({data:{ticket_id,actor_id:r.actor.id,action:'create',note:'Создано из звонка',created:stamp}})}}
 if(cid!==null&&x.kind==='Монтаж'){request_id=(await t.partnerRequest.create({data:{client_id:cid,owner_id:owner,title:x.title,kind:'Монтаж',address:'',need:x.comment,status:'Новая',created:stamp,updated:stamp}})).id;await t.partnerHistory.create({data:{request_id,actor:'staff:'+String(r.actor.id),status:'Новая',note:'Создано из звонка',created:stamp}})}
 const phoneLink=x.kind==='Пропущенный'?await t.telephonyCall.findUnique({where:{call_id:i}}):null;
 if(phoneLink?.task_id!=null){task_id=phoneLink.task_id;}else if(x.next_action&&x.kind!=='Нецелевой'){task_id=(await t.task.create({data:{client_id:cid,owner_id:owner,title:x.next_action,due:x.next_due,status:'Открыта',created:stamp,updated:stamp}})).id;if(deal_id!==null)await t.dealTask.create({data:{deal_id,task_id}})}
 if(x.message&&x.kind!=='Нецелевой'&&x.kind!=='Пропущенный'){for(const channel of ['email','messenger'])await t.callDraft.upsert({where:{call_id_channel:{call_id:i,channel}},create:{call_id:i,channel,subject:channel==='email'?x.subject:'',body:x.message,created:stamp,updated:stamp},update:{subject:channel==='email'?x.subject:'',body:x.message,updated:stamp}})}
 const result=await t.pilotCallResult.create({data:{call_id:i,kind:x.kind,comment:x.comment,lead_id,deal_id,ticket_id,request_id,task_id,actor_id:r.actor.id,created:stamp}});await t.call.update({where:{id:i},data:{status:'Принят',revision:{increment:1},updated:stamp}});await audit(t,r,i,'apply');return result})}
}
