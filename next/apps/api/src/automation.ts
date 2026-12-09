import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,Post,Req,UseGuards} from '@nestjs/common';
import {AuthGuard,Request} from './auth';
import {Database} from './db';
import {Prisma} from '@prisma/client';
import {actionInput,dueSource,fingerprint} from '../../../packages/core/internal-actions';
import {applyTask,dueAction} from './internal-actions';
import {transport} from '../../../packages/core';
import {automationHints} from '../../../packages/core/automation';
@Controller('api/pilot/automation') @UseGuards(AuthGuard)
export class AutomationController{
 constructor(private db:Database){}
 @Get('preview') async preview(@Req() r:Request){
  const now=new Date(),day=now.toISOString().slice(0,10),scope=r.actor.role==='admin'?{}:{owner_id:r.actor.id},limit=50;
  const [tasks,deals,tickets]=await this.db.$transaction(async t=>Promise.all([
   t.task.findMany({where:{...scope,due:{lt:day,not:''},status:{notIn:['Выполнена','Отменена']}},select:{id:true,owner_id:true,title:true,due:true,status:true},orderBy:[{due:'asc'},{id:'asc'}],take:limit}),
   r.actor.role==='viewer'?Promise.resolve([]):t.deal.findMany({where:{...scope,next_due:{lte:day,not:''},stage:{notIn:['Успешна','Проиграна','Отложена']}},select:{id:true,client_id:true,owner_id:true,title:true,next_due:true,stage:true,next_action:true},orderBy:[{next_due:'asc'},{id:'asc'}],take:limit}),
   r.actor.role==='viewer'?Promise.resolve([]):t.serviceTicket.findMany({where:{...scope,first_due:{lt:now.toISOString(),not:''},first_response:'',priority:{in:['P1','P2']},status:{notIn:['Решена','Закрыта']}},select:{id:true,client_id:true,owner_id:true,title:true,first_due:true,status:true,priority:true,first_response:true},orderBy:[{first_due:'asc'},{id:'asc'}],take:limit})
  ]));
  const ds=deals.map(x=>({...x,due:x.next_due,status:x.stage})),ts=tickets.map(x=>({...x,due:x.first_due}));
  const actions=new Map([...ds.map(x=>dueSource('deal.followup',x,now)),...ts.map(x=>dueSource('service.response',x,now))].filter(x=>x!==null).map(x=>[x.kind+':'+x.source_id,fingerprint(x)]));
  return {mode:'preview',at:now.toISOString(),limit_per_rule:limit,items:automationHints(r.actor,{tasks,deals:ds,tickets:ts},now).map(x=>({...x,fingerprint:actions.get(x.key)??null}))};
 }
 @Post('apply') async apply(@Req() r:Request,@Body() raw:unknown){
  let input;try{input=actionInput(raw)}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}
  try{return transport(await this.db.$transaction(async t=>{const s=await dueAction(t,r,input.kind as 'deal.followup'|'service.response',input.source_id,new Date());if(!s)throw new ConflictException('Условие больше не выполнено');return applyTask(t,r,s,input.fingerprint)},{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034'].includes(e.code))throw new ConflictException('Конфликт транзакций; повторите запрос');throw e}
 }
 @Get('history') async history(@Req() r:Request){if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException();return transport(await this.db.internalAction.findMany({where:r.actor.role==='admin'?{}:{owner_id:r.actor.id},orderBy:{created_at:'desc'},take:50,select:{kind:true,source_id:true,task_id:true,created_at:true}}))}
}
