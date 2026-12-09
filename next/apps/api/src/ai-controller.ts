import {aiTaskInput,fingerprint,ActionSource} from '../../../packages/core/internal-actions';
import {queryTokens,knowledgeEvidence} from '../../../packages/core/knowledge-search';
import {applyTask} from './internal-actions';
import {localCandidate,ollamaModel} from "../../../packages/core/ollama";
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database} from './db';
import {AuthGuard,Request} from './auth';
import {id,transport} from '../../../packages/core';
import {aiScope,Channel,sourceInput,sourceHash,ruleCandidate,validateCandidate,reviewInput,reviewDecision} from '../../../packages/core/ai';
function val<T>(f:()=>T):T{try{return f()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
let localBusy=false;
function staff(r:Request){if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException()}
async function source(t:Prisma.TransactionClient,r:Request,channel:Channel,i:bigint){
 let row:{owner_id:bigint;client_id:bigint|null;text:string;context:string;outcome:string}|null=null;
 if(channel==='call'){const a=await t.call.findUnique({where:{id:i}});if(a)row={owner_id:a.owner_id,client_id:a.client_id,text:a.outcome==='missed'?'Пропущенный звонок':a.transcript,context:String(a.revision)+':'+a.outcome,outcome:a.outcome};}
 if(channel==='mail'){const a=await t.mailMessage.findUnique({where:{id:i}});if(a)row={owner_id:a.owner_id,client_id:a.client_id,text:a.subject+'\n'+a.body,context:a.payload_hash,outcome:'answered'};}
 if(channel==='messenger'){const a=await t.messengerMessage.findUnique({where:{id:i}});if(a)row={owner_id:a.owner_id,client_id:a.client_id,text:a.body,context:a.payload_hash,outcome:'answered'};}
 if(!row||!aiScope(r.actor,row.owner_id))throw new NotFoundException();return {...row,hash:sourceHash(row.text,JSON.stringify([row.context,String(row.owner_id),String(row.client_id)]))};
}
async function tx<T>(db:Database,f:(t:Prisma.TransactionClient)=>Promise<T>){try{return transport(await db.$transaction(f,{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034'].includes(e.code))throw new ConflictException('Конфликт данных, повторите запрос');throw e}}
@Controller('api/pilot/ai') @UseGuards(AuthGuard)
export class AiController{
 constructor(private db:Database){}
 @Get('knowledge') async knowledge(@Req() r:Request,@Query('q') raw:string){staff(r);const tokens=val(()=>queryTokens(raw));const docs=await this.db.serviceKnowledge.findMany({where:{published:1n,OR:tokens.flatMap(q=>[{title:{contains:q,mode:'insensitive' as const}},{category:{contains:q,mode:'insensitive' as const}},{body:{contains:q,mode:'insensitive' as const}}])},select:{id:true,title:true,category:true,body:true,published:true,updated:true},orderBy:{id:'desc'},take:201});return{mode:'lexical',limited:docs.length>200,items:knowledgeEvidence(docs.slice(0,200),tokens)};}
 @Get('reviews') async list(@Req() r:Request){staff(r);return transport(await this.db.aiReview.findMany({where:r.actor.role==='admin'?{}:{owner_id:r.actor.id},orderBy:{id:'desc'},take:50,select:{id:true,channel:true,source_id:true,status:true,engine:true,created_at:true}}))}
 @Get('reviews/:id') async detail(@Req() r:Request,@Param('id') raw:string){staff(r);const i=val(()=>id(raw));const row=await this.db.aiReview.findUnique({where:{id:i}});if(!row||!aiScope(r.actor,row.owner_id))throw new NotFoundException();const s=await source(this.db,r,row.channel as Channel,row.source_id);return transport({...row,candidate:JSON.parse(row.candidate),source_text:s.text,stale:s.hash!==row.source_hash})}
 @Post('reviews') async create(@Req() r:Request,@Body() body:unknown){staff(r);const x=val(()=>sourceInput(body));return tx(this.db,async t=>{const s=await source(t,r,x.channel,x.source_id);const engine=x.candidate===undefined?'rules':'manual_import';const c=val(()=>x.candidate===undefined?ruleCandidate(s.text,s.outcome,new Date().toISOString().slice(0,10)):validateCandidate(s.text,x.candidate));const candidate=JSON.stringify(c),candidate_hash=sourceHash(candidate,engine);const key={channel:x.channel,source_id:x.source_id,source_hash:s.hash,candidate_hash,engine};const old=await t.aiReview.findFirst({where:key});if(old)return old;const row=await t.aiReview.create({data:{...key,owner_id:s.owner_id,candidate,actor_id:r.actor.id}});await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'ai.review.create',entity_id:row.id}});return row;});}
 @Post('reviews/local') async local(@Req() r:Request,@Body() body:unknown){
  staff(r);if(process.env.SAURES_OLLAMA_ENABLED!=='1')throw new ForbiddenException('Локальная модель отключена');const model=val(()=>ollamaModel(process.env.SAURES_OLLAMA_MODEL)),x=val(()=>sourceInput(body));if(x.candidate!==undefined)throw new BadRequestException('Модель формирует предложение самостоятельно');if(localBusy)throw new ConflictException('Локальная модель занята');localBusy=true;
  try{const before=await source(this.db,r,x.channel,x.source_id);let c;try{c=await localCandidate(before.text,model)}catch{throw new BadRequestException('Локальная модель не ответила или не прошла проверку цитат')}
   return await tx(this.db,async t=>{const s=await source(t,r,x.channel,x.source_id);if(s.hash!==before.hash||s.owner_id!==before.owner_id)throw new ConflictException('Источник изменился');const engine='ollama_local',candidate=JSON.stringify(c),candidate_hash=sourceHash(candidate,engine+':'+model),key={channel:x.channel,source_id:x.source_id,source_hash:s.hash,candidate_hash,engine};const old=await t.aiReview.findFirst({where:key});if(old)return old;const row=await t.aiReview.create({data:{...key,owner_id:s.owner_id,candidate,actor_id:r.actor.id}});await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'ai.review.local',entity_id:row.id}});return row;});
  }finally{localBusy=false}
 }
 @Post('reviews/:id/decision') async decide(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){staff(r);const i=val(()=>id(raw)),x=val(()=>reviewInput(body));return tx(this.db,async t=>{const row=await t.aiReview.findUnique({where:{id:i}});if(!row||!aiScope(r.actor,row.owner_id))throw new NotFoundException();const s=await source(t,r,row.channel as Channel,row.source_id);const decision=reviewDecision(row,x,s.hash);if(decision==='duplicate')return row;if(decision!=='apply')throw new ConflictException('Источник или решение изменились');const saved=await t.aiReview.update({where:{id:i},data:{status:x.decision,reviewer_id:r.actor.id,reviewed_at:new Date()}});await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'ai.review.'+x.decision,entity_id:i}});return saved;});}
 @Post('reviews/:id/task') async task(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r);const i=val(()=>id(raw)),x=val(()=>aiTaskInput(body));return tx(this.db,async t=>{
   const row=await t.aiReview.findUnique({where:{id:i}});if(!row||!aiScope(r.actor,row.owner_id))throw new NotFoundException();
   const s=await source(t,r,row.channel as Channel,row.source_id);
   if(row.status!=='approved'||row.source_hash!==x.source_hash||s.hash!==row.source_hash||s.owner_id!==row.owner_id||s.client_id===null)throw new ConflictException('Требуется подтверждённый актуальный анализ и связанный клиент');
   const action:ActionSource={kind:('ai.'+row.channel) as ActionSource['kind'],source_id:row.source_id,owner_id:s.owner_id,client_id:s.client_id,revision:s.hash,title:x.title,due:x.due};
   return applyTask(t,r,action,fingerprint(action));
  });
 }
}
