import {demoDatabasePort} from '../../../packages/core/demo-db';
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,HttpCode,HttpException,InternalServerErrorException,NotFoundException,Param,Patch,Post,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma} from '@prisma/client';
import {Database,requireDemo} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {applyRequiredCustomFields,lockCustomFieldEntities} from './custom-fields';
import {terminal} from '../../../packages/core';
import {exact,ident,revision} from './catalog-pricing-data';
import {addInput,calcLine,calcSet,legacyMinor,lineEdit,MAX_ACTIVE_ITEMS,productSnapshot,serviceSnapshot,validateLine,validateState,type Line,type SetState,type Snapshot} from './deal-items-data';

type T=Prisma.TransactionClient;
type DealRow={id:bigint;owner_id:bigint;amount:bigint;stage:string;merged_into:bigint|null};
type SetRow={deal_id:bigint;revision:bigint;total_minor:bigint;managed:boolean};
type ItemRow={id:bigint;kind:'product'|'service';product_id:bigint|null;column_id:bigint|null;snapshot:unknown;unit_minor:bigint;quantity:bigint;discount_bp:bigint;override_unit_minor:bigint|null;override_reason:string|null;line_total_minor:bigint};
type History={id:bigint;item_id:bigint|null;action:'create'|'update'|'remove'|'adopt';set_revision:bigint;actor_id:bigint;before_state:unknown;after_state:unknown;created_at:Date};
const itemFields=Prisma.sql`id,kind,product_id,column_id,snapshot,unit_minor,quantity,discount_bp,override_unit_minor,override_reason,line_total_minor`;
const setFields=Prisma.sql`deal_id,revision,total_minor,managed`;
const conflict=()=>new ConflictException({statusCode:409,code:'DEAL_ITEMS_CONFLICT',message:'Состояние состава сделки изменилось или несовместимо. Обновите карточку.'});
function parse<R>(f:()=>R):R{try{return f()}catch{throw new BadRequestException('Некорректные данные позиции сделки')}}
function checked<R>(f:()=>R):R{try{return f()}catch{throw conflict()}}
function staff(r:Request,write=false){if(write?!['admin','manager'].includes(r.actor.role):!['admin','manager','viewer'].includes(r.actor.role))throw new ForbiddenException()}
async function transaction<R>(db:Database,r:Request,write:boolean,f:(t:T)=>Promise<R>){
 staff(r,write);
 try{
  requireDemo();return await db.$transaction(async t=>{
   const [identity]=await t.$queryRaw<{ok:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AS ok`;
   if(identity?.ok!==true||(await t.meta.findUnique({where:{key:'mode'}}))?.value!=='demo')throw new ForbiddenException();
   await verifyWriteActor(t,r);if(write)await lockCustomFieldEntities(t,'deal');return f(t);
  },{isolationLevel:Prisma.TransactionIsolationLevel.Serializable});
 }catch(e){if(e instanceof HttpException)throw e;if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','23505','23503','23514','P0001'].includes(String(e.meta?.code)))))throw conflict();throw new InternalServerErrorException('Локальные данные позиций сделки недоступны')}
}
async function scopedDeal(t:T,r:Request,i:bigint,write=false){
 const [d]=await t.$queryRaw<DealRow[]>`SELECT d.id,d.owner_id,d.amount,d.stage,p.merged_into FROM saures_pilot.deals d JOIN saures_pilot.clients p ON p.id=d.client_id WHERE d.id=${i} AND (${r.actor.role==='admin'} OR d.owner_id=${r.actor.id})${write?Prisma.sql` FOR UPDATE OF d FOR SHARE OF p`:Prisma.empty}`;
 if(!d)throw new NotFoundException();if(write&&(d.merged_into!==null||terminal(d.stage)))throw conflict();
 if(write)await applyRequiredCustomFields(t,r,'deal',i,undefined);return d;
}
// Existing sales editor is the only runtime writer of an existing deals.amount.
// Lock parent first (same order as item commands), then the managed set. Never
// let an ordinary deal PATCH silently detach or overwrite the chosen total.
export async function assertManagedDealAmount(t:T,i:bigint,oldAmount:bigint,requested:bigint){
 const [parent]=await t.$queryRaw<{id:bigint;amount:bigint}[]>`SELECT id,amount FROM saures_pilot.deals WHERE id=${i} FOR UPDATE`;
 if(!parent||parent.amount!==oldAmount)throw conflict();
 const [s]=await t.$queryRaw<{managed:boolean;total_minor:bigint}[]>`SELECT managed,total_minor FROM saures_pilot.pilot_deal_item_sets WHERE deal_id=${i} FOR SHARE`;
 if(s?.managed&&(s.total_minor!==oldAmount||s.total_minor!==requested))throw conflict();
}
function line(row:ItemRow):Line{return checked(()=>validateLine({id:String(row.id),kind:row.kind,product_id:row.product_id===null?null:String(row.product_id),column_id:row.column_id===null?null:String(row.column_id),snapshot:row.snapshot,unit_minor:String(row.unit_minor),quantity:String(row.quantity),discount_bp:String(row.discount_bp),override_unit_minor:row.override_unit_minor===null?null:String(row.override_unit_minor),override_reason:row.override_reason,line_total_minor:String(row.line_total_minor)}))}
async function setAndLines(t:T,d:DealRow,lock=false){
 const [s]=await t.$queryRaw<SetRow[]>`SELECT ${setFields} FROM saures_pilot.pilot_deal_item_sets WHERE deal_id=${d.id}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
 const lines=(await t.$queryRaw<ItemRow[]>`SELECT ${itemFields} FROM saures_pilot.pilot_deal_items WHERE deal_id=${d.id} AND active ORDER BY id${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`).map(line);
 const sum=checked(()=>calcSet(lines));if(!s&&lines.length||s&&(String(s.total_minor)!==sum.total_minor||s.managed&&s.total_minor!==d.amount))throw conflict();
 return {s:s??null,lines,sum};
}
type Current=Awaited<ReturnType<typeof setAndLines>>;
function setRevision(c:Current){return String(c.s?.revision??0n)}
function requireRevision(c:Current,expected:string){if(setRevision(c)!==expected)throw conflict()}
function state(d:DealRow,c:Current,item:Line|null):SetState{return {revision:setRevision(c),total_minor:c.sum.total_minor,legacy_amount:String(d.amount),managed:c.s?.managed??false,item}}
function dto(r:Request,d:DealRow,c:Current){return {deal_id:String(d.id),revision:setRevision(c),total_minor:c.sum.total_minor,legacy_amount:String(d.amount),managed:c.s?.managed??false,amount_matches:c.sum.total_minor===String(d.amount),vat_basis:c.sum.vat_basis,editable:r.actor.role!=='viewer'&&!terminal(d.stage)&&d.merged_into===null,items:c.lines}}
function currentFor(s:SetRow,lines:Line[]):Current{
 const sum=checked(()=>calcSet(lines));if(String(s.total_minor)!==sum.total_minor)throw conflict();return {s,lines,sum}
}
async function saveSet(t:T,r:Request,d:DealRow,c:Current,total:string,managed:boolean){
 const rows=c.s?await t.$queryRaw<SetRow[]>`UPDATE saures_pilot.pilot_deal_item_sets SET revision=revision+1,total_minor=${BigInt(total)},managed=${managed},actor_id=${r.actor.id},updated_at=now() WHERE deal_id=${d.id} AND revision=${c.s.revision} RETURNING ${setFields}`:
  await t.$queryRaw<SetRow[]>`INSERT INTO saures_pilot.pilot_deal_item_sets(deal_id,total_minor,managed,actor_id) VALUES (${d.id},${BigInt(total)},${managed},${r.actor.id}) ON CONFLICT(deal_id) DO NOTHING RETURNING ${setFields}`;
 if(rows.length!==1||rows[0].revision!==(c.s?.revision??0n)+1n||String(rows[0].total_minor)!==total||rows[0].managed!==managed)throw conflict();
 return rows[0];
}
async function syncAmount(t:T,d:DealRow,s:SetRow){
 if(!s.managed)return d;
 if(await t.$executeRaw`UPDATE saures_pilot.deals SET amount=${s.total_minor},updated=${new Date().toISOString()} WHERE id=${d.id} AND owner_id=${d.owner_id} AND stage=${d.stage} AND amount=${d.amount}`!==1)throw conflict();
 return {...d,amount:s.total_minor};
}
async function event(t:T,r:Request,i:bigint,action:History['action'],before:SetState,after:SetState,itemId:bigint|null){
 if(await t.$executeRaw`INSERT INTO saures_pilot.pilot_deal_item_history(deal_id,item_id,action,before_state,after_state,actor_id,set_revision) VALUES (${i},${itemId},${action},${JSON.stringify(before)}::jsonb,${JSON.stringify(after)}::jsonb,${r.actor.id},${BigInt(after.revision)})`!==1)throw conflict();
 await t.pilotAudit.create({data:{actor_id:r.actor.id,action:'deal.items.'+action,entity_id:i}});
}
async function capture(t:T,input:Extract<ReturnType<typeof addInput>,{kind:'product'}>):Promise<Snapshot>{
 // Match R25 catalog write order: column then product then price. No cached
 // or caller-supplied amount can stand in for the selected persisted revision.
 const ci=BigInt(input.column_id),pi=BigInt(input.product_id);
 const [c]=await t.$queryRaw<{id:bigint;code:string;label:string;currency:string;vat_mode:string;vat_rate:string|null;active:boolean;revision:bigint}[]>`SELECT id,code,label,currency,vat_mode,vat_rate,active,revision FROM saures_pilot.pilot_catalog_price_columns WHERE id=${ci} FOR SHARE`;
 const [p]=await t.$queryRaw<{id:bigint;sku:string;name:string;active:bigint}[]>`SELECT id,sku,name,active FROM saures_pilot.products WHERE id=${pi} FOR SHARE`;
 const [v]=await t.$queryRaw<{column_id:bigint;amount:string|null;effective_date:string|null;source_kind:string|null;source_label:string|null;source_column:string|null;last_batch_id:bigint|null;revision:bigint}[]>`SELECT column_id,amount,effective_date::text AS effective_date,source_kind,source_label,source_column,last_batch_id,revision FROM saures_pilot.pilot_catalog_prices WHERE product_id=${pi} AND column_id=${ci} FOR SHARE`;
 if(!c||!c.active||String(c.revision)!==input.column_revision||!p||p.active!==1n||!v||v.amount===null||String(v.revision)!==input.price_revision)throw conflict();
 return checked(()=>productSnapshot({product_id:String(p.id),sku:p.sku,name:p.name,column:{...c,id:String(c.id),revision:String(c.revision)},price:{...v,column_id:String(v.column_id),last_batch_id:v.last_batch_id===null?null:String(v.last_batch_id),revision:String(v.revision)}}));
}
function newLine(id:string,s:Snapshot,e:{quantity:string;discount_bp:string;override_unit_minor:string|null;override_reason:string|null}):Line{
 return {id,kind:s.kind,product_id:s.product_id,column_id:s.column_id,snapshot:s,unit_minor:s.unit_minor,quantity:e.quantity,discount_bp:e.discount_bp,override_unit_minor:e.override_unit_minor,override_reason:e.override_reason,line_total_minor:checked(()=>calcLine(s.unit_minor,e.quantity,e.discount_bp,e.override_unit_minor))};
}
function historyDto(h:History){
 const before=checked(()=>validateState(h.before_state)),after=checked(()=>validateState(h.after_state)),id=h.item_id===null?null:String(h.item_id);
 if(BigInt(after.revision)!==BigInt(before.revision)+1n||after.revision!==String(h.set_revision))throw conflict();
 if(h.action==='adopt'){if(id!==null||before.item!==null||after.item!==null||before.managed||!after.managed||before.total_minor!==after.total_minor)throw conflict()}
 else{
  if(id===null||before.managed!==after.managed||!after.managed&&before.legacy_amount!==after.legacy_amount)throw conflict();
  if(h.action==='create'&&(before.item!==null||after.item?.id!==id)||h.action==='remove'&&(before.item?.id!==id||after.item!==null)||h.action==='update'&&(!before.item||!after.item||before.item.id!==id||after.item.id!==id||JSON.stringify(before.item.snapshot)!==JSON.stringify(after.item.snapshot)))throw conflict();
 }
 return {id:String(h.id),item_id:id,action:h.action,set_revision:String(h.set_revision),actor_id:String(h.actor_id),before,after,created_at:h.created_at.toISOString()};
}
@Controller('api/pilot/sales/deals/:id/items') @UseGuards(AuthGuard)
export class DealItemsController{
 constructor(private readonly db:Database){}
 @Get() async read(@Req() r:Request,@Param('id') raw:string){
  staff(r);const i=parse(()=>BigInt(ident(raw)));return transaction(this.db,r,false,async t=>{const d=await scopedDeal(t,r,i);return dto(r,d,await setAndLines(t,d))});
 }
 @Post() async create(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>BigInt(ident(raw))),x=parse(()=>addInput(body));
  return transaction(this.db,r,true,async t=>{
   const d=await scopedDeal(t,r,i,true),c=await setAndLines(t,d,true);requireRevision(c,x.revision);if(c.lines.length>=MAX_ACTIVE_ITEMS)throw conflict();
   const s=x.kind==='product'?await capture(t,x):serviceSnapshot(x),candidate=newLine('1',s,x),sum=checked(()=>calcSet([...c.lines,candidate]));
   const next=await saveSet(t,r,d,c,sum.total_minor,c.s?.managed??false);
   const rows=await t.$queryRaw<ItemRow[]>`INSERT INTO saures_pilot.pilot_deal_items(deal_id,kind,product_id,column_id,snapshot,unit_minor,quantity,discount_bp,override_unit_minor,override_reason,line_total_minor,created_by) VALUES (${i},${s.kind},${s.product_id===null?null:BigInt(s.product_id)},${s.column_id===null?null:BigInt(s.column_id)},${JSON.stringify(s)}::jsonb,${BigInt(s.unit_minor)},${BigInt(candidate.quantity)},${BigInt(candidate.discount_bp)},${candidate.override_unit_minor===null?null:BigInt(candidate.override_unit_minor)},${candidate.override_reason},${BigInt(candidate.line_total_minor)},${r.actor.id}) RETURNING ${itemFields}`;
   if(rows.length!==1)throw conflict();const item=line(rows[0]),after=currentFor(next,[...c.lines,item]),synced=await syncAmount(t,d,next);
   await event(t,r,i,'create',state(d,c,null),state(synced,after,item),BigInt(item.id));return dto(r,synced,after);
  });
 }
 @Patch(':itemId') async update(@Req() r:Request,@Param('id') raw:string,@Param('itemId') rawItem:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>BigInt(ident(raw))),itemId=parse(()=>ident(rawItem)),x=parse(()=>lineEdit(body));
  return transaction(this.db,r,true,async t=>{
   const d=await scopedDeal(t,r,i,true),c=await setAndLines(t,d,true);requireRevision(c,x.revision);const old=c.lines.find(l=>l.id===itemId);if(!old)throw new NotFoundException();
   const candidate=newLine(itemId,old.snapshot,x);if(JSON.stringify(candidate)===JSON.stringify(old))return dto(r,d,c);
   const sum=checked(()=>calcSet(c.lines.map(l=>l.id===itemId?candidate:l)));
   const rows=await t.$queryRaw<ItemRow[]>`UPDATE saures_pilot.pilot_deal_items SET quantity=${BigInt(candidate.quantity)},discount_bp=${BigInt(candidate.discount_bp)},override_unit_minor=${candidate.override_unit_minor===null?null:BigInt(candidate.override_unit_minor)},override_reason=${candidate.override_reason},line_total_minor=${BigInt(candidate.line_total_minor)},updated_at=now() WHERE id=${BigInt(itemId)} AND deal_id=${i} AND active RETURNING ${itemFields}`;
   if(rows.length!==1)throw conflict();const changed=line(rows[0]),next=await saveSet(t,r,d,c,sum.total_minor,c.s!.managed),after=currentFor(next,c.lines.map(l=>l.id===itemId?changed:l)),synced=await syncAmount(t,d,next);
   await event(t,r,i,'update',state(d,c,old),state(synced,after,changed),BigInt(itemId));return dto(r,synced,after);
  });
 }
 @Post(':itemId/remove') @HttpCode(200) async remove(@Req() r:Request,@Param('id') raw:string,@Param('itemId') rawItem:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>BigInt(ident(raw))),itemId=parse(()=>ident(rawItem)),x=parse(()=>exact(body,['revision'])),expected=parse(()=>revision(x.revision,true));
  return transaction(this.db,r,true,async t=>{
   const d=await scopedDeal(t,r,i,true),c=await setAndLines(t,d,true);requireRevision(c,expected);const old=c.lines.find(l=>l.id===itemId);if(!old)throw new NotFoundException();
   const lines=c.lines.filter(l=>l.id!==itemId),sum=checked(()=>calcSet(lines));
   if(await t.$executeRaw`UPDATE saures_pilot.pilot_deal_items SET active=false,updated_at=now() WHERE id=${BigInt(itemId)} AND deal_id=${i} AND active`!==1)throw conflict();
   const next=await saveSet(t,r,d,c,sum.total_minor,c.s!.managed),after=currentFor(next,lines),synced=await syncAmount(t,d,next);
   await event(t,r,i,'remove',state(d,c,old),state(synced,after,null),BigInt(itemId));return dto(r,synced,after);
  });
 }
 @Post('adopt-total') @HttpCode(200) async adopt(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>BigInt(ident(raw))),x=parse(()=>exact(body,['revision','expected_amount'])),expected=parse(()=>revision(x.revision,true)),amount=parse(()=>legacyMinor(x.expected_amount));
  return transaction(this.db,r,true,async t=>{
   const d=await scopedDeal(t,r,i,true),c=await setAndLines(t,d,true);requireRevision(c,expected);if(String(d.amount)!==amount||!c.s||!c.lines.length)throw conflict();
   if(c.s.managed)return dto(r,d,c);
   const next=await saveSet(t,r,d,c,c.sum.total_minor,true),after=currentFor(next,c.lines),synced=await syncAmount(t,d,next);
   await event(t,r,i,'adopt',state(d,c,null),state(synced,after,null),null);return dto(r,synced,after);
  });
 }
 @Get('history') async history(@Req() r:Request,@Param('id') raw:string,@Query('page') rawPage:unknown){
  staff(r);const i=parse(()=>BigInt(ident(raw))),p=rawPage===undefined?1:parse(()=>{if(typeof rawPage!=='string'||!/^[1-9][0-9]{0,5}$/.test(rawPage)||Number(rawPage)>100000)throw Error('page');return Number(rawPage)});
  return transaction(this.db,r,false,async t=>{await scopedDeal(t,r,i);const rows=await t.$queryRaw<History[]>`SELECT id,item_id,action,set_revision,actor_id,before_state,after_state,created_at FROM saures_pilot.pilot_deal_item_history WHERE deal_id=${i} ORDER BY id DESC OFFSET ${(p-1)*50} LIMIT 51`;return {rows:rows.slice(0,50).map(historyDto),page:String(p),has_more:rows.length>50}});
 }
}
