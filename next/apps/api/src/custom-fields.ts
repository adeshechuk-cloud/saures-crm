import {demoDatabasePort} from '../../../packages/core/demo-db';
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,HttpCode,NotFoundException,Param,Patch,Post,Put,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database,requireDemo} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {id,terminal} from '../../../packages/core';
import {acceptsPilotFieldValue,exactPilotFieldInput,pilotFieldCode,pilotFieldConfig,pilotFieldEntity,type PilotFieldConfig,type PilotFieldEntity,type PilotFieldType} from '../../../packages/core/custom-field-schema';

type T=Prisma.TransactionClient;
type Def={id:bigint;entity:PilotFieldEntity;code:string;label:string;field_type:PilotFieldType;required:boolean;options:unknown;sort_order:number;active:boolean;visible:boolean;revision:bigint};
type Value={definition_id:bigint;value:unknown;revision:bigint};
const columns=Prisma.sql`id,entity,code,label,field_type,required,options,sort_order,active,visible,revision`;
const MAX_DEFS=100,MAX_COMPATIBILITY_VALUES=10000;
const conflict=()=>new ConflictException({statusCode:409,code:'CUSTOM_FIELD_CONFLICT',message:'Состояние пользовательского поля изменилось или несовместимо. Обновите данные.'});
function parse<T>(f:()=>T):T{try{return f()}catch{throw new BadRequestException('Некорректное пользовательское поле')}}
function rev(v:unknown,zero=false){if(typeof v!=='string'||!/^(0|[1-9][0-9]{0,18})$/.test(v))throw Error('revision');const n=BigInt(v);if(n<(zero?0n:1n)||n>9223372036854775806n)throw Error('revision');return n}
function staff(r:Request,admin=false){if(admin?r.actor.role!=='admin':!['admin','manager'].includes(r.actor.role))throw new ForbiddenException()}
async function transaction<T>(db:Database,r:Request,write:boolean,fn:(t:TClient)=>Promise<T>){
 requireDemo();try{return await db.$transaction(async t=>{
  const [identity]=await t.$queryRaw<{ok:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AS ok`;
  if(identity?.ok!==true||(await t.meta.findUnique({where:{key:'mode'}}))?.value!=='demo')throw new ForbiddenException();
  if(write)await verifyWriteActor(t,r);return fn(t);
 },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable})}
 catch(e){if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503','23514'].includes(String(e.meta?.code)))))throw conflict();throw e}
}
type TClient=T;
async function audit(t:T,r:Request,action:string,i:bigint){await t.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id:i}})}
function config(d:Def):PilotFieldConfig{try{return pilotFieldConfig({label:d.label,type:d.field_type,required:d.required,options:d.options,sort_order:d.sort_order})}catch{throw conflict()}}
function publicDef(d:Def){return {id:String(d.id),entity:d.entity,code:d.code,...config(d),active:d.active,visible:d.visible,revision:String(d.revision)}}
function publicField(d:Def,v:Value|null){const value=v?.value??null;if(v&&!acceptsPilotFieldValue({...config(d),required:false},value))throw conflict();return {...publicDef(d),value,value_revision:String(v?.revision??0n)}}
async function definition(t:T,i:bigint,lock=false){return (await t.$queryRaw<Def[]>`SELECT ${columns} FROM saures_pilot.pilot_custom_field_definitions WHERE id=${i}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`)[0]??null}
async function definitions(t:T,e:PilotFieldEntity,activeVisible:boolean){const rows=await t.$queryRaw<Def[]>`SELECT ${columns} FROM saures_pilot.pilot_custom_field_definitions WHERE entity=${e} AND (${!activeVisible} OR (active AND visible)) ORDER BY sort_order,id LIMIT ${MAX_DEFS+1}`;if(rows.length>MAX_DEFS)throw conflict();return rows}
async function valueRow(t:T,d:bigint,i:bigint,lock=false){return (await t.$queryRaw<Value[]>`SELECT definition_id,value,revision FROM saures_pilot.pilot_custom_field_values WHERE definition_id=${d} AND entity_id=${i}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`)[0]??null}
// All record writers lock the fixed fence before domain rows; definition writers
// bump its revision. Under SERIALIZABLE an old snapshot cannot lock a changed
// fence and silently omit a concurrently enabled required definition.
const fenceOrder:readonly PilotFieldEntity[]=['client','company','contact','lead','deal'];
export async function lockCustomFieldEntities(t:T,...entities:PilotFieldEntity[]){
 for(const e of fenceOrder.filter(e=>entities.includes(e))){
  const rows=await t.$queryRaw<{entity:string}[]>`SELECT entity FROM saures_pilot.pilot_custom_field_fences WHERE entity=${e} FOR SHARE`;
  if(rows.length!==1||rows[0].entity!==e)throw conflict();
 }
}
async function bumpCustomFieldFence(t:T,e:PilotFieldEntity){
 const rows=await t.$queryRaw<{entity:string}[]>`UPDATE saures_pilot.pilot_custom_field_fences SET revision=revision+1 WHERE entity=${e} RETURNING entity`;
 if(rows.length!==1||rows[0].entity!==e)throw conflict();
}
type FieldPatch={definition_id:bigint;definition_revision:bigint;value_revision:bigint;value:unknown};
function fieldPatches(raw:unknown):FieldPatch[]{
 if(raw===undefined)return [];
 return parse(()=>{
  if(!Array.isArray(raw)||raw.length>MAX_DEFS)throw Error('fields');
  const rows=Array.from(raw,x=>{const p=exactPilotFieldInput(x,['definition_id','definition_revision','value_revision','value']);if(typeof p.definition_id!=='string'||!/^[1-9][0-9]{0,18}$/.test(p.definition_id))throw Error('definition id');return {definition_id:id(p.definition_id),definition_revision:rev(p.definition_revision),value_revision:rev(p.value_revision,true),value:p.value}});
  if(new Set(rows.map(x=>x.definition_id)).size!==rows.length)throw Error('duplicate fields');return rows;
 });
}
export function extractCustomFields(raw:unknown,key='custom_fields'):{
 body:unknown;fields:unknown
}{
 if(!raw||typeof raw!=='object'||Array.isArray(raw)||Object.getPrototypeOf(raw)!==Object.prototype||!Object.hasOwn(raw,key))return {body:raw,fields:undefined};
 const body={...(raw as Record<string,unknown>)},fields=body[key];delete body[key];
 // Validate the envelope even for idempotent or non-create paths.
 if(fields===undefined)throw new BadRequestException('Некорректное пользовательское поле');
 fieldPatches(fields);return {body,fields};
}
export function hasCustomFieldPatches(raw:unknown){return fieldPatches(raw).length>0}
async function setValue(t:T,r:Request,e:PilotFieldEntity,i:bigint,d:Def,before:Value|null,value:unknown,vr:bigint){
 if((before?.revision??0n)!==vr)throw conflict();
 if(before&&JSON.stringify(before.value)===JSON.stringify(value))return before;
 const di=d.id,encoded=JSON.stringify(value);
 const rows=before?await t.$queryRaw<Value[]>`UPDATE saures_pilot.pilot_custom_field_values SET value=${encoded}::jsonb,revision=revision+1 WHERE definition_id=${di} AND entity_id=${i} AND revision=${vr} RETURNING definition_id,value,revision`:
  await t.$queryRaw<Value[]>`INSERT INTO saures_pilot.pilot_custom_field_values(definition_id,entity,entity_id,field_type,client_id,contact_id,lead_id,deal_id,value) VALUES (${di},${e},${i},${d.field_type},${e==='client'||e==='company'?i:null},${e==='contact'?i:null},${e==='lead'?i:null},${e==='deal'?i:null},${encoded}::jsonb) ON CONFLICT(definition_id,entity_id) DO NOTHING RETURNING definition_id,value,revision`;
 if(rows.length!==1)throw conflict();await audit(t,r,'custom.field.value.set',i);return rows[0];
}
// Caller holds authenticated serializable transaction and entity fence, and
// has already created or scoped the business record. For closure, invoke
// while still open. No implicit mapping/default values or separate commits.
export async function applyRequiredCustomFields(t:T,r:Request,e:PilotFieldEntity,i:bigint,raw:unknown){
 const patches=fieldPatches(raw),defs=await definitions(t,e,true),byId=new Map(patches.map(p=>[p.definition_id,p]));
 if(patches.some(p=>!defs.some(d=>d.id===p.definition_id)))throw conflict();
 if(!patches.length&&!defs.some(d=>d.required))return;
 await scopedRecord(t,r,e,i,true);
 const pending:{d:Def;before:Value|null;p:FieldPatch}[]=[];
 for(const d of [...defs].sort((a,b)=>a.id<b.id?-1:a.id>b.id?1:0)){
  const p=byId.get(d.id);if(!d.required&&!p)continue;
  const c=config(d),before=await valueRow(t,d.id,i,true);
  if(p){
   if(p.definition_revision!==d.revision||p.value_revision!==(before?.revision??0n))throw conflict();
   if(!acceptsPilotFieldValue(c,p.value))throw new BadRequestException('Несовместимое значение пользовательского поля');
   pending.push({d,before,p});
  }else if(!before||!acceptsPilotFieldValue(c,before.value))throw conflict();
 }
 for(const {d,before,p} of pending)await setValue(t,r,e,i,d,before,p.value,p.value_revision);
}
// Every query uses the real parent and domain ACL; no caller-supplied owner or
// client identifier is accepted. Archived contacts/merged clients stay historical.
async function scopedRecord(t:T,r:Request,e:PilotFieldEntity,i:bigint,write=false){
 const admin=r.actor.role==='admin',a=r.actor.id;
 let rows:{id:bigint;status?:string;stage?:string}[];
 if(e==='client'||e==='company')rows=await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.clients WHERE id=${i} AND merged_into IS NULL AND (${admin} OR owner_id=${a}) AND ((${e==='client'} AND kind='Физлицо') OR (${e==='company'} AND kind IN ('Организация','ИП'))) FOR SHARE`;
 else if(e==='contact')rows=await t.$queryRaw<{id:bigint}[]>`SELECT c.id FROM saures_pilot.pilot_client_contacts c JOIN saures_pilot.clients p ON p.id=c.client_id WHERE c.id=${i} AND c.archived=0 AND p.merged_into IS NULL AND (${admin} OR p.owner_id=${a}) FOR SHARE OF p,c`;
 else if(e==='lead')rows=await t.$queryRaw<{id:bigint;status:string}[]>`SELECT l.id,l.status FROM saures_pilot.leads l JOIN saures_pilot.clients p ON p.id=l.client_id WHERE l.id=${i} AND p.merged_into IS NULL AND (${admin} OR l.owner_id=${a}) FOR SHARE OF p,l`;
 else rows=await t.$queryRaw<{id:bigint;stage:string}[]>`SELECT d.id,d.stage FROM saures_pilot.deals d JOIN saures_pilot.clients p ON p.id=d.client_id WHERE d.id=${i} AND p.merged_into IS NULL AND (${admin} OR d.owner_id=${a}) FOR SHARE OF p,d`;
 if(rows.length!==1)throw new NotFoundException();
 // Match the existing sales editor's lifecycle immutability. The row stays
 // locked for this transaction; a concurrent closure cannot race a value save.
 if(write&&((e==='lead'&&!['Новый','Квалифицирован'].includes(rows[0].status??''))||(e==='deal'&&(!rows[0].stage||terminal(rows[0].stage)))))throw conflict();
}
// Fixed query fragments, never interpolate identifiers from HTTP input.
function eligible(e:PilotFieldEntity,openOnly=false){
 if(e==='client')return Prisma.sql`SELECT id,owner_id,NULL::bigint AS parent_client_id FROM saures_pilot.clients WHERE merged_into IS NULL AND kind='Физлицо'`;
 if(e==='company')return Prisma.sql`SELECT id,owner_id,NULL::bigint AS parent_client_id FROM saures_pilot.clients WHERE merged_into IS NULL AND kind IN ('Организация','ИП')`;
 if(e==='contact')return Prisma.sql`SELECT c.id,p.owner_id,p.id AS parent_client_id FROM saures_pilot.pilot_client_contacts c JOIN saures_pilot.clients p ON p.id=c.client_id WHERE c.archived=0 AND p.merged_into IS NULL`;
 if(e==='lead')return Prisma.sql`SELECT l.id,l.owner_id,NULL::bigint AS parent_client_id FROM saures_pilot.leads l JOIN saures_pilot.clients p ON p.id=l.client_id WHERE p.merged_into IS NULL${openOnly?Prisma.sql` AND l.status IN ('Новый','Квалифицирован')`:Prisma.empty}`;
 return Prisma.sql`SELECT d.id,d.owner_id,NULL::bigint AS parent_client_id FROM saures_pilot.deals d JOIN saures_pilot.clients p ON p.id=d.client_id WHERE p.merged_into IS NULL${openOnly?Prisma.sql` AND d.stage NOT IN ('Успешна','Проиграна')`:Prisma.empty}`;
}
async function compatibility(t:T,e:PilotFieldEntity,d:bigint,c:PilotFieldConfig){
 // Include all retained rows, including archived contacts and merged clients.
 const rows=await t.$queryRaw<{value:unknown}[]>`SELECT value FROM saures_pilot.pilot_custom_field_values WHERE definition_id=${d} LIMIT ${MAX_COMPATIBILITY_VALUES+1}`;
 if(rows.length>MAX_COMPATIBILITY_VALUES||rows.some(v=>!acceptsPilotFieldValue({...c,required:false},v.value)))throw conflict();
 if(c.required){
  const [missing]=await t.$queryRaw<{missing:boolean}[]>`SELECT EXISTS(SELECT 1 FROM (${eligible(e,true)}) r WHERE NOT EXISTS(SELECT 1 FROM saures_pilot.pilot_custom_field_values v WHERE v.definition_id=${d} AND v.entity_id=r.id AND v.value<>'null'::jsonb)) AS missing`;
  if(missing?.missing!==false)throw conflict();
  const live=await t.$queryRaw<{value:unknown}[]>`SELECT v.value FROM saures_pilot.pilot_custom_field_values v JOIN (${eligible(e,true)}) r ON r.id=v.entity_id WHERE v.definition_id=${d} LIMIT ${MAX_COMPATIBILITY_VALUES+1}`;
  if(live.length>MAX_COMPATIBILITY_VALUES||live.some(v=>!acceptsPilotFieldValue(c,v.value)))throw conflict();
 }
}
const configKeys=['label','type','required','options','sort_order'];
function searchPage(v:unknown){if(typeof v!=='string'||!/^[1-9][0-9]{0,5}$/.test(v)||Number(v)>100000)throw Error('page');return Number(v)}
function searchPredicate(c:PilotFieldConfig,operator:unknown,value:unknown){
 if(operator==='all'){if(value!==null)throw new BadRequestException('Укажите null для всех сохранённых значений');return Prisma.sql`true`}
 if(operator==='contains'){
  if(!['text','multiline','link'].includes(c.type)||typeof value!=='string'||value.length>200||!value.trim()||/[\u0000\uD800-\uDFFF]/u.test(value))throw new BadRequestException('Некорректный текст поиска');
  return Prisma.sql`jsonb_typeof(v.value)='string' AND strpos(lower(v.value#>>'{}'),lower(${value}))>0`;
 }
 if(operator!=='equals'||(value!==null&&!acceptsPilotFieldValue(c,value)))throw new BadRequestException('Недопустимый фильтр пользовательского поля');
 if(value===null)return Prisma.sql`v.value='null'::jsonb`;
 if(c.type==='number')return Prisma.sql`CASE WHEN v.field_type='number' AND jsonb_typeof(v.value)='string' THEN (v.value#>>'{}')::numeric END=${value as string}::numeric`;
 return Prisma.sql`v.value=${JSON.stringify(value)}::jsonb`;
}
function searchSort(c:PilotFieldConfig){
 if(c.type==='integer')return Prisma.sql`CASE WHEN v.field_type='integer' AND jsonb_typeof(v.value)='number' THEN (v.value#>>'{}')::numeric END`;
 if(c.type==='number')return Prisma.sql`CASE WHEN v.field_type='number' AND jsonb_typeof(v.value)='string' THEN (v.value#>>'{}')::numeric END`;
 if(c.type==='multiselect')return Prisma.sql`CASE WHEN v.value='null'::jsonb THEN NULL ELSE v.value::text END`;
 if(c.type==='boolean'||c.type==='date')return Prisma.sql`v.value#>>'{}'`;
 return Prisma.sql`lower(v.value#>>'{}')`;
}
@Controller('api/pilot/custom-fields') @UseGuards(AuthGuard)
export class CustomFieldsController{
 constructor(private db:Database){}
 @Get('definitions') async list(@Req() r:Request,@Query('entity') raw:unknown){staff(r,true);const e=parse(()=>pilotFieldEntity(raw));return transaction(this.db,r,false,async t=>(await definitions(t,e,false)).map(publicDef))}
 @Get('search-definitions') async searchDefinitions(@Req() r:Request,@Query('entity') raw:unknown){staff(r);const e=parse(()=>pilotFieldEntity(raw));return transaction(this.db,r,false,async t=>(await definitions(t,e,true)).map(publicDef))}
 @Post('definitions') async create(@Req() r:Request,@Body() body:unknown){
  staff(r,true);const p=parse(()=>exactPilotFieldInput(body,['entity','code',...configKeys])),e=parse(()=>pilotFieldEntity(p.entity)),code=parse(()=>pilotFieldCode(p.code)),c=parse(()=>pilotFieldConfig(p));
  return transaction(this.db,r,true,async t=>{
   await bumpCustomFieldFence(t,e);if((await definitions(t,e,false)).length>=MAX_DEFS)throw conflict();if(c.required)await compatibility(t,e,0n,c);
   const [created]=await t.$queryRaw<Def[]>`INSERT INTO saures_pilot.pilot_custom_field_definitions(entity,code,label,field_type,required,options,sort_order) VALUES (${e},${code},${c.label},${c.type},${c.required},${JSON.stringify(c.options)}::jsonb,${c.sort_order}) ON CONFLICT(entity,code) DO NOTHING RETURNING ${columns}`;
   if(!created)throw conflict();await audit(t,r,'custom.field.definition.create',created.id);return publicDef(created);
  });
 }
 @Patch('definitions/:id') async update(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>id(raw)),p=parse(()=>exactPilotFieldInput(body,['revision',...configKeys])),expected=parse(()=>rev(p.revision)),c=parse(()=>pilotFieldConfig(p));
  return transaction(this.db,r,true,async t=>{
   const initial=await definition(t,i);if(!initial)throw new NotFoundException();await bumpCustomFieldFence(t,initial.entity);const d=await definition(t,i,true);if(!d||d.entity!==initial.entity||d.revision!==expected||!d.active)throw conflict();
   const old=config(d);if(old.type!==c.type||old.required!==c.required||JSON.stringify(old.options)!==JSON.stringify(c.options))await compatibility(t,d.entity,i,{...c,required:d.visible&&c.required});
   const [changed]=await t.$queryRaw<Def[]>`UPDATE saures_pilot.pilot_custom_field_definitions SET label=${c.label},field_type=${c.type},required=${c.required},options=${JSON.stringify(c.options)}::jsonb,sort_order=${c.sort_order},revision=revision+1 WHERE id=${i} AND revision=${expected} AND active RETURNING ${columns}`;
   if(!changed)throw conflict();await audit(t,r,'custom.field.definition.update',i);return publicDef(changed);
  });
 }
 private async lifecycle(r:Request,raw:string,body:unknown,active:boolean){
  staff(r,true);const i=parse(()=>id(raw)),p=parse(()=>exactPilotFieldInput(body,['revision'])),expected=parse(()=>rev(p.revision));
  return transaction(this.db,r,true,async t=>{
   const initial=await definition(t,i);if(!initial)throw new NotFoundException();await bumpCustomFieldFence(t,initial.entity);const d=await definition(t,i,true);if(!d||d.entity!==initial.entity||d.revision!==expected||d.active===active)throw conflict();
   if(active){const c=config(d);await compatibility(t,d.entity,i,{...c,required:d.visible&&c.required})}
   const [changed]=await t.$queryRaw<Def[]>`UPDATE saures_pilot.pilot_custom_field_definitions SET active=${active},revision=revision+1 WHERE id=${i} AND revision=${expected} AND active=${!active} RETURNING ${columns}`;
   if(!changed)throw conflict();await audit(t,r,active?'custom.field.definition.restore':'custom.field.definition.archive',i);return publicDef(changed);
  });
 }
 @Post('definitions/:id/archive') archive(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.lifecycle(r,raw,body,false)}
 @Post('definitions/:id/restore') restore(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.lifecycle(r,raw,body,true)}
 private async visibility(r:Request,raw:string,body:unknown,visible:boolean){
  staff(r,true);const i=parse(()=>id(raw)),p=parse(()=>exactPilotFieldInput(body,['revision'])),expected=parse(()=>rev(p.revision));
  return transaction(this.db,r,true,async t=>{
   const initial=await definition(t,i);if(!initial)throw new NotFoundException();await bumpCustomFieldFence(t,initial.entity);const d=await definition(t,i,true);if(!d||d.entity!==initial.entity||d.revision!==expected||!d.active||d.visible===visible)throw conflict();
   if(visible)await compatibility(t,d.entity,i,config(d));
   const [changed]=await t.$queryRaw<Def[]>`UPDATE saures_pilot.pilot_custom_field_definitions SET visible=${visible},revision=revision+1 WHERE id=${i} AND revision=${expected} AND active AND visible=${!visible} RETURNING ${columns}`;
   if(!changed)throw conflict();await audit(t,r,visible?'custom.field.definition.show':'custom.field.definition.hide',i);return publicDef(changed);
  });
 }
 @Post('definitions/:id/hide') hide(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.visibility(r,raw,body,false)}
 @Post('definitions/:id/show') show(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.visibility(r,raw,body,true)}
 @Get('records/:entity/:id') async read(@Req() r:Request,@Param('entity') entity:unknown,@Param('id') raw:string){
  staff(r);const e=parse(()=>pilotFieldEntity(entity)),i=parse(()=>id(raw));
  return transaction(this.db,r,false,async t=>{
   await scopedRecord(t,r,e,i);const defs=await definitions(t,e,true);
   const rows=await t.$queryRaw<Value[]>`SELECT v.definition_id,v.value,v.revision FROM saures_pilot.pilot_custom_field_values v JOIN saures_pilot.pilot_custom_field_definitions d ON d.id=v.definition_id AND d.active AND d.visible WHERE v.entity=${e} AND v.entity_id=${i}`;
   return {entity:e,id:String(i),fields:defs.map(d=>publicField(d,rows.find(v=>v.definition_id===d.id)??null))};
  });
 }
 @Put('records/:entity/:id/:definitionId') async save(@Req() r:Request,@Param('entity') entity:unknown,@Param('id') raw:string,@Param('definitionId') rawD:string,@Body() body:unknown){
  staff(r);const e=parse(()=>pilotFieldEntity(entity)),i=parse(()=>id(raw)),di=parse(()=>id(rawD));
  return transaction(this.db,r,true,async t=>{
   await lockCustomFieldEntities(t,e);await scopedRecord(t,r,e,i,true);const d=await definition(t,di,true);if(!d||d.entity!==e)throw new NotFoundException();
   const p=parse(()=>exactPilotFieldInput(body,['definition_revision','value_revision','value'])),dr=parse(()=>rev(p.definition_revision)),vr=parse(()=>rev(p.value_revision,true));
   if(!d.active||!d.visible||d.revision!==dr)throw conflict();if(!acceptsPilotFieldValue(config(d),p.value))throw new BadRequestException('Недопустимое значение пользовательского поля');
   const before=await valueRow(t,di,i,true);return publicField(d,await setValue(t,r,e,i,d,before,p.value,vr));
  });
 }
 @Post('search') @HttpCode(200) async search(@Req() r:Request,@Body() body:unknown){
  staff(r);const p=parse(()=>exactPilotFieldInput(body,['entity','definition_id','definition_revision','operator','value','sort','page'])),e=parse(()=>pilotFieldEntity(p.entity)),di=parse(()=>id(p.definition_id)),dr=parse(()=>rev(p.definition_revision)),page=parse(()=>searchPage(p.page));
  if(p.sort!=='asc'&&p.sort!=='desc')throw new BadRequestException('Некорректная сортировка');
  return transaction(this.db,r,false,async t=>{
   const d=await definition(t,di);if(!d||d.entity!==e||!d.active||!d.visible)throw new NotFoundException();if(d.revision!==dr)throw conflict();
   const c=config(d),filter=searchPredicate(c,p.operator,p.value),sort=searchSort(c),direction=p.sort==='asc'?Prisma.sql`ASC`:Prisma.sql`DESC`;
   const rows=await t.$queryRaw<{id:bigint;parent_client_id:bigint|null;value:unknown;revision:bigint}[]>`
    SELECT r.id,r.parent_client_id,v.value,v.revision FROM (${eligible(e)}) r
    JOIN saures_pilot.pilot_custom_field_values v ON v.entity_id=r.id AND v.entity=${e} AND v.definition_id=${di}
    JOIN saures_pilot.pilot_custom_field_definitions f ON f.id=v.definition_id AND f.active AND f.visible AND f.revision=${dr}
    WHERE (${r.actor.role==='admin'} OR r.owner_id=${r.actor.id}) AND (${filter})
    ORDER BY ${sort} ${direction} NULLS LAST,r.id ASC OFFSET ${(page-1)*50} LIMIT 51`;
   if(rows.some(row=>!acceptsPilotFieldValue({...c,required:false},row.value)))throw conflict();
   return {entity:e,definition_id:String(di),definition_revision:String(dr),page:String(page),rows:rows.slice(0,50).map(row=>({id:String(row.id),parent_client_id:row.parent_client_id===null?null:String(row.parent_client_id),value:row.value,value_revision:String(row.revision)})),has_more:rows.length>50};
  });
 }
}
