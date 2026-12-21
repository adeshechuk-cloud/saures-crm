import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Post,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {createHash} from 'node:crypto';
import {id,obj,snapshotMatches,taskInput,transport} from '../../../packages/core';
import {Database} from './db';
import {AuthGuard,type Request} from './auth';
import {verifyWriteActor} from './domain-authority';

const conflict=()=>new ConflictException({statusCode:409,code:'TASK_ASSIGNMENT_CONFLICT',message:'Назначение невозможно. Обновите задачу и проверьте её связи, статус и ответственного.'});
const keyConflict=()=>new ConflictException({statusCode:409,code:'TASK_ASSIGNMENT_KEY_CONFLICT',message:'Ключ назначения уже связан с другим запросом. Новая задача не создана.'});
const invalidTarget=()=>new BadRequestException('Ответственный или связанный клиент недоступны для назначения.');
function admin(r:Request){if(r.actor.role!=='admin')throw new ForbiddenException()}
function validate<T>(fn:()=>T):T{try{return fn()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные назначения')}}
function canonicalId(v:unknown){if(typeof v!=='string'||!/^[1-9]\d{0,18}$/.test(v))throw Error('Некорректный идентификатор');return id(v)}
function exact(v:unknown,keys:readonly string[]){const x=obj(v,keys);if(Object.keys(x).length!==keys.length||keys.some(k=>!Object.prototype.hasOwnProperty.call(x,k)))throw Error('Требуются все поля назначения');return x}

// Used only as an additional AND predicate under the existing taskReadScope;
// no directory lookup or existence disclosure for an arbitrary owner filter.
export function taskOwnerPredicate(raw:unknown):Prisma.TaskWhereInput|undefined{return raw===undefined?undefined:{owner_id:validate(()=>canonicalId(raw))}}

function newAssignment(raw:unknown){
 const x=exact(raw,['request_id','owner_id','title','client_id','due','status']);
 if(typeof x.request_id!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(x.request_id))throw Error('Требуется корректный ключ назначения');
 const owner_id=canonicalId(x.owner_id);if(x.client_id!==null)canonicalId(x.client_id);
 const data={owner_id,...taskInput({title:x.title,client_id:x.client_id,due:x.due,status:x.status})};
 if(/[\uD800-\uDFFF]/u.test(data.title))throw Error('Некорректный текст задачи');
 return {request_id:x.request_id,data};
}
type AssignedData=ReturnType<typeof newAssignment>['data'];
type AssignmentReceipt={request_sha256:string;task_id:bigint;result_snapshot:unknown};
function assignmentHash(data:AssignedData){return createHash('sha256').update(JSON.stringify(['task-assigned-v1',String(data.owner_id),data.title,data.client_id===null?null:String(data.client_id),data.due,data.status]),'utf8').digest('hex')}
function assignmentAck(taskId:bigint,snapshot:unknown,data:AssignedData,requestId:string){
 // The result is a historical creation ACK, never a claim about a later task
 // state. Check even persisted snapshots before returning any of their fields.
 if(typeof taskId!=='bigint'||taskId<1n||!snapshot||typeof snapshot!=='object'||Array.isArray(snapshot))throw conflict();
 const s=snapshot as Record<string,unknown>,keys=['id','title','client_id','owner_id','due','status','created','updated','notes'];
 if(Object.keys(s).length!==keys.length||keys.some(k=>!Object.prototype.hasOwnProperty.call(s,k))||s.id!==String(taskId)||s.title!==data.title||s.client_id!==(data.client_id===null?null:String(data.client_id))||s.owner_id!==String(data.owner_id)||s.due!==data.due||s.status!==data.status||s.notes!==''||typeof s.created!=='string'||s.updated!==s.created||!/^[0-9]{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(s.created)||!Number.isFinite(Date.parse(s.created))||new Date(s.created).toISOString()!==s.created)throw conflict();
 return {id:s.id,title:s.title,client_id:s.client_id,owner_id:s.owner_id,due:s.due,status:s.status,created:s.created,updated:s.updated,notes:s.notes,request_id:requestId};
}
function original(v:unknown){if(typeof v!=='string'||v.length>100000||/[\u0000\uD800-\uDFFF]/u.test(v))throw Error('Некорректный снимок задачи');return v}
function reassignInput(raw:unknown){
 const x=exact(raw,['owner_id','expected']),s=exact(x.expected,['id','title','client_id','owner_id','due','status','created','updated','notes']);
 const expected={id:canonicalId(s.id),title:original(s.title),client_id:s.client_id===null?null:canonicalId(s.client_id),owner_id:canonicalId(s.owner_id),due:original(s.due),status:original(s.status),created:original(s.created),updated:original(s.updated),notes:original(s.notes)};
 return {owner_id:canonicalId(x.owner_id),expected};
}

async function lockEligibleTarget(tx:Prisma.TransactionClient,owner:bigint,client:bigint|null){
 // Eligibility must survive until commit, including concurrent role changes,
 // deactivation, client owner changes or merge. Lock actual persisted rows.
 const target=await tx.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.users WHERE id=${owner} AND role='manager' AND active=1 FOR SHARE`;
 if(target.length!==1)throw invalidTarget();
 if(client!==null){const clients=await tx.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.clients WHERE id=${client} AND owner_id=${owner} AND merged_into IS NULL FOR SHARE`;if(clients.length!==1)throw invalidTarget()}
}

async function standalone(tx:Prisma.TransactionClient,task:bigint){
 // All seven actual business FK references to tasks in the pilot schema.
 // The immutable assignment creation receipt is historical, not a business
 // attachment: reassignment does not alter its original ACK or relation.
 // This runs AFTER FOR UPDATE on the task row, at ReadCommitted: an FK
 // insert already holding a key-share lock must finish before our check, and
 // another insert cannot acquire that key-share lock until we commit.
 const links=await tx.$queryRaw<{linked:boolean}[]>`
  SELECT EXISTS(SELECT 1 FROM saures_pilot.deal_tasks WHERE task_id=${task})
   OR EXISTS(SELECT 1 FROM saures_pilot.pilot_call_results WHERE task_id=${task})
   OR EXISTS(SELECT 1 FROM saures_pilot.pilot_bitrix_order_snapshots WHERE task_id=${task})
   OR EXISTS(SELECT 1 FROM saures_pilot.pilot_telephony_calls WHERE task_id=${task})
   OR EXISTS(SELECT 1 FROM saures_pilot.pilot_mail_messages WHERE task_id=${task})
   OR EXISTS(SELECT 1 FROM saures_pilot.pilot_messenger_messages WHERE task_id=${task})
   OR EXISTS(SELECT 1 FROM saures_pilot.pilot_internal_actions WHERE task_id=${task}) AS linked`;
 if(links.length!==1||links[0].linked!==false)throw conflict();
}

@Controller('api/pilot/tasks') @UseGuards(AuthGuard)
export class TaskAssignmentController{
 constructor(private readonly db:Database){}
 private async command<T>(fn:(tx:Prisma.TransactionClient)=>Promise<T>){
  try{return await this.db.$transaction(fn,{isolationLevel:Prisma.TransactionIsolationLevel.ReadCommitted})}
  catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(e.code==='P2034'||e.code==='P2003'||(e.code==='P2010'&&['40001','40P01','55P03'].includes(String(e.meta?.code)))))throw conflict();throw e}
 }
 @Get('assignees') async assignees(@Req() r:Request){admin(r);return transport(await this.db.user.findMany({where:{role:'manager',active:1n},select:{id:true,name:true},orderBy:[{name:'asc'},{id:'asc'}]}))}
 @Post('assigned') async createAssigned(@Req() r:Request,@Body() raw:unknown){
  admin(r);const {request_id,data}=validate(()=>newAssignment(raw)),hash=assignmentHash(data);
  return transport(await this.command(async tx=>{
   // verifyWriteActor locks this actor's actual users row FOR UPDATE and
   // rechecks the session/current role. Thus concurrent same-actor requests
   // read receipts serially using a fresh ReadCommitted snapshot after lock.
   await verifyWriteActor(tx,r);
   const receipts=await tx.$queryRaw<AssignmentReceipt[]>`SELECT request_sha256,task_id,result_snapshot FROM saures_pilot.pilot_task_assignment_requests WHERE actor_id=${r.actor.id} AND request_id=${request_id}`;
   if(receipts.length>1)throw conflict();
   if(receipts.length===1){const receipt=receipts[0];if(receipt.request_sha256!==hash)throw keyConflict();return assignmentAck(receipt.task_id,receipt.result_snapshot,data,request_id)}
   // Eligibility applies to the actual new write, not to an authorized replay
   // of a previously committed creation ACK after target/client changes.
   await lockEligibleTarget(tx,data.owner_id,data.client_id);
   const now=new Date().toISOString(),task=await tx.task.create({data:{...data,created:now,updated:now,notes:''}});
   const snapshot=transport(task),ack=assignmentAck(task.id,snapshot,data,request_id);
   const recorded=await tx.$executeRaw`INSERT INTO saures_pilot.pilot_task_assignment_requests(actor_id,request_id,request_sha256,task_id,result_snapshot) VALUES(${r.actor.id},${request_id},${hash},${task.id},${JSON.stringify(snapshot)}::jsonb) ON CONFLICT (actor_id,request_id) DO NOTHING`;
   if(recorded!==1)throw keyConflict(); // rollback new Task; never overwrite receipt
   await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'task.assign.create',entity_id:task.id}});
   return ack;
  }));
 }
 @Post(':id/assign') async reassign(@Req() r:Request,@Param('id') rawId:string,@Body() raw:unknown){
  admin(r);const taskId=validate(()=>canonicalId(rawId)),{owner_id,expected}=validate(()=>reassignInput(raw));
  return transport(await this.command(async tx=>{
   await verifyWriteActor(tx,r);
   const lock=await tx.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.tasks WHERE id=${taskId} FOR UPDATE`;
   if(lock.length!==1)throw new NotFoundException();
   const old=await tx.task.findUnique({where:{id:taskId}});
   if(!old||expected.id!==taskId||!snapshotMatches(old,expected)||old.status!=='Открыта'||old.owner_id===owner_id)throw conflict();
   await standalone(tx,taskId);await lockEligibleTarget(tx,owner_id,old.client_id);
   const changed=await tx.task.updateMany({where:expected,data:{owner_id,updated:new Date().toISOString()}});
   if(changed.count!==1)throw conflict();
   await tx.pilotAudit.create({data:{actor_id:r.actor.id,action:'task.reassign',entity_id:taskId}});
   return tx.task.findUniqueOrThrow({where:{id:taskId}});
  }));
 }
}
