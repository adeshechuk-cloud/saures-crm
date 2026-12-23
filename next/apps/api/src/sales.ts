import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Patch,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma,type Lead,type Deal} from '@prisma/client';
import {pageNumber} from '../../../packages/contracts';
import {allowed,id,obj,txt,choice,pipelines,stages,leadInput,leadEditInput,leadExpectedInput,dealInput,dealExpectedInput,quoteInput,discountLine,quoteStatus,totalPrice,terminal,transport,ownedObjectScope} from '../../../packages/core';
import {Database} from './db';
import {searchQuery} from './search-query';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {editSnapshot,editConflict,editSerializationConflict,EditConflictCode} from './edit-snapshot';
import {activePipelineStage,legacyPipelineStage,recordPipelineStage,recordPipelineHistory,conversionHistoryMatches,pipelineConflict,pipelineEntity,pipelineKey,pipelineTerminal,type PipelineEntity,type PipelineStage} from './pipelines';
import {applyRequiredCustomFields,extractCustomFields,hasCustomFieldPatches,lockCustomFieldEntities} from './custom-fields';
import {assertManagedDealAmount} from './deal-items';
const now=()=>new Date().toISOString();
const today=()=>now().slice(0,10);
function val<T>(f:()=>T):T{try{return f()}catch(e){throw new BadRequestException(e instanceof Error?e.message:'Некорректные данные')}}
function pipelineFilter(raw:unknown){return raw===undefined?undefined:val(()=>choice(raw,pipelines))}
const leadStatuses=['Новый','Квалифицирован','Конвертирован','Отклонён'];
function searchFilter(raw:unknown){return val(()=>searchQuery(raw,100,2000))}
function searchId(q:string){return /^[1-9][0-9]{0,17}$/.test(q)?BigInt(q):null}
function conversionConflict(){return new ConflictException({statusCode:409,code:'LEAD_CONVERSION_CONFLICT',message:'Состояние конвертации изменилось. Обновите карточку лида.'})}
function stagedObject(v:unknown){if(!v||typeof v!=='object'||Array.isArray(v))throw Error('Некорректные данные');const {pipeline_stage_id,...base}=v as Record<string,unknown>;return {base,stageId:Object.hasOwn(v,'pipeline_stage_id')?id(pipeline_stage_id):undefined}}
function leadDraft(v:unknown,edit:true):{data:ReturnType<typeof leadEditInput>;stageId?:bigint};
function leadDraft(v:unknown,edit?:false):{data:ReturnType<typeof leadInput>;stageId?:bigint};
function leadDraft(v:unknown,edit=false):{data:ReturnType<typeof leadInput>|ReturnType<typeof leadEditInput>;stageId?:bigint}{const {base,stageId}=stagedObject(v);const data=edit?leadEditInput(stageId===undefined?base:{...base,pipeline:'B2B'}):leadInput(stageId===undefined?base:{...base,pipeline:'B2B'});return {data:{...data,pipeline:stageId===undefined?data.pipeline:pipelineKey(base.pipeline)},stageId}}
function dealDraft(v:unknown){const {base,stageId}=stagedObject(v),data=dealInput(stageId===undefined?base:{...base,pipeline:'B2B'});return {data:{...data,pipeline:stageId===undefined?data.pipeline:pipelineKey(base.pipeline)},stageId}}
function leadSnapshot(v:unknown){const {base,stageId}=stagedObject(v);return {...leadExpectedInput(base),...(stageId===undefined?{}:{pipeline_stage_id:stageId})}}
function dealSnapshot(v:unknown){const {base,stageId}=stagedObject(v);return {...dealExpectedInput(base),...(stageId===undefined?{}:{pipeline_stage_id:stageId})}}
async function targetStage(t:Prisma.TransactionClient,e:PipelineEntity,key:string,semantic:string,requested?:bigint){const s=requested===undefined?await legacyPipelineStage(t,e,key,semantic):await activePipelineStage(t,e,requested);if(s.pipeline_key!==key||s.semantic!==semantic)throw pipelineConflict();return s}
function bindingMatches(s:PipelineStage,key:string,semantic:string){return s.pipeline_key===key&&s.semantic===semantic}
async function editTarget(t:Prisma.TransactionClient,e:PipelineEntity,b:PipelineStage,key:string,semantic:string,requested:bigint|undefined,expected:bigint|undefined){
 if(requested!==undefined&&expected===undefined)throw pipelineConflict();
 if(requested===b.id||requested===undefined&&bindingMatches(b,key,semantic)){if(!bindingMatches(b,key,semantic))throw pipelineConflict();return b}
 if(requested===undefined&&!b.legacy)throw pipelineConflict();
 return targetStage(t,e,key,semantic,requested);
}
async function insertLead(t:Prisma.TransactionClient,data:ReturnType<typeof leadInput>,owner:bigint,s:PipelineStage,explicit:boolean){const stamp=now();if(!explicit)return {...await t.lead.create({data:{...data,owner_id:owner,status:s.semantic,reason:'',created:stamp,updated:stamp}}),pipeline_stage_id:s.id};const [l]=await t.$queryRaw<(Lead&{pipeline_stage_id:bigint})[]>`INSERT INTO saures_pilot.leads(client_id,owner_id,title,pipeline,source,need,status,reason,created,updated,pipeline_stage_id) VALUES (${data.client_id},${owner},${data.title},${data.pipeline},${data.source},${data.need},${s.semantic},'',${stamp},${stamp},${s.id}) RETURNING *`;if(!l)throw pipelineConflict();return l}
async function insertDeal(t:Prisma.TransactionClient,data:ReturnType<typeof dealInput>,cid:bigint,owner:bigint,leadId:bigint|null,s:PipelineStage,explicit:boolean){const stamp=now();if(!explicit)return {...await t.deal.create({data:{...data,client_id:cid,owner_id:owner,...(leadId===null?{}:{lead_id:leadId}),created:stamp,updated:stamp}}),pipeline_stage_id:s.id};const [d]=await t.$queryRaw<(Deal&{pipeline_stage_id:bigint})[]>`INSERT INTO saures_pilot.deals(client_id,owner_id,lead_id,title,pipeline,stage,need,amount,probability,next_action,next_due,reason,created,updated,pipeline_stage_id) VALUES (${cid},${owner},${leadId},${data.title},${data.pipeline},${data.stage},${data.need},${data.amount},${data.probability},${data.next_action},${data.next_due},${data.reason},${stamp},${stamp},${s.id}) RETURNING *`;if(!d)throw pipelineConflict();return d}
function write(r:Request){if(!allowed(r.actor.role,'write'))throw new ForbiddenException()}
function open(stage:string){if(terminal(stage))throw new ConflictException('Сделка закрыта')}
async function audit(tx:Prisma.TransactionClient,r:Request,action:string,entity_id:bigint){await tx.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id}})}
async function client(tx:Prisma.TransactionClient,r:Request,cid:bigint){const c=await tx.client.findFirst({where:{id:cid,merged_into:null,...ownedObjectScope(r.actor)}});if(!c)throw new BadRequestException('Клиент не найден');return c}
async function deal(tx:Prisma.TransactionClient,r:Request,did:bigint){const d=await tx.deal.findFirst({where:{id:did,...ownedObjectScope(r.actor)}});if(!d)throw new NotFoundException();return d}
async function nextTask(tx:Prisma.TransactionClient,r:Request,d:Awaited<ReturnType<typeof deal>>){if(terminal(d.stage))return;const links=await tx.dealTask.findMany({where:{deal_id:d.id},select:{task_id:true}});const t=await tx.task.findFirst({where:{id:{in:links.map(x=>x.task_id)},title:d.next_action,due:d.next_due,owner_id:d.owner_id,status:{in:['Открыта','В работе']}}});if(t)return;const task=await tx.task.create({data:{title:d.next_action,client_id:d.client_id,owner_id:d.owner_id,due:d.next_due,status:'Открыта',created:now(),updated:now()}});await tx.dealTask.create({data:{deal_id:d.id,task_id:task.id}});await audit(tx,r,'sales.task.create',task.id)}
@Controller('api/pilot/sales') @UseGuards(AuthGuard)
export class SalesController {
 constructor(private db:Database){}
 private page(p:unknown){return val(()=>({skip:(pageNumber(p,1,100000)-1)*50,take:50}))}
 private async transaction<T>(r:Request,fn:(tx:Prisma.TransactionClient)=>Promise<T>,editCode?:EditConflictCode,onConflict?:()=>ConflictException){try{return transport(await this.db.$transaction(async tx=>{await verifyWriteActor(tx,r);return fn(tx)},{isolationLevel:Prisma.TransactionIsolationLevel.Serializable}))}catch(e){if(editCode)editSerializationConflict(e,editCode);if(e instanceof Prisma.PrismaClientKnownRequestError&&e.code==='P2010'&&['23514','23503','23505','40001','40P01','P0001'].includes(String(e.meta?.code)))throw onConflict?onConflict():pipelineConflict();if(e instanceof Prisma.PrismaClientKnownRequestError&&['P2002','P2034','P2003'].includes(e.code))throw onConflict?onConflict():new ConflictException('Конфликт данных. Повторите после обновления.');throw e}}
 @Get('summary') async summary(@Req() r:Request){const scope=ownedObjectScope(r.actor);const data=await this.db.$queryRaw<{count:bigint;amount:bigint;weighted:bigint}[]>`SELECT count(*)::bigint AS count,coalesce(sum(amount),0)::bigint AS amount,coalesce(sum(floor((amount::numeric*probability+50)/100)),0)::bigint AS weighted FROM saures_pilot.deals WHERE stage NOT IN ('Успешна','Проиграна') AND (${r.actor.role==='admin'} OR owner_id=${scope.owner_id ?? null})`;return transport(data[0])}
 @Get('leads') async leads(@Req() r:Request,@Query('page') p?:string,@Query('pipeline') rawPipeline?:string,@Query('q') raw?:string,@Query('status') rawStatus?:string){
  const pipeline=pipelineFilter(rawPipeline),q=searchFilter(raw),status=rawStatus===undefined?undefined:val(()=>choice(rawStatus,leadStatuses));
  const {skip,take}=this.page(p),scope=ownedObjectScope(r.actor);
  return transport(await this.db.$queryRaw`
   SELECT l.*,c.name AS client_name,c.kind AS client_kind FROM saures_pilot.leads l
   LEFT JOIN saures_pilot.clients c ON c.id=l.client_id AND c.merged_into IS NULL
    AND (${scope.owner_id===undefined} OR c.owner_id=${scope.owner_id??null})
   WHERE (${scope.owner_id===undefined} OR l.owner_id=${scope.owner_id??null})
    AND (${pipeline===undefined} OR l.pipeline=${pipeline??null})
    AND (${status===undefined} OR l.status=${status??null})
    AND (${q===''} OR l.id=${searchId(q)} OR strpos(lower(l.title),lower(${q}))>0
      OR strpos(lower(l.pipeline),lower(${q}))>0 OR strpos(lower(l.status),lower(${q}))>0 OR strpos(lower(l.source),lower(${q}))>0
      OR strpos(lower(c.name),lower(${q}))>0)
   ORDER BY l.id DESC OFFSET ${skip} LIMIT ${take}`);
 }
 @Get('leads/:id') async leadDetail(@Req() r:Request,@Param('id') raw:string){
  const lid=val(()=>id(raw)),scope=ownedObjectScope(r.actor);
  return transport(await this.db.$transaction(async tx=>{
   const lead=await tx.lead.findFirst({where:{id:lid,...scope}});if(!lead)throw new NotFoundException();
   const linked=await tx.deal.findFirst({where:{lead_id:lid,client_id:lead.client_id,owner_id:lead.owner_id,...scope},select:{id:true}});
   const cp=await tx.client.findFirst({where:{id:lead.client_id,merged_into:null,...scope},select:{name:true,kind:true}});
   const binding=await recordPipelineStage(tx,'lead',lead.id);return {...lead,pipeline_stage_id:binding.id,converted_deal_id:linked?.id??null,client_name:cp?.name??null,client_kind:cp?.kind??null};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Get('deals') async deals(@Req() r:Request,@Query('page') p?:string,@Query('q') raw?:string,@Query('pipeline') rawPipeline?:string,@Query('stage') rawStage?:string){
  const q=searchFilter(raw),stage=rawStage===undefined?undefined:val(()=>choice(rawStage,stages));
  const pipeline=pipelineFilter(rawPipeline);
  const {skip,take}=this.page(p);
  const scope=ownedObjectScope(r.actor);
  return transport(await this.db.$queryRaw`
   SELECT d.*,c.name AS client_name,c.kind AS client_kind FROM saures_pilot.deals d
   LEFT JOIN saures_pilot.clients c ON c.id=d.client_id AND c.merged_into IS NULL
    AND (${scope.owner_id===undefined} OR c.owner_id=${scope.owner_id??null})
   WHERE (${scope.owner_id===undefined} OR d.owner_id=${scope.owner_id??null})
    AND (${pipeline===undefined} OR d.pipeline=${pipeline??null})
    AND (${stage===undefined} OR d.stage=${stage??null})
    AND (${q===''} OR d.id=${searchId(q)} OR strpos(lower(d.title),lower(${q}))>0
      OR strpos(lower(d.pipeline),lower(${q}))>0 OR strpos(lower(d.stage),lower(${q}))>0
      OR strpos(lower(c.name),lower(${q}))>0)
   ORDER BY d.id DESC OFFSET ${skip} LIMIT ${take}`);
 }
 @Get('deals/:id') async detail(@Req() r:Request,@Param('id') raw:string){
  const did=val(()=>id(raw));
  const scope=ownedObjectScope(r.actor);
  return transport(await this.db.$transaction(async tx=>{
   const d=await deal(tx,r,did);
   const [quotes,links,drafts]=await Promise.all([
    tx.quote.findMany({where:{deal_id:d.id},orderBy:{version:'desc'},take:50}),
    tx.dealTask.findMany({where:{deal_id:d.id},take:50,orderBy:{task_id:'desc'}}),
    tx.salesDraft.findMany({where:{deal_id:d.id,...scope},orderBy:{id:'desc'},take:50}),
   ]);
   const tasks=await tx.task.findMany({where:{id:{in:links.map(x=>x.task_id)},...scope}});
   const cp=await tx.client.findFirst({where:{id:d.client_id,merged_into:null,...scope},select:{name:true,kind:true}});
   const binding=await recordPipelineStage(tx,'deal',d.id);return {deal:{...d,pipeline_stage_id:binding.id,client_name:cp?.name??null,client_kind:cp?.kind??null},quotes,drafts,tasks,limit:50};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Get('quotes/:id') async quote(@Req() r:Request,@Param('id') raw:string){
  const qid=val(()=>id(raw));
  return transport(await this.db.$transaction(async tx=>{
   const quote=await tx.quote.findUnique({where:{id:qid}});
   if(!quote)throw new NotFoundException();
   await deal(tx,r,quote.deal_id);
   const items=await tx.quoteItem.findMany({where:{quote_id:quote.id},orderBy:{id:'asc'}});
   return {quote,items};
  },{isolationLevel:Prisma.TransactionIsolationLevel.RepeatableRead}));
 }
 @Post('leads') async createLead(@Req() r:Request,@Body() body:unknown){write(r);const fields=extractCustomFields(body),{data:input,stageId}=val(()=>leadDraft(fields.body));return this.transaction(r,async tx=>{await lockCustomFieldEntities(tx,'lead');await client(tx,r,input.client_id);const s=stageId===undefined?await legacyPipelineStage(tx,'lead',input.pipeline,'Новый'):await activePipelineStage(tx,'lead',stageId);if(s.pipeline_key!==input.pipeline||pipelineTerminal('lead',s.semantic))throw pipelineConflict();const l=await insertLead(tx,input,r.actor.id,s,stageId!==undefined);await applyRequiredCustomFields(tx,r,'lead',l.id,fields.fields);await recordPipelineHistory(tx,r,'lead',l.id,null,s.id,'create');await audit(tx,r,'lead.create',l.id);return l})}
 @Patch('leads/:id') async editLead(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  write(r);const lid=val(()=>id(raw));
  return this.transaction(r,async tx=>{
   await lockCustomFieldEntities(tx,'lead');
   const where={id:lid,...ownedObjectScope(r.actor)};
   const old=await tx.lead.findFirst({where});
   if(!old)throw new NotFoundException();
   const binding=await recordPipelineStage(tx,'lead',lid);
   const fields=extractCustomFields(body),{expected,data:input}=editSnapshot(fields.body,{...old,pipeline_stage_id:binding.id},leadSnapshot,v=>leadDraft(v,true),'LEAD_EDIT_CONFLICT');const {pipeline_stage_id:expectedStage,...oldSnapshot}=expected;const {data,stageId}=input;
   if(!['Новый','Квалифицирован'].includes(old.status))throw new ConflictException('Лид закрыт');
   const s=await editTarget(tx,'lead',binding,data.pipeline,old.status,stageId,expectedStage);
   await applyRequiredCustomFields(tx,r,'lead',lid,fields.fields);
   if(s.id===binding.id||stageId===undefined){if((await tx.lead.updateMany({where:{...oldSnapshot,...where},data:{...data,updated:now()}})).count!==1)throw editConflict('LEAD_EDIT_CONFLICT')}
   else if(await tx.$executeRaw`UPDATE saures_pilot.leads SET title=${data.title},pipeline=${data.pipeline},source=${data.source},need=${data.need},updated=${now()},pipeline_stage_id=${s.id} WHERE id=${lid} AND pipeline_stage_id=${binding.id} AND owner_id=${old.owner_id} AND status=${old.status}`!==1)throw editConflict('LEAD_EDIT_CONFLICT');
   await recordPipelineHistory(tx,r,'lead',lid,binding.id,s.id,'move');
   await audit(tx,r,'lead.update',lid);
   return {...await tx.lead.findUniqueOrThrow({where:{id:lid}}),pipeline_stage_id:s.id};
  },'LEAD_EDIT_CONFLICT');
 }
 @Post('leads/:id/status') async leadStatus(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  write(r);const lid=val(()=>id(raw)),fields=extractCustomFields(body);const input=val(()=>{const x=obj(fields.body,['status','reason']);const status=choice(x.status,['Квалифицирован','Отклонён']),reason=txt(x.reason,1000,false);if(status==='Отклонён'&&!reason)throw Error('Укажите причину');return{status,reason}});
  return this.transaction(r,async tx=>{
   await lockCustomFieldEntities(tx,'lead');
   const where={id:lid,...ownedObjectScope(r.actor)},l=await tx.lead.findFirst({where});if(!l)throw new NotFoundException();
   if(!['Новый','Квалифицирован'].includes(l.status))throw new ConflictException('Лид закрыт');
   if(await tx.deal.findUnique({where:{lead_id:lid}}))throw conversionConflict();
   const binding=await recordPipelineStage(tx,'lead',lid);
   await applyRequiredCustomFields(tx,r,'lead',lid,fields.fields);
   if(l.status===input.status&&l.reason===input.reason)return {...l,pipeline_stage_id:binding.id};
   if(!binding.legacy&&l.status!==input.status)throw pipelineConflict();
   const s=l.status===input.status?binding:await legacyPipelineStage(tx,'lead',l.pipeline,input.status);
   const changed=await tx.lead.updateMany({where:{...where,owner_id:l.owner_id,client_id:l.client_id,status:l.status,reason:l.reason},data:{...input,updated:now()}});
   if(changed.count!==1)throw conversionConflict();await recordPipelineHistory(tx,r,'lead',lid,binding.id,s.id,'move');await audit(tx,r,'lead.status',lid);return {...await tx.lead.findUniqueOrThrow({where:{id:lid}}),pipeline_stage_id:s.id};
  },undefined,conversionConflict);
 }
 @Post('leads/:id/convert') async convert(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  write(r);const lid=val(()=>id(raw)),leadFields=extractCustomFields(body,'lead_custom_fields'),dealFields=extractCustomFields(leadFields.body,'deal_custom_fields'),parsed=val(()=>{if(!dealFields.body||typeof dealFields.body!=='object'||Array.isArray(dealFields.body))throw Error('Некорректные данные');const {expected_lead_stage_id,lead_terminal_stage_id,...base}=dealFields.body as Record<string,unknown>;const expected=expected_lead_stage_id===undefined?undefined:id(expected_lead_stage_id),leadTerminal=lead_terminal_stage_id===undefined?undefined:id(lead_terminal_stage_id);if((expected===undefined)!==(leadTerminal===undefined))throw Error('Требуются обе стадии лида');return {...dealDraft(base),expected,leadTerminal}});const {data,stageId,expected,leadTerminal}=parsed;if(terminal(data.stage))throw new BadRequestException('Новая сделка должна быть открытой');
  return this.transaction(r,async tx=>{
   await lockCustomFieldEntities(tx,'lead','deal');
   const where={id:lid,...ownedObjectScope(r.actor)},l=await tx.lead.findFirst({where});if(!l)throw new NotFoundException();
   const previous=await tx.deal.findUnique({where:{lead_id:lid}});
   if(previous){
    if(hasCustomFieldPatches(leadFields.fields)||hasCustomFieldPatches(dealFields.fields))throw conversionConflict();
    // No original request receipt exists in the schema. Only an exact current
    // materialized match is an unambiguous replay; edited or divergent intents
    // require refresh rather than silently confirming a different deal.
    if(l.status!=='Конвертирован'||previous.lead_id!==l.id||previous.client_id!==l.client_id||previous.owner_id!==l.owner_id||Object.entries(data).some(([key,value])=>previous[key as keyof typeof data]!==value))throw conversionConflict();
    const lb=await recordPipelineStage(tx,'lead',lid),db=await recordPipelineStage(tx,'deal',previous.id);
    if((stageId!==undefined?db.id!==stageId:!db.legacy)||(leadTerminal!==undefined?(lb.id!==leadTerminal||!await conversionHistoryMatches(tx,lid,expected!,leadTerminal)):!lb.legacy))throw conversionConflict();
    if(!await tx.client.findFirst({where:{id:l.client_id,merged_into:null,...ownedObjectScope(r.actor)}}))throw conversionConflict();return {...previous,pipeline_stage_id:db.id};
   }
   if(!['Новый','Квалифицирован'].includes(l.status))throw conversionConflict();
   await client(tx,r,l.client_id);
   const before=await recordPipelineStage(tx,'lead',lid);if(expected===undefined?!before.legacy:expected!==before.id)throw conversionConflict();
   const ds=await targetStage(tx,'deal',data.pipeline,data.stage,stageId),ls=await targetStage(tx,'lead',l.pipeline,'Конвертирован',leadTerminal);
   await applyRequiredCustomFields(tx,r,'lead',lid,leadFields.fields);
   if(leadTerminal===undefined){if((await tx.lead.updateMany({where:{...where,owner_id:l.owner_id,client_id:l.client_id,status:l.status,reason:l.reason},data:{status:'Конвертирован',updated:now()}})).count!==1)throw conversionConflict()}
   else if(await tx.$executeRaw`UPDATE saures_pilot.leads SET status='Конвертирован',pipeline_stage_id=${ls.id},updated=${now()} WHERE id=${lid} AND pipeline_stage_id=${before.id} AND owner_id=${l.owner_id} AND client_id=${l.client_id} AND status=${l.status} AND reason=${l.reason}`!==1)throw conversionConflict();
   const d=await insertDeal(tx,data,l.client_id,l.owner_id,lid,ds,stageId!==undefined);await applyRequiredCustomFields(tx,r,'deal',d.id,dealFields.fields);await recordPipelineHistory(tx,r,'lead',lid,before.id,ls.id,'convert');await recordPipelineHistory(tx,r,'deal',d.id,null,ds.id,'convert');
   await nextTask(tx,r,d);await audit(tx,r,'lead.convert',lid);return d;
  },undefined,conversionConflict);
 }
 @Post('deals') async createDeal(@Req() r:Request,@Body() body:unknown){write(r);const fields=extractCustomFields(body),{cid,data,stageId}=val(()=>{const x=obj(fields.body,['client_id','deal']);return{cid:id(x.client_id),...dealDraft(x.deal)}});if(terminal(data.stage))throw new BadRequestException('Новая сделка должна быть открытой');return this.transaction(r,async tx=>{await lockCustomFieldEntities(tx,'deal');await client(tx,r,cid);const s=await targetStage(tx,'deal',data.pipeline,data.stage,stageId),d=await insertDeal(tx,data,cid,r.actor.id,null,s,stageId!==undefined);await applyRequiredCustomFields(tx,r,'deal',d.id,fields.fields);await recordPipelineHistory(tx,r,'deal',d.id,null,s.id,'create');await nextTask(tx,r,d);await audit(tx,r,'deal.create',d.id);return d})}
 @Patch('deals/:id') async editDeal(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const did=val(()=>id(raw));return this.transaction(r,async tx=>{await lockCustomFieldEntities(tx,'deal');const old=await deal(tx,r,did),binding=await recordPipelineStage(tx,'deal',did);const fields=extractCustomFields(body),{expected,data:input}=editSnapshot(fields.body,{...old,pipeline_stage_id:binding.id},dealSnapshot,dealDraft,'DEAL_EDIT_CONFLICT');const {pipeline_stage_id:expectedStage,...oldSnapshot}=expected,{data,stageId}=input;open(old.stage);await assertManagedDealAmount(tx,did,old.amount,data.amount);const s=await editTarget(tx,'deal',binding,data.pipeline,data.stage,stageId,expectedStage);await applyRequiredCustomFields(tx,r,'deal',did,fields.fields);
  if(s.id===binding.id||stageId===undefined){if((await tx.deal.updateMany({where:{id:did,...oldSnapshot,...ownedObjectScope(r.actor)},data:{...data,updated:now()}})).count!==1)throw editConflict('DEAL_EDIT_CONFLICT')}
  else if(await tx.$executeRaw`UPDATE saures_pilot.deals SET title=${data.title},pipeline=${data.pipeline},stage=${data.stage},need=${data.need},amount=${data.amount},probability=${data.probability},next_action=${data.next_action},next_due=${data.next_due},reason=${data.reason},updated=${now()},pipeline_stage_id=${s.id} WHERE id=${did} AND owner_id=${old.owner_id} AND pipeline_stage_id=${binding.id} AND stage=${old.stage}`!==1)throw editConflict('DEAL_EDIT_CONFLICT');
  const d=await tx.deal.findUniqueOrThrow({where:{id:did}});await recordPipelineHistory(tx,r,'deal',did,binding.id,s.id,'move');await nextTask(tx,r,d);await audit(tx,r,'deal.update',did);return {...d,pipeline_stage_id:s.id}},'DEAL_EDIT_CONFLICT')}
 @Post('pipelines/:entity/records/:id/move') async movePipeline(@Req() r:Request,@Param('entity') rawE:string,@Param('id') raw:string,@Body() body:unknown){
  write(r);const e=pipelineEntity(rawE),i=val(()=>id(raw)),fields=extractCustomFields(body),p=val(()=>{const x=obj(fields.body,['expected_stage_id','target_stage_id','reason','next_action','next_due']);return {expected:id(x.expected_stage_id),target:id(x.target_stage_id),reason:txt(x.reason,1000,false),next_action:txt(x.next_action,250,false),next_due:txt(x.next_due,10,false)}});
  return this.transaction(r,async t=>{
   await lockCustomFieldEntities(t,e);
   if(e==='lead'){
    const l=await t.lead.findFirst({where:{id:i,...ownedObjectScope(r.actor)}});if(!l)throw new NotFoundException();if(pipelineTerminal(e,l.status))throw pipelineConflict();const before=await recordPipelineStage(t,e,i);if(before.id!==p.expected||p.target===before.id||p.next_action||p.next_due)throw pipelineConflict();const s=await activePipelineStage(t,e,p.target);if(s.semantic==='Конвертирован'||s.semantic==='Отклонён'&&!p.reason)throw new BadRequestException('Некорректный переход лида');if(await t.deal.findUnique({where:{lead_id:i}}))throw conversionConflict();
    await applyRequiredCustomFields(t,r,e,i,fields.fields);if(await t.$executeRaw`UPDATE saures_pilot.leads SET pipeline=${s.pipeline_key},status=${s.semantic},reason=${p.reason},pipeline_stage_id=${s.id},updated=${now()} WHERE id=${i} AND owner_id=${l.owner_id} AND pipeline_stage_id=${before.id} AND status=${l.status}`!==1)throw pipelineConflict();await recordPipelineHistory(t,r,e,i,before.id,s.id,'move');await audit(t,r,'lead.stage.move',i);return {...await t.lead.findUniqueOrThrow({where:{id:i}}),pipeline_stage_id:s.id};
   }
   const d=await deal(t,r,i);open(d.stage);const before=await recordPipelineStage(t,e,i);if(before.id!==p.expected||p.target===before.id)throw pipelineConflict();const s=await activePipelineStage(t,e,p.target),data=val(()=>dealInput({title:d.title,pipeline:'B2B',need:d.need,stage:s.semantic,amount:String(d.amount),probability:String(d.probability),next_action:p.next_action,next_due:p.next_due,reason:p.reason}));
   await applyRequiredCustomFields(t,r,e,i,fields.fields);if(await t.$executeRaw`UPDATE saures_pilot.deals SET pipeline=${s.pipeline_key},stage=${s.semantic},reason=${data.reason},next_action=${data.next_action},next_due=${data.next_due},probability=${data.probability},pipeline_stage_id=${s.id},updated=${now()} WHERE id=${i} AND owner_id=${d.owner_id} AND pipeline_stage_id=${before.id} AND stage=${d.stage}`!==1)throw pipelineConflict();const changed=await t.deal.findUniqueOrThrow({where:{id:i}});await recordPipelineHistory(t,r,e,i,before.id,s.id,'move');await nextTask(t,r,changed);await audit(t,r,'deal.stage.move',i);return {...changed,pipeline_stage_id:s.id};
  },undefined,pipelineConflict);
 }
 @Post('deals/:id/quotes') async createQuote(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const did=val(()=>id(raw)),input=val(()=>quoteInput(body,today()));return this.transaction(r,async tx=>{const d=await deal(tx,r,did);open(d.stage);const c=await client(tx,r,d.client_id);const items: {product_id:bigint;sku:string;name:string;quantity:bigint;unit_price:bigint;discount_bp:bigint;line_total:bigint}[]=[];for(const i of input.items){const p=await tx.product.findUnique({where:{id:i.product_id}});if(!p||p.active!==1n)throw new BadRequestException('Товар недоступен');const unit_price=input.tier==='dealer'?p.dealer:p.retail;items.push({...i,sku:p.sku,name:p.name,unit_price,line_total:val(()=>discountLine(unit_price,i.quantity,i.discount_bp))})}const total=val(()=>totalPrice(items.map(i=>i.line_total),0n));const version=(await tx.quote.aggregate({where:{deal_id:did},_max:{version:true}}))._max.version??0n;const q=await tx.quote.create({data:{deal_id:did,version:version+1n,client_snapshot:c.name,title:input.title,tier:input.tier,total,valid_until:input.valid_until,terms:input.terms,status:quoteStatus(items.map(i=>i.discount_bp)),owner_id:r.actor.id,created:now(),updated:now()}});await tx.quoteItem.createMany({data:items.map(i=>({...i,quote_id:q.id}))});await audit(tx,r,'quote.create',q.id);return q})}
 @Post('quotes/:id/decision') async decision(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){if(r.actor.role!=='admin')throw new ForbiddenException();const qid=val(()=>id(raw)),status=val(()=>choice(obj(body,['status']).status,['Готово','Отклонено']));return this.transaction(r,async tx=>{const q=await tx.quote.findUnique({where:{id:qid}});if(!q)throw new NotFoundException();if(q.owner_id===r.actor.id)throw new ForbiddenException('Нельзя согласовать собственное коммерческое предложение');open((await deal(tx,r,q.deal_id)).stage);if(q.status!=='На согласовании'||q.valid_until<today())throw new ConflictException('КП не ожидает решения или истекло');const updated=await tx.quote.update({where:{id:qid},data:{status,updated:now()}});await audit(tx,r,'quote.decision',qid);return updated})}
 @Post('quotes/:id/order') async order(@Req() r:Request,@Param('id') raw:string){write(r);const qid=val(()=>id(raw));return this.transaction(r,async tx=>{const q=await tx.quote.findUnique({where:{id:qid}});if(!q)throw new NotFoundException();const d=await deal(tx,r,q.deal_id);if(q.order_id)return{order_id:q.order_id,reused:true};open(d.stage);if(q.status!=='Готово'||q.valid_until<today())throw new ConflictException('КП не согласовано или истекло');await client(tx,r,d.client_id);const items=await tx.quoteItem.findMany({where:{quote_id:qid}});if(!items.length||val(()=>totalPrice(items.map(i=>i.line_total),0n))!==q.total)throw new ConflictException('Состав КП не совпадает с итогом');for(const i of items){const p=await tx.product.findUnique({where:{id:i.product_id}});if(!p||p.active!==1n)throw new ConflictException('Товар отключён')}const order=await tx.order.create({data:{client_id:d.client_id,owner_id:d.owner_id,source:'manual-pilot',external_id:'quote-'+qid,status:'Новый',payment:'Не оплачен',shipping:'Не отправлен',delivery_fee:0n,total:q.total,created:now()}});await tx.orderItem.createMany({data:items.map(({id:_id,quote_id:_qid,...i})=>({...i,order_id:order.id}))});await tx.quote.update({where:{id:qid},data:{order_id:order.id,status:'Заказ создан',updated:now()}});await audit(tx,r,'quote.order',qid);return{order_id:order.id,reused:false}})}
 @Post('deals/:id/drafts') async draft(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){write(r);const did=val(()=>id(raw)),data=val(()=>{const x=obj(body,['channel','subject','body']);return{channel:choice(x.channel,['email','messenger']),subject:txt(x.subject),body:txt(x.body,10000)}});return this.transaction(r,async tx=>{const d=await deal(tx,r,did);open(d.stage);const result=await tx.salesDraft.create({data:{...data,deal_id:did,owner_id:r.actor.id,created:now(),updated:now()}});await audit(tx,r,'draft.create',result.id);return result})}
}
