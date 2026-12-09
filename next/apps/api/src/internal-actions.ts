import {ConflictException,ForbiddenException,NotFoundException} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Request} from './auth';
import {ActionSource,actionAccess,actionDecision,actionKey,fingerprint,dueSource} from '../../../packages/core/internal-actions';
export async function dueAction(t:Prisma.TransactionClient,r:Request,kind:'deal.followup'|'service.response',i:bigint,now:Date){
 if(!['admin','manager'].includes(r.actor.role))throw new ForbiddenException();
 if(kind==='deal.followup'){const d=await t.deal.findUnique({where:{id:i}});if(!d||!actionAccess(r.actor,d.owner_id))throw new NotFoundException();return dueSource(kind,{...d,due:d.next_due,status:d.stage},now);}
 const a=await t.serviceTicket.findUnique({where:{id:i}});if(!a||!actionAccess(r.actor,a.owner_id))throw new NotFoundException();return dueSource(kind,{...a,due:a.first_due},now);
}
// Caller must use a SERIALIZABLE transaction. The unique key is the final duplicate guard.
export async function applyTask(t:Prisma.TransactionClient,r:Request,s:ActionSource,expected:string){
 if(!actionAccess(r.actor,s.owner_id))throw new ForbiddenException();
 const key=actionKey(s),old=await t.internalAction.findUnique({where:{key}}),decision=actionDecision(s,expected,old);
 if(decision==='stale'||decision==='conflict')throw new ConflictException('Источник или параметры изменились; обновите данные');
 const [owner,client]=await Promise.all([t.user.findUnique({where:{id:s.owner_id}}),t.client.findFirst({where:{id:s.client_id,merged_into:null}})]);
 if(!owner||owner.active!==1n||!['admin','manager'].includes(owner.role)||!client)throw new ConflictException('Ответственный или клиент недоступен');
 if(decision==='reuse'){const task=await t.task.findUnique({where:{id:old!.task_id}});if(!task||task.owner_id!==s.owner_id||task.client_id!==s.client_id)throw new ConflictException('Связь задачи нарушена');return{task_id:old!.task_id,reused:true};}
 const now=new Date().toISOString();
 const task=await t.task.create({data:{title:s.title,client_id:s.client_id,owner_id:s.owner_id,due:s.due,status:'Открыта',created:now,updated:now}});
 if(s.kind==='deal.followup')await t.dealTask.create({data:{deal_id:s.source_id,task_id:task.id}});
 await t.internalAction.create({data:{key,kind:s.kind,source_id:s.source_id,revision:s.revision,owner_id:s.owner_id,client_id:s.client_id,fingerprint:fingerprint(s),task_id:task.id,actor_id:r.actor.id}});
 await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'internal.task.'+s.kind,entity_id:task.id}});
 return{task_id:task.id,reused:false};
}
