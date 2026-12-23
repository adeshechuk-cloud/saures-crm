import {demoDatabasePort} from '../../../packages/core/demo-db';
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,NotFoundException,Param,Patch,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database,requireDemo} from './db';
import {searchQuery} from './search-query';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {id,stages,terminal,transport,txt} from '../../../packages/core';
import {pageNumber} from '../../../packages/contracts';

export type PipelineEntity='lead'|'deal';
type T=Prisma.TransactionClient;
export const leadSemantics=['Новый','Квалифицирован','Конвертирован','Отклонён'];
type Pipeline={pipeline_key:string;label:string;sort_order:number;active:boolean;is_default:boolean;default_deal_pipeline_key?:string|null;revision:bigint};
export type PipelineStage={id:bigint;pipeline_key:string;semantic:string;label:string;sort_order:number;color:string;active:boolean;legacy:boolean;revision:bigint};
export const pipelineConflict=()=>new ConflictException({statusCode:409,code:'PIPELINE_CONFLICT',message:'Воронка, стадия или запись изменились. Обновите данные.'});
function bad<T>(f:()=>T):T{try{return f()}catch{throw new BadRequestException('Некорректная воронка или стадия')}}
export function pipelineEntity(v:unknown):PipelineEntity{if(v!=='lead'&&v!=='deal')throw new BadRequestException('Некорректная сущность');return v}
function exact(v:unknown,required:string[],optional:string[]=[]){if(!v||typeof v!=='object'||Array.isArray(v)||Object.getPrototypeOf(v)!==Object.prototype||required.some(k=>!Object.hasOwn(v,k))||Object.keys(v).some(k=>!required.includes(k)&&!optional.includes(k)))throw Error('fields');return v as Record<string,unknown>}
function bounded(v:unknown,max:number){if(typeof v!=='string'||v.length>max||v.trim()!==v||!v||/[\u0000\uD800-\uDFFF\r\n]/u.test(v))throw Error('text');return v}
export function pipelineKey(v:unknown){return bounded(v,64)}
const newKey=(v:unknown)=>{const s=bounded(v,48);if(!/^[a-z][a-z0-9_]{0,47}$/.test(s)||['constructor','prototype'].includes(s))throw Error('key');return s};
function sortOrder(v:unknown){if(typeof v!=='number'||!Number.isSafeInteger(v)||v<0||v>9999)throw Error('sort');return v}
function color(v:unknown){if(typeof v!=='string'||!/^#[0-9a-f]{6}$/i.test(v))throw Error('color');return v.toUpperCase()}
function bool(v:unknown){if(typeof v!=='boolean')throw Error('bool');return v}
function rev(v:unknown){if(typeof v!=='string'||!/^[1-9][0-9]{0,18}$/.test(v)||BigInt(v)>9223372036854775806n)throw Error('revision');return BigInt(v)}
function tables(e:PipelineEntity){return e==='lead'?{p:Prisma.sql`saures_pilot.pilot_lead_pipelines`,s:Prisma.sql`saures_pilot.pilot_lead_pipeline_stages`,r:Prisma.sql`saures_pilot.leads`,h:Prisma.sql`saures_pilot.pilot_lead_stage_history`,semantic:Prisma.sql`status`,closed:Prisma.sql`('Конвертирован','Отклонён')`}:{p:Prisma.sql`saures_pilot.pilot_deal_pipelines`,s:Prisma.sql`saures_pilot.pilot_deal_pipeline_stages`,r:Prisma.sql`saures_pilot.deals`,h:Prisma.sql`saures_pilot.pilot_deal_stage_history`,semantic:Prisma.sql`stage`,closed:Prisma.sql`('Успешна','Проиграна')`}}
function semantics(e:PipelineEntity){return e==='lead'?leadSemantics:stages}
function admin(r:Request){if(r.actor.role!=='admin')throw new ForbiddenException()}
function reader(r:Request){if(!['admin','manager','viewer'].includes(r.actor.role))throw new ForbiddenException()}
async function transaction<R>(db:Database,r:Request,write:boolean,fn:(t:T)=>Promise<R>){
 requireDemo();try{return transport(await db.$transaction(async t=>{
  const [identity]=await t.$queryRaw<{ok:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AS ok`;
  if(identity?.ok!==true||(await t.meta.findUnique({where:{key:'mode'}}))?.value!=='demo')throw new ForbiddenException();
  if(write)await verifyWriteActor(t,r);return fn(t);
 },{isolationLevel:write?Prisma.TransactionIsolationLevel.Serializable:Prisma.TransactionIsolationLevel.RepeatableRead}))}
 catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503','23514','P0001'].includes(String(e.meta?.code)))))throw pipelineConflict();throw e}
}
async function pipelineRow(t:T,e:PipelineEntity,key:string,lock=false){return (await t.$queryRaw<Pipeline[]>`SELECT * FROM ${tables(e).p} WHERE pipeline_key=${key}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`)[0]??null}
async function stageRows(t:T,e:PipelineEntity,key:string){return t.$queryRaw<PipelineStage[]>`SELECT * FROM ${tables(e).s} WHERE pipeline_key=${key} ORDER BY sort_order,id`}
async function publicPipeline(t:T,e:PipelineEntity,p:Pipeline){return {...p,default_deal_pipeline_key:p.default_deal_pipeline_key??null,stages:await stageRows(t,e,p.pipeline_key)}}
async function pipelineAudit(t:T,r:Request,action:string,i:bigint|null=null){await t.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id:i}})}
export function pipelineTerminal(e:PipelineEntity,semantic:string){return e==='lead'?['Конвертирован','Отклонён'].includes(semantic):terminal(semantic)}
// Used by every sales write that explicitly selects a new stage. Locks parent
// catalog then target stage, so archive cannot race the selected stage.
export async function activePipelineStage(t:T,e:PipelineEntity,i:bigint){
 const [candidate]=await t.$queryRaw<{pipeline_key:string}[]>`SELECT pipeline_key FROM ${tables(e).s} WHERE id=${i}`;if(!candidate)throw pipelineConflict();
 const [p]=await t.$queryRaw<Pipeline[]>`SELECT * FROM ${tables(e).p} WHERE pipeline_key=${candidate.pipeline_key} FOR SHARE`;if(!p?.active)throw pipelineConflict();
 const [s]=await t.$queryRaw<PipelineStage[]>`SELECT * FROM ${tables(e).s} WHERE id=${i} AND pipeline_key=${p.pipeline_key} FOR SHARE`;if(!s?.active)throw pipelineConflict();return s;
}
export async function legacyPipelineStage(t:T,e:PipelineEntity,key:string,semantic:string){
 const [p]=await t.$queryRaw<Pipeline[]>`SELECT * FROM ${tables(e).p} WHERE pipeline_key=${key} FOR SHARE`;if(!p?.active)throw pipelineConflict();
 const rows=await t.$queryRaw<PipelineStage[]>`SELECT * FROM ${tables(e).s} WHERE pipeline_key=${key} AND semantic=${semantic} AND legacy AND active FOR SHARE`;if(rows.length!==1)throw pipelineConflict();return rows[0];
}
// Caller has already applied record scope in the same transaction. This is a
// read of the actual persisted stage foreign key, never a guess from labels.
export async function recordPipelineStage(t:T,e:PipelineEntity,i:bigint){
 const [s]=await t.$queryRaw<PipelineStage[]>`SELECT s.* FROM ${tables(e).r} r JOIN ${tables(e).s} s ON s.id=r.pipeline_stage_id WHERE r.id=${i}`;if(!s)throw pipelineConflict();return s;
}
export async function recordPipelineHistory(t:T,r:Request,e:PipelineEntity,i:bigint,from:bigint|null,to:bigint,action:'create'|'move'|'convert'|'call'){
 if(from===to)return;
 const n=await t.$executeRaw`INSERT INTO ${tables(e).h}(record_id,from_stage_id,to_stage_id,actor_id,action) VALUES (${i},${from},${to},${r.actor.id},${action})`;if(n!==1)throw pipelineConflict();
}
export async function conversionHistoryMatches(t:T,i:bigint,from:bigint,to:bigint){const [row]=await t.$queryRaw<{present:boolean}[]>`SELECT EXISTS(SELECT 1 FROM saures_pilot.pilot_lead_stage_history WHERE record_id=${i} AND from_stage_id=${from} AND to_stage_id=${to} AND action='convert') AS present`;return row?.present===true}

@Controller('api/pilot/sales/pipelines') @UseGuards(AuthGuard)
export class PipelinesController{
 constructor(private db:Database){}
 @Get() async list(@Req() r:Request,@Query('entity') raw:unknown){reader(r);const e=pipelineEntity(raw);return transaction(this.db,r,false,async t=>{const rows=await t.$queryRaw<Pipeline[]>`SELECT * FROM ${tables(e).p} ORDER BY is_default DESC,sort_order,pipeline_key`;return Promise.all(rows.map(p=>publicPipeline(t,e,p)))})}
 @Post(':entity') async create(@Req() r:Request,@Param('entity') raw:unknown,@Body() body:unknown){
  admin(r);const e=pipelineEntity(raw),p=bad(()=>exact(body,['pipeline_key','label','sort_order'])),key=bad(()=>newKey(p.pipeline_key)),label=bad(()=>bounded(p.label,120)),order=bad(()=>sortOrder(p.sort_order));
  return transaction(this.db,r,true,async t=>{
   const [row]=await t.$queryRaw<Pipeline[]>`INSERT INTO ${tables(e).p}(pipeline_key,label,sort_order) VALUES (${key},${label},${order}) ON CONFLICT(pipeline_key) DO NOTHING RETURNING *`;if(!row)throw pipelineConflict();
   for(const [index,semantic] of semantics(e).entries())if(await t.$executeRaw`INSERT INTO ${tables(e).s}(pipeline_key,semantic,label,sort_order,legacy) VALUES (${key},${semantic},${semantic},${index},true)`!==1)throw pipelineConflict();
   await pipelineAudit(t,r,`pipeline.${e}.create`);return publicPipeline(t,e,row);
  });
 }
 @Patch(':entity/:key') async update(@Req() r:Request,@Param('entity') raw:unknown,@Param('key') rawKey:unknown,@Body() body:unknown){
  admin(r);const e=pipelineEntity(raw),key=bad(()=>pipelineKey(rawKey)),p=bad(()=>exact(body,['label','sort_order','active','expected_revision'],['is_default',...(e==='lead'?['default_deal_pipeline_key']:[])])),expected=bad(()=>rev(p.expected_revision)),label=bad(()=>bounded(p.label,120)),order=bad(()=>sortOrder(p.sort_order)),active=bad(()=>bool(p.active));
  const requestedDefault=Object.hasOwn(p,'is_default')?bad(()=>bool(p.is_default)):undefined,mapping=Object.hasOwn(p,'default_deal_pipeline_key')?p.default_deal_pipeline_key===null?null:bad(()=>pipelineKey(p.default_deal_pipeline_key)):undefined;
  return transaction(this.db,r,true,async t=>{
   // Only the target and current default are affected. Read these unique rows
   // first to find both mapping destinations, then lock the exact deal rows in
   // key order before any lead locks. The source/default revision and mapping
   // are rechecked after locking; no catalog-size cap or whole-catalog lock.
   const preliminary=e==='lead'?await t.$queryRaw<Pipeline[]>`SELECT * FROM saures_pilot.pilot_lead_pipelines WHERE pipeline_key=${key} OR is_default ORDER BY pipeline_key`:[];
   const preTarget=preliminary.find(p=>p.pipeline_key===key),preDefault=preliminary.find(p=>p.is_default);
   if(e==='lead'&&!preTarget)throw new NotFoundException();
   const intendedMapping=mapping===undefined?preTarget?.default_deal_pipeline_key??null:mapping;
   const keys=[...new Set([intendedMapping,preDefault?.default_deal_pipeline_key??null].filter((v):v is string=>v!==null))];
   const destinations=e==='lead'&&keys.length?await t.$queryRaw<Pipeline[]>`SELECT * FROM saures_pilot.pilot_deal_pipelines WHERE pipeline_key IN (${Prisma.join(keys)}) ORDER BY pipeline_key FOR SHARE`:[];
   if(e==='lead'&&destinations.length!==keys.length)throw pipelineConflict();
   const all=await t.$queryRaw<Pipeline[]>`SELECT * FROM ${tables(e).p} WHERE pipeline_key=${key} OR is_default ORDER BY pipeline_key FOR UPDATE`;const d=all.find(p=>p.pipeline_key===key);if(!d)throw new NotFoundException();if(d.revision!==expected)throw pipelineConflict();
   if(e==='lead'){const currentDefault=all.find(p=>p.is_default);if(!preTarget||d.revision!==preTarget.revision||d.default_deal_pipeline_key!==preTarget.default_deal_pipeline_key||!preDefault||!currentDefault||currentDefault.pipeline_key!==preDefault.pipeline_key||currentDefault.revision!==preDefault.revision||currentDefault.default_deal_pipeline_key!==preDefault.default_deal_pipeline_key)throw pipelineConflict()}
   const isDefault=requestedDefault??d.is_default,dealMapping=mapping===undefined?d.default_deal_pipeline_key??null:mapping;
   if((!active&&(d.is_default||isDefault||key==='B2B'))||(d.is_default&&!isDefault))throw pipelineConflict();
   if(!active){const [used]=await t.$queryRaw<{used:boolean}[]>`SELECT EXISTS(SELECT 1 FROM ${tables(e).r} WHERE pipeline=${key} AND ${tables(e).semantic} NOT IN ${tables(e).closed}) AS used`;if(used?.used!==false)throw pipelineConflict();
    if(e==='deal'){const [mapped]=await t.$queryRaw<{used:boolean}[]>`SELECT EXISTS(SELECT 1 FROM saures_pilot.pilot_lead_pipelines WHERE active AND default_deal_pipeline_key=${key}) AS used`;if(mapped?.used!==false)throw pipelineConflict()}}
   if(e==='lead'&&(dealMapping!==intendedMapping||dealMapping!==null&&active&&!destinations.some(dest=>dest.pipeline_key===dealMapping&&dest.active)))throw pipelineConflict();
   if(isDefault&&!d.is_default){const old=all.find(x=>x.is_default);if(!old)throw pipelineConflict();if(await t.$executeRaw`UPDATE ${tables(e).p} SET is_default=false,revision=revision+1 WHERE pipeline_key=${old.pipeline_key} AND is_default AND revision=${old.revision}`!==1)throw pipelineConflict()}
   const rows=e==='lead'?await t.$queryRaw<Pipeline[]>`UPDATE saures_pilot.pilot_lead_pipelines SET label=${label},sort_order=${order},active=${active},is_default=${isDefault},default_deal_pipeline_key=${dealMapping},revision=revision+1 WHERE pipeline_key=${key} AND revision=${expected} RETURNING *`:await t.$queryRaw<Pipeline[]>`UPDATE saures_pilot.pilot_deal_pipelines SET label=${label},sort_order=${order},active=${active},is_default=${isDefault},revision=revision+1 WHERE pipeline_key=${key} AND revision=${expected} RETURNING *`;
   if(rows.length!==1)throw pipelineConflict();await pipelineAudit(t,r,`pipeline.${e}.update`);return publicPipeline(t,e,rows[0]);
  });
 }
 @Post(':entity/:key/stages') async createStage(@Req() r:Request,@Param('entity') raw:unknown,@Param('key') rawKey:unknown,@Body() body:unknown){
  admin(r);const e=pipelineEntity(raw),key=bad(()=>pipelineKey(rawKey)),p=bad(()=>exact(body,['label','semantic','sort_order'],['color'])),label=bad(()=>bounded(p.label,120)),semantic=bad(()=>{if(typeof p.semantic!=='string'||!semantics(e).includes(p.semantic))throw Error('semantic');return p.semantic}),order=bad(()=>sortOrder(p.sort_order)),c=p.color===undefined?'#64748B':bad(()=>color(p.color));
  return transaction(this.db,r,true,async t=>{const d=await pipelineRow(t,e,key,true);if(!d?.active)throw pipelineConflict();const [s]=await t.$queryRaw<PipelineStage[]>`INSERT INTO ${tables(e).s}(pipeline_key,semantic,label,sort_order,color,legacy) VALUES (${key},${semantic},${label},${order},${c},false) RETURNING *`;if(!s)throw pipelineConflict();await pipelineAudit(t,r,`pipeline.${e}.stage.create`,s.id);return s});
 }
 @Patch(':entity/:key/stages/:id') async updateStage(@Req() r:Request,@Param('entity') raw:unknown,@Param('key') rawKey:unknown,@Param('id') rawId:string,@Body() body:unknown){
  admin(r);const e=pipelineEntity(raw),key=bad(()=>pipelineKey(rawKey)),i=bad(()=>id(rawId)),p=bad(()=>exact(body,['label','sort_order','active','expected_revision'],['color'])),label=bad(()=>bounded(p.label,120)),order=bad(()=>sortOrder(p.sort_order)),active=bad(()=>bool(p.active)),expected=bad(()=>rev(p.expected_revision)),c=p.color===undefined?undefined:bad(()=>color(p.color));
  return transaction(this.db,r,true,async t=>{
   const d=await pipelineRow(t,e,key,true);if(!d?.active)throw pipelineConflict();const [s]=await t.$queryRaw<PipelineStage[]>`SELECT * FROM ${tables(e).s} WHERE id=${i} AND pipeline_key=${key} FOR UPDATE`;if(!s)throw new NotFoundException();if(s.revision!==expected)throw pipelineConflict();
   if(!active){if(key==='B2B'&&s.legacy&&s.semantic===(e==='lead'?'Новый':'Выявление потребностей'))throw pipelineConflict();const [used]=await t.$queryRaw<{used:boolean}[]>`SELECT EXISTS(SELECT 1 FROM ${tables(e).r} WHERE pipeline_stage_id=${i} AND ${tables(e).semantic} NOT IN ${tables(e).closed}) AS used`;if(used?.used!==false)throw pipelineConflict()}
   const [changed]=await t.$queryRaw<PipelineStage[]>`UPDATE ${tables(e).s} SET label=${label},sort_order=${order},color=${c??s.color},active=${active},revision=revision+1 WHERE id=${i} AND pipeline_key=${key} AND revision=${expected} RETURNING *`;if(!changed)throw pipelineConflict();await pipelineAudit(t,r,`pipeline.${e}.stage.update`,i);return changed;
  });
 }
 @Get(':entity/board') async board(@Req() r:Request,@Param('entity') raw:unknown,@Query('pipeline') rawKey:unknown,@Query('pipeline_stage_id') rawStage?:string,@Query('q') rawQ?:string,@Query('page') rawPage?:string){
  reader(r);const e=pipelineEntity(raw),key=bad(()=>pipelineKey(rawKey)),selected=rawStage===undefined?null:bad(()=>id(rawStage)),q=bad(()=>searchQuery(rawQ,100,2000)),page=bad(()=>pageNumber(rawPage,1,100000)),owner=r.actor.id,all=r.actor.role==='admin',scope=Prisma.sql`(${all} OR r.owner_id=${owner})`,qid=/^[1-9][0-9]{0,17}$/.test(q)?BigInt(q):null;
  return transaction(this.db,r,false,async t=>{
   const p=await pipelineRow(t,e,key);if(!p)throw new NotFoundException();if(selected!==null){const [s]=await t.$queryRaw<PipelineStage[]>`SELECT * FROM ${tables(e).s} WHERE id=${selected} AND pipeline_key=${key}`;if(!s)throw new NotFoundException()}
   const search=q?(e==='lead'?Prisma.sql`(r.id=${qid} OR strpos(lower(r.title),lower(${q}))>0 OR strpos(lower(r.source),lower(${q}))>0 OR strpos(lower(s.label),lower(${q}))>0 OR strpos(lower(c.name),lower(${q}))>0)`:Prisma.sql`(r.id=${qid} OR strpos(lower(r.title),lower(${q}))>0 OR strpos(lower(s.label),lower(${q}))>0 OR strpos(lower(c.name),lower(${q}))>0)`):Prisma.sql`true`;
   const base=Prisma.sql`FROM ${tables(e).r} r JOIN ${tables(e).s} s ON s.id=r.pipeline_stage_id LEFT JOIN saures_pilot.clients c ON c.id=r.client_id AND c.merged_into IS NULL AND (${all} OR c.owner_id=${owner}) WHERE r.pipeline=${key} AND ${scope} AND ${search}`;
   const stats=await t.$queryRaw<{pipeline_stage_id:bigint;count:bigint;amount:string|null}[]>`SELECT r.pipeline_stage_id,count(*)::bigint AS count,${e==='lead'?Prisma.sql`NULL::text`:Prisma.sql`sum(r.amount)::text`} AS amount ${base} GROUP BY r.pipeline_stage_id ORDER BY r.pipeline_stage_id`;
   const rows=await t.$queryRaw<object[]>`SELECT r.*,c.name AS client_name,c.kind AS client_kind ${base} AND (${selected===null} OR r.pipeline_stage_id=${selected}) ORDER BY r.id DESC OFFSET ${(page-1)*50} LIMIT 51`;
   return {pipeline_key:key,pipeline_stage_id:selected,page:String(page),rows:rows.slice(0,50),stats,has_more:rows.length>50};
  });
 }
 @Get(':entity/records/:id/history') async history(@Req() r:Request,@Param('entity') raw:unknown,@Param('id') rawId:string){
  reader(r);const e=pipelineEntity(raw),i=bad(()=>id(rawId));return transaction(this.db,r,false,async t=>{const [record]=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM ${tables(e).r} WHERE id=${i} AND (${r.actor.role==='admin'} OR owner_id=${r.actor.id})`;if(!record)throw new NotFoundException();return t.$queryRaw`SELECT * FROM ${tables(e).h} WHERE record_id=${i} ORDER BY id DESC LIMIT 100`});
 }
}
