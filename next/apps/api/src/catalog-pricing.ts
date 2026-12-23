import {demoDatabasePort} from '../../../packages/core/demo-db';
import {BadRequestException,Body,ConflictException,Controller,ForbiddenException,Get,HttpCode,HttpException,InternalServerErrorException,NotFoundException,Param,Patch,Post,Put,Query,Req,UseGuards} from '@nestjs/common';
import {Prisma,type Product} from '@prisma/client';
import {Database,requireDemo} from './db';
import {AuthGuard,Request} from './auth';
import {verifyWriteActor} from './domain-authority';
import {productInput,transport} from '../../../packages/core';
import {boundedText,buildPlan,columnConfig,columnLabel,createDraftCandidates,draftCandidates,digest,emptyPrice,exact,hash,ident,importSource,manualValue,priceAmount,priceEquals,priceSnapshot,priceUnits,requestUuid,revision,type Column,type Price,type Source,type ProductMatch,type VatMode} from './catalog-pricing-data';

type T=Prisma.TransactionClient;
type ColumnRow=Omit<Column,'id'|'revision'>&{id:bigint;revision:bigint};
type PriceRow=Omit<Price,'column_id'|'revision'|'last_batch_id'>&{product_id:bigint;column_id:bigint;revision:bigint;last_batch_id:bigint|null};
type HistoryRow={id:bigint;product_id:bigint;column_id:bigint;column_revision:bigint;column_label:string;currency:string;vat_mode:VatMode;vat_rate:string|null;action:'manual'|'import'|'rollback';before_value:unknown;after_value:unknown;actor_id:bigint;batch_id:bigint|null;created_at:Date};
type BatchRow={id:bigint;actor_id:bigint;request_id:string;request_hash:string;plan_hash:string;source_label:string;source_date:string;changed_count:number;status:'applied'|'rolled_back';revision:bigint;created_at:Date;rolled_back_at:Date|null;rolled_back_by:bigint|null};
type DraftBatchRow={id:bigint;actor_id:bigint;request_id:string;request_hash:string;plan_hash:string;source_label:string;source_date:string;candidate_count:number;ignored_existing_rows:number;candidates:unknown;created_at:Date};
type PromotionRow={id:bigint;draft_id:bigint;candidate_sku:string;actor_id:bigint;request_id:string;request_hash:string;product_id:bigint;price_batch_id:bigint;created_at:Date};
type ArchiveRow={promotion_id:bigint;actor_id:bigint;request_id:string;request_hash:string;archive_hash:string;product_snapshot:unknown;archived_at:Date};
const columnFields=Prisma.sql`id,code,label,currency,vat_mode,vat_rate,active,revision`;
const priceFields=Prisma.sql`product_id,column_id,amount,effective_date::text AS effective_date,source_kind,source_label,source_column,last_batch_id,revision`;
const batchFields=Prisma.sql`id,actor_id,request_id,request_hash,plan_hash,source_label,source_date::text AS source_date,changed_count,status,revision,created_at,rolled_back_at,rolled_back_by`;
const draftFields=Prisma.sql`id,actor_id,request_id,request_hash,plan_hash,source_label,source_date::text AS source_date,candidate_count,ignored_existing_rows,candidates,created_at`;
const promotionFields=Prisma.sql`id,draft_id,candidate_sku,actor_id,request_id,request_hash,product_id,price_batch_id,created_at`;
const archiveFields=Prisma.sql`promotion_id,actor_id,request_id,request_hash,archive_hash,product_snapshot,archived_at`;
const historyFields=Prisma.sql`id,product_id,column_id,column_revision,column_label,currency,vat_mode,vat_rate,action,before_value,after_value,actor_id,batch_id,created_at`;
const conflict=()=>new ConflictException({statusCode:409,code:'CATALOG_PRICING_CONFLICT',message:'Состояние каталога или план изменились. Обновите данные.'});
const archiveConflict=()=>new ConflictException({statusCode:409,code:'CATALOG_PRODUCT_ARCHIVE_CONFLICT',message:'Созданный товар изменён, используется или архивирование уже выполнено. Обновите сведения.'});
const today=()=>new Date().toISOString().slice(0,10);
function parse<R>(fn:()=>R):R{try{return fn()}catch{throw new BadRequestException('Некорректные данные цен каталога')}}
function staff(r:Request,write=false){if(write?r.actor.role!=='admin':!['admin','manager','viewer'].includes(r.actor.role))throw new ForbiddenException()}
async function transaction<R>(db:Database,r:Request,write:boolean,fn:(t:T)=>Promise<R>,isolationLevel:Prisma.TransactionIsolationLevel=Prisma.TransactionIsolationLevel.Serializable){
 staff(r,write);
 try{
  requireDemo();return await db.$transaction(async t=>{
   const [identity]=await t.$queryRaw<{ok:boolean}[]>`SELECT current_database()='saures_demo' AND current_user='saures_demo' AND inet_server_addr()='127.0.0.1'::inet AND inet_server_port()=${demoDatabasePort()} AS ok`;
   if(identity?.ok!==true||(await t.meta.findUnique({where:{key:'mode'}}))?.value!=='demo')throw new ForbiddenException();
   await verifyWriteActor(t,r);return fn(t);
  },{isolationLevel});
 }catch(e){if(e instanceof HttpException)throw e;if(e instanceof Prisma.PrismaClientKnownRequestError&&(['P2002','P2003','P2034'].includes(e.code)||(e.code==='P2010'&&['40001','40P01','55P03','23505','23503','23514'].includes(String(e.meta?.code)))))throw conflict();throw new InternalServerErrorException('Локальные данные цен недоступны')}
}
function bigint(v:unknown){return BigInt(ident(v))}
function rev(v:unknown,zero=false){return BigInt(revision(v,zero))}
function page(v:unknown){if(v===undefined)return 1;if(typeof v!=='string'||!/^[1-9][0-9]{0,5}$/.test(v)||Number(v)>100000)throw Error('page');return Number(v)}
function colDto(c:ColumnRow):Column{try{return {id:String(c.id),...columnConfig({code:c.code,label:c.label,currency:c.currency,vat_mode:c.vat_mode,vat_rate:c.vat_rate}),active:c.active,revision:String(c.revision)}}catch{throw conflict()}}
function priceDto(p:PriceRow):Price{try{return priceSnapshot({column_id:String(p.column_id),amount:p.amount,effective_date:p.effective_date,source_kind:p.source_kind,source_label:p.source_label,source_column:p.source_column,last_batch_id:p.last_batch_id===null?null:String(p.last_batch_id),revision:String(p.revision)})}catch{throw conflict()}}
function snapshot(v:unknown){try{return priceSnapshot(v)}catch{throw conflict()}}
function batchDto(b:BatchRow,rollback_supported=true){return {id:String(b.id),request_id:b.request_id,plan_hash:b.plan_hash,source_label:b.source_label,source_date:b.source_date,changed_count:b.changed_count,status:b.status,revision:String(b.revision),created_at:b.created_at.toISOString(),rolled_back_at:b.rolled_back_at?.toISOString()??null,rollback_supported}}
function draftDto(b:DraftBatchRow){
 const candidates=parse(()=>draftCandidates(b.candidates));if(candidates.length!==b.candidate_count)throw conflict();
 return {id:String(b.id),request_id:b.request_id,plan_hash:b.plan_hash,source_mode:'synthetic' as const,source_label:b.source_label,source_date:b.source_date,
  candidate_count:b.candidate_count,ignored_existing_rows:b.ignored_existing_rows,candidates,created_at:b.created_at.toISOString(),
  status:'candidate_snapshot' as const,products_created_by_draft:0,prices_applied_by_draft:0,network:false as const};
}
function promotionDto(p:PromotionRow,a:ArchiveRow|null=null){return {id:String(p.id),draft_id:String(p.draft_id),candidate_sku:p.candidate_sku,request_id:p.request_id,
 product_id:String(p.product_id),price_batch_id:String(p.price_batch_id),created_at:p.created_at.toISOString(),status:a?'synthetic_product_archived' as const:'synthetic_product_created' as const,
 rollback_supported:false,archive_supported:true,archived_at:a?.archived_at.toISOString()??null,archive_request_id:a?.request_id??null,network:false as const}}
async function archiveReceipt(t:T,i:bigint,lock=false){
 const [a]=await t.$queryRaw<ArchiveRow[]>`SELECT ${archiveFields} FROM saures_pilot.pilot_catalog_product_promotion_archives WHERE promotion_id=${i}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;return a??null;
}
function productSnapshot(p:Product){return {id:String(p.id),sku:p.sku,name:p.name,category:p.category,retail:String(p.retail),dealer:String(p.dealer),stock:String(p.stock),active:String(p.active),description:p.description,created:p.created,updated:p.updated}}
function sameSnapshot(a:unknown,b:ReturnType<typeof productSnapshot>){
 try{const x=exact(a,Object.keys(b));return Object.entries(b).every(([k,v])=>x[k]===v)}catch{return false}
}
async function promotion(t:T,draftId:bigint,id:bigint,lock=false){
 const [p]=await t.$queryRaw<PromotionRow[]>`SELECT ${promotionFields} FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE id=${id} AND draft_id=${draftId}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
 if(!p)throw new NotFoundException();return p;
}
type ArchiveReason='ALREADY_ARCHIVED'|'PRODUCT_CHANGED'|'PRODUCT_INACTIVE'|'PRICE_CHANGED'|'COLUMN_CHANGED'|'REFERENCED_PRODUCT'|'SOURCE_CHANGED';
// Receipt is immutable. No price rollback, quantity/stock rewrite, or physical
// deletion. Only pristine synthetic creations with unchanged exact price
// history and no dependent records can be archived.
async function archivePlan(t:T,p:PromotionRow,lock=false){
 const receipt=await archiveReceipt(t,p.id,lock);
 if(receipt){
  const [prod]=await t.$queryRaw<Product[]>`SELECT * FROM saures_pilot.products WHERE id=${p.product_id}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
  if(!prod||prod.active!==0n||!sameSnapshot(receipt.product_snapshot,productSnapshot(prod)))throw archiveConflict();
  return {promotion_id:String(p.id),draft_id:String(p.draft_id),product_id:String(p.product_id),status:'archived' as const,can_archive:false,archive_hash:null,reasons:['ALREADY_ARCHIVED'] as ArchiveReason[],product:productSnapshot(prod),network:false as const};
 }
 const [draft]=await t.$queryRaw<DraftBatchRow[]>`SELECT ${draftFields} FROM saures_pilot.pilot_catalog_product_draft_batches WHERE id=${p.draft_id}`;
 if(!draft)throw archiveConflict();
 const reason:ArchiveReason[]=[],add=(x:ArchiveReason)=>{if(!reason.includes(x))reason.push(x)};
 const candidate=draftDto(draft).candidates.find(c=>c.sku===p.candidate_sku);
 if(!candidate)throw archiveConflict();
 const wanted=candidate.prices.filter(c=>c.amount!==null),ids=wanted.map(c=>BigInt(c.column_id));
 const defs=ids.length?await t.$queryRaw<ColumnRow[]>`SELECT ${columnFields} FROM saures_pilot.pilot_catalog_price_columns WHERE id IN (${Prisma.join(ids)}) ORDER BY id${lock?Prisma.sql` FOR SHARE`:Prisma.empty}`:[];
 if(!wanted.length||defs.length!==wanted.length||wanted.some(w=>!defs.some(c=>c.id===BigInt(w.column_id)&&c.active&&String(c.revision)===w.column_revision&&c.code===w.column_code&&c.label===w.column_label&&c.currency===w.currency&&c.vat_mode===w.vat_mode&&c.vat_rate===w.vat_rate)))add('COLUMN_CHANGED');
 const [prod]=await t.$queryRaw<Product[]>`SELECT * FROM saures_pilot.products WHERE id=${p.product_id}${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
 if(!prod)throw archiveConflict();
 if(prod.active!==1n)add('PRODUCT_INACTIVE');
 const legacy={retail:String(prod.retail),dealer:String(prod.dealer),stock:String(prod.stock),active:'1'};
 if(prod.sku!==candidate.sku||prod.name!==candidate.name||prod.category!==candidate.category||prod.description!==''||prod.created!==''||prod.updated!==''||
  hash({draft_id:String(p.draft_id),sku:p.candidate_sku,plan_hash:draft.plan_hash,confirm_synthetic:true,legacy})!==p.request_hash)add('PRODUCT_CHANGED');
 const [edit]=await t.$queryRaw<{changed:boolean}[]>`SELECT EXISTS(SELECT 1 FROM saures_pilot.pilot_audit WHERE action='product.update' AND entity_id=${p.product_id}) AS changed`;
 if(edit?.changed!==false)add('PRODUCT_CHANGED');
 const [batch]=await t.$queryRaw<BatchRow[]>`SELECT ${batchFields} FROM saures_pilot.pilot_catalog_import_batches WHERE id=${p.price_batch_id}`;
 if(!batch||batch.status!=='applied'||batch.revision!==1n||batch.changed_count!==wanted.length||batch.actor_id!==p.actor_id||batch.request_id!==p.request_id||batch.request_hash!==p.request_hash||batch.source_label!==draft.source_label||batch.source_date!==draft.source_date)add('SOURCE_CHANGED');
 const histories=await t.$queryRaw<HistoryRow[]>`SELECT ${historyFields} FROM saures_pilot.pilot_catalog_price_history WHERE batch_id=${p.price_batch_id} AND action='import' ORDER BY column_id,id LIMIT 51`;
 // Include all price rows (including cleared tombstones) and all history for
 // this product: a later price edit/clear/rollback must not be hidden.
 const prices=await t.$queryRaw<PriceRow[]>`SELECT ${priceFields} FROM saures_pilot.pilot_catalog_prices WHERE product_id=${p.product_id} ORDER BY column_id${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
 const [other]=await t.$queryRaw<{changed:boolean}[]>`SELECT EXISTS(SELECT 1 FROM saures_pilot.pilot_catalog_price_history WHERE product_id=${p.product_id} AND (batch_id IS DISTINCT FROM ${p.price_batch_id} OR action<>'import')) AS changed`;
 if(histories.length!==wanted.length||prices.length!==wanted.length||other?.changed!==false)add('PRICE_CHANGED');
 const current=priceMap(prices);
 for(const w of wanted){
  const h=histories.filter(h=>String(h.column_id)===w.column_id);
  if(h.length!==1){add('PRICE_CHANGED');continue}
  const d=historyDto(h[0]),after=d.after,now=current.get(String(p.product_id)+'/'+w.column_id);
  if(h[0].product_id!==p.product_id||h[0].actor_id!==p.actor_id||d.column_revision!==w.column_revision||d.column_label!==w.column_label||d.currency!==w.currency||d.vat_mode!==w.vat_mode||d.vat_rate!==w.vat_rate||!priceEquals(d.before,emptyPrice(w.column_id))||
   after.revision!=='1'||after.amount!==w.amount||after.effective_date!==draft.source_date||after.source_kind!=='synthetic_import'||after.source_label!==draft.source_label||after.source_column!==w.source_column||after.last_batch_id!==String(p.price_batch_id)||!now||!priceEquals(now,after))add('PRICE_CHANGED');
 }
 // Fixed list of actual R27 product references (including generic mappings
 // without a product FK). Promotion, own price/history and receipt are the
 // only expected references. Historical/deactivated deal lines also count.
 const [refs]=await t.$queryRaw<{referenced:boolean}[]>`SELECT EXISTS(
  SELECT 1 FROM saures_pilot.order_items WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.quote_items WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.pilot_deal_items WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.service_devices WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.local_price_columns WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.local_dealer_prices WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.pilot_unf_product_snapshots WHERE product_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.pilot_unf_mappings WHERE entity='product' AND entity_id=${p.product_id}
  UNION ALL SELECT 1 FROM saures_pilot.pilot_bitrix_mappings WHERE entity='product' AND entity_id=${p.product_id}
 ) AS referenced`;
 if(refs?.referenced!==false)add('REFERENCED_PRODUCT');
 const product=productSnapshot(prod),can_archive=reason.length===0;
 // Ordered candidate/price rows and exact before-product identity bind the
 // preview. Recomputed under the locks on every mutation, never trusted input.
 const archive_hash=can_archive?hash({promotion_id:String(p.id),draft_id:String(p.draft_id),request_hash:p.request_hash,candidate,product,prices:prices.map(priceDto),columns:defs.map(colDto)}):null;
 return {promotion_id:String(p.id),draft_id:String(p.draft_id),product_id:String(p.product_id),status:can_archive?'eligible' as const:'blocked' as const,can_archive,archive_hash,reasons:reason,product,network:false as const};
}
async function audit(t:T,r:Request,action:string,i:bigint){await t.pilotAudit.create({data:{actor_id:r.actor.id,action,entity_id:i}})}
async function columns(t:T,activeOnly:boolean){return t.$queryRaw<ColumnRow[]>`SELECT ${columnFields} FROM saures_pilot.pilot_catalog_price_columns WHERE (${!activeOnly} OR active) ORDER BY id`}
async function column(t:T,i:bigint,lock:'none'|'share'|'update'='none'){
 const [c]=await t.$queryRaw<ColumnRow[]>`SELECT ${columnFields} FROM saures_pilot.pilot_catalog_price_columns WHERE id=${i}${lock==='share'?Prisma.sql` FOR SHARE`:lock==='update'?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
 if(!c)throw new NotFoundException();return c;
}
async function selectedColumns(t:T,ids:bigint[],lock:boolean){
 const distinct=[...new Set(ids)];if(!distinct.length)return [];
 const rows=await t.$queryRaw<ColumnRow[]>`SELECT ${columnFields} FROM saures_pilot.pilot_catalog_price_columns WHERE id IN (${Prisma.join(distinct)}) ORDER BY id${lock?Prisma.sql` FOR SHARE`:Prisma.empty}`;
 if(rows.length!==distinct.length)throw conflict();return rows;
}
async function product(t:T,i:bigint,lock=false){
 const [p]=await t.$queryRaw<Product[]>`SELECT * FROM saures_pilot.products WHERE id=${i}${lock?Prisma.sql` FOR SHARE`:Prisma.empty}`;if(!p)throw new NotFoundException();return p;
}
async function priceRows(t:T,products:bigint[],cols:bigint[],lock=false){
 if(!products.length||!cols.length)return [];
 return t.$queryRaw<PriceRow[]>`SELECT ${priceFields} FROM saures_pilot.pilot_catalog_prices WHERE product_id IN (${Prisma.join([...new Set(products)])}) AND column_id IN (${Prisma.join([...new Set(cols)])}) ORDER BY product_id,column_id${lock?Prisma.sql` FOR UPDATE`:Prisma.empty}`;
}
function priceMap(rows:PriceRow[]){return new Map(rows.map(p=>[String(p.product_id)+'/'+String(p.column_id),priceDto(p)]))}
function rowPrices(p:bigint,defs:Column[],map:Map<string,Price>){return defs.map(c=>map.get(String(p)+'/'+c.id)??emptyPrice(c.id))}
function historyDto(h:HistoryRow){
 const before=snapshot(h.before_value),after=snapshot(h.after_value),column_id=String(h.column_id);
 if(before.column_id!==column_id||after.column_id!==column_id||BigInt(after.revision)!==BigInt(before.revision)+1n)throw conflict();
 return {id:String(h.id),column_id,column_revision:String(h.column_revision),column_label:h.column_label,currency:h.currency,vat_mode:h.vat_mode,vat_rate:h.vat_rate,action:h.action,before,after,actor_id:String(h.actor_id),batch_id:h.batch_id===null?null:String(h.batch_id),created_at:h.created_at.toISOString()};
}
// Both source and snapshots are already validated; append a single new revision
// and immutable history in the same transaction. Absence after rollback is a
// tombstone, not deletion or a reusable revision zero.
async function writePrice(t:T,r:Request,pid:bigint,c:Column,before:Price,wanted:Price,action:HistoryRow['action'],batch:bigint|null){
 if(before.column_id!==c.id||wanted.column_id!==c.id||wanted.revision!==before.revision||BigInt(before.revision)>=9223372036854775807n)throw conflict();
 if(priceEquals(before,wanted))return before;
 const ci=BigInt(c.id),expected=BigInt(before.revision),last=wanted.last_batch_id===null?null:BigInt(wanted.last_batch_id);
 const rows=expected===0n?await t.$queryRaw<PriceRow[]>`INSERT INTO saures_pilot.pilot_catalog_prices(product_id,column_id,amount,effective_date,source_kind,source_label,source_column,last_batch_id,updated_by)
  VALUES (${pid},${ci},${wanted.amount},${wanted.effective_date}::date,${wanted.source_kind},${wanted.source_label},${wanted.source_column},${last},${r.actor.id}) ON CONFLICT(product_id,column_id) DO NOTHING RETURNING ${priceFields}`:
  await t.$queryRaw<PriceRow[]>`UPDATE saures_pilot.pilot_catalog_prices SET amount=${wanted.amount},effective_date=${wanted.effective_date}::date,source_kind=${wanted.source_kind},source_label=${wanted.source_label},source_column=${wanted.source_column},last_batch_id=${last},revision=revision+1,updated_by=${r.actor.id},updated_at=now() WHERE product_id=${pid} AND column_id=${ci} AND revision=${expected} RETURNING ${priceFields}`;
 if(rows.length!==1)throw conflict();const after=priceDto(rows[0]);if(BigInt(after.revision)!==expected+1n||!priceEquals(after,{...wanted,revision:String(expected+1n)}))throw conflict();
 if(await t.$executeRaw`INSERT INTO saures_pilot.pilot_catalog_price_history(product_id,column_id,action,before_value,after_value,column_revision,column_label,currency,vat_mode,vat_rate,actor_id,batch_id)
  VALUES (${pid},${ci},${action},${JSON.stringify(before)}::jsonb,${JSON.stringify(after)}::jsonb,${BigInt(c.revision)},${c.label},${c.currency},${c.vat_mode},${c.vat_rate},${r.actor.id},${batch})`!==1)throw conflict();
 return after;
}
async function preview(t:T,source:Source,lock:boolean){
 const defs=(await selectedColumns(t,source.columns.map(c=>BigInt(c.column_id)),lock)).map(colDto);
 if(source.columns.some(m=>!defs.some(c=>c.id===m.column_id&&c.active&&c.revision===m.column_revision)))throw conflict();
 const skus=[...new Set(source.rows.map(r=>r.sku))];
 const found=await t.$queryRaw<{requested_sku:string;id:bigint;sku:string;name:string;active:bigint}[]>`SELECT r.sku AS requested_sku,p.id,p.sku,p.name,p.active FROM saures_pilot.products p
  JOIN (VALUES ${Prisma.join(skus.map(s=>Prisma.sql`(${s}::text)`))}) r(sku) ON lower(p.sku)=lower(r.sku) ORDER BY p.id,r.sku${lock?Prisma.sql` FOR SHARE OF p`:Prisma.empty}`;
 const matches:ProductMatch[]=found.map(p=>({requested_sku:p.requested_sku,id:String(p.id),sku:p.sku,name:p.name,active:p.active===1n}));
 const prices=priceMap(await priceRows(t,found.map(p=>p.id),defs.map(c=>BigInt(c.id)),lock));
 return {plan:buildPlan(source,defs,matches,prices,today()),defs};
}
@Controller('api/pilot/catalog/pricing') @UseGuards(AuthGuard)
export class CatalogPricingController{
 constructor(private readonly db:Database){}
 @Get('columns') async listColumns(@Req() r:Request){return transaction(this.db,r,false,async t=>(await columns(t,false)).map(colDto))}
 @Post('columns') async createColumn(@Req() r:Request,@Body() body:unknown){
  staff(r,true);const x=parse(()=>columnConfig(body));
  return transaction(this.db,r,true,async t=>{
   const [c]=await t.$queryRaw<ColumnRow[]>`INSERT INTO saures_pilot.pilot_catalog_price_columns(code,label,currency,vat_mode,vat_rate) VALUES (${x.code},${x.label},${x.currency},${x.vat_mode},${x.vat_rate}) ON CONFLICT(code) DO NOTHING RETURNING ${columnFields}`;
   if(!c)throw conflict();await audit(t,r,'catalog.price.column.create',c.id);return colDto(c);
  });
 }
 @Patch('columns/:id') async updateColumn(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>bigint(raw)),x=parse(()=>exact(body,['revision','label'])),expected=parse(()=>rev(x.revision)),label=parse(()=>columnLabel(x.label));
  return transaction(this.db,r,true,async t=>{
   const c=await column(t,i,'update');if(!c.active||c.revision!==expected)throw conflict();if(c.label===label)return colDto(c);
   const [next]=await t.$queryRaw<ColumnRow[]>`UPDATE saures_pilot.pilot_catalog_price_columns SET label=${label},revision=revision+1 WHERE id=${i} AND revision=${expected} AND active RETURNING ${columnFields}`;
   if(!next)throw conflict();await audit(t,r,'catalog.price.column.update',i);return colDto(next);
  });
 }
 private async lifecycle(r:Request,raw:string,body:unknown,active:boolean){
  staff(r,true);const i=parse(()=>bigint(raw)),x=parse(()=>exact(body,['revision'])),expected=parse(()=>rev(x.revision));
  return transaction(this.db,r,true,async t=>{
   const c=await column(t,i,'update');if(c.revision!==expected||c.active===active)throw conflict();
   const [next]=await t.$queryRaw<ColumnRow[]>`UPDATE saures_pilot.pilot_catalog_price_columns SET active=${active},revision=revision+1 WHERE id=${i} AND revision=${expected} AND active=${!active} RETURNING ${columnFields}`;
   if(!next)throw conflict();await audit(t,r,active?'catalog.price.column.restore':'catalog.price.column.archive',i);return colDto(next);
  });
 }
 @Post('columns/:id/archive') @HttpCode(200) archiveColumn(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.lifecycle(r,raw,body,false)}
 @Post('columns/:id/restore') @HttpCode(200) restoreColumn(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){return this.lifecycle(r,raw,body,true)}
 @Get('products') async products(@Req() r:Request,@Query('page') rawPage:unknown,@Query('q') rawQ:unknown,@Query('active') rawActive:unknown,@Query('price_column_id') rawColumn:unknown,@Query('price_min') rawMin:unknown,@Query('price_max') rawMax:unknown,@Query('sort') rawSort:unknown){
  staff(r);const p=parse(()=>page(rawPage)),q=parse(()=>boundedText(rawQ??'',100,true).trim()),ci=rawColumn===undefined?null:parse(()=>bigint(rawColumn)),min=rawMin===undefined?null:parse(()=>priceAmount(rawMin)),max=rawMax===undefined?null:parse(()=>priceAmount(rawMax)),sort=rawSort??'id';
  if((rawActive!==undefined&&rawActive!=='1')||!['id','price_asc','price_desc'].includes(String(sort))||typeof sort!=='string'||(ci===null&&(min!==null||max!==null||sort!=='id'))||(min!==null&&max!==null&&priceUnits(min)>priceUnits(max)))throw new BadRequestException();
  return transaction(this.db,r,false,async t=>{
   const defs=(await columns(t,true)).map(colDto);if(ci!==null&&!defs.some(c=>c.id===String(ci)))throw conflict();
   const order=sort==='id'?Prisma.sql`p.id ASC`:sort==='price_asc'?Prisma.sql`v.amount::numeric ASC NULLS LAST,p.id ASC`:Prisma.sql`v.amount::numeric DESC NULLS LAST,p.id ASC`;
   const rows=await t.$queryRaw<Product[]>`SELECT p.* FROM saures_pilot.products p LEFT JOIN saures_pilot.pilot_catalog_prices v ON v.product_id=p.id AND v.column_id=${ci}
    WHERE (${rawActive===undefined} OR p.active=1) AND (${q==='' } OR strpos(lower(p.sku),lower(${q}))>0 OR strpos(lower(p.name),lower(${q}))>0 OR strpos(lower(p.category),lower(${q}))>0)
    AND (${min===null} OR v.amount::numeric>=${min}::numeric) AND (${max===null} OR v.amount::numeric<=${max}::numeric) ORDER BY ${order} OFFSET ${(p-1)*50} LIMIT 51`;
   const visible=rows.slice(0,50),map=priceMap(await priceRows(t,visible.map(p=>p.id),defs.map(c=>BigInt(c.id))));
   return {columns:defs,rows:visible.map(p=>({product:transport(p),prices:rowPrices(p.id,defs,map)})),has_more:rows.length>50,page:String(p)};
  });
 }
 @Get('products/:id') async detail(@Req() r:Request,@Param('id') raw:string){
  staff(r);const i=parse(()=>bigint(raw));return transaction(this.db,r,false,async t=>{
   const p=await product(t,i),defs=(await columns(t,true)).map(colDto),map=priceMap(await priceRows(t,[i],defs.map(c=>BigInt(c.id))));return {product:transport(p),columns:defs,prices:rowPrices(i,defs,map)};
  });
 }
 @Put('products/:id/prices/:columnId') async manual(@Req() r:Request,@Param('id') raw:string,@Param('columnId') rawC:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>bigint(raw)),ci=parse(()=>bigint(rawC)),x=parse(()=>manualValue(body));
  return transaction(this.db,r,true,async t=>{
   const c=colDto(await column(t,ci,'share')),p=await product(t,i,true);
   if(!c.active||c.revision!==x.column_revision||p.active!==1n||x.amount!==null&&(c.vat_mode==='unknown'||x.effective_date!>today()))throw conflict();
   const [row]=await priceRows(t,[i],[ci],true),before=row?priceDto(row):emptyPrice(c.id);if(before.revision!==x.price_revision)throw conflict();
   const wanted:Price=x.amount===null?{...emptyPrice(c.id),revision:before.revision}:{column_id:c.id,amount:x.amount,effective_date:x.effective_date,source_kind:'manual',source_label:x.source_label,source_column:null,last_batch_id:null,revision:before.revision};
   const after=await writePrice(t,r,i,c,before,wanted,'manual',null);if(after.revision!==before.revision)await audit(t,r,'catalog.price.manual',i);return after;
  });
 }
 @Get('products/:id/history') async history(@Req() r:Request,@Param('id') raw:string,@Query('page') rawPage:unknown,@Query('column_id') rawC:unknown){
  staff(r);const i=parse(()=>bigint(raw)),p=parse(()=>page(rawPage)),ci=rawC===undefined?null:parse(()=>bigint(rawC));
  return transaction(this.db,r,false,async t=>{
   await product(t,i);if(ci!==null)await column(t,ci);
   const rows=await t.$queryRaw<HistoryRow[]>`SELECT ${historyFields} FROM saures_pilot.pilot_catalog_price_history WHERE product_id=${i} AND (${ci===null} OR column_id=${ci}) ORDER BY id DESC OFFSET ${(p-1)*50} LIMIT 51`;
   return {rows:rows.slice(0,50).map(historyDto),has_more:rows.length>50,page:String(p)};
  });
 }
 @Post('imports/preflight') @HttpCode(200) async preflight(@Req() r:Request,@Body() body:unknown){
  staff(r,true);const source=parse(()=>importSource(body));return transaction(this.db,r,true,async t=>(await preview(t,source,false)).plan);
 }
 @Post('imports/apply') @HttpCode(200) async apply(@Req() r:Request,@Body() body:unknown){
  staff(r,true);const x=parse(()=>exact(body,['request_id','plan_hash','source'])),request_id=parse(()=>requestUuid(x.request_id)),plan_hash=parse(()=>digest(x.plan_hash)),source=parse(()=>importSource(x.source)),request_hash=hash(source);
  if(source.source_mode!=='synthetic')throw conflict();
  return transaction(this.db,r,true,async t=>{
   const [previous]=await t.$queryRaw<BatchRow[]>`SELECT ${batchFields} FROM saures_pilot.pilot_catalog_import_batches WHERE actor_id=${r.actor.id} AND request_id=${request_id} FOR UPDATE`;
   if(previous){if(previous.request_hash!==request_hash||previous.plan_hash!==plan_hash)throw conflict();return batchDto(previous)}
   const {plan,defs}=await preview(t,source,true);if(!plan.can_apply||plan.plan_hash!==plan_hash)throw conflict();
   const [batch]=await t.$queryRaw<BatchRow[]>`INSERT INTO saures_pilot.pilot_catalog_import_batches(actor_id,request_id,request_hash,plan_hash,source_label,source_date,changed_count,status) VALUES (${r.actor.id},${request_id},${request_hash},${plan_hash},${source.source_label},${source.effective_date}::date,${plan.summary.changes},'applied') ON CONFLICT(actor_id,request_id) DO NOTHING RETURNING ${batchFields}`;
   if(!batch)throw conflict();let changed=0;
   for(const row of plan.rows)for(const price of row.prices)if(price.status==='change'){
    const c=defs.find(c=>c.id===price.column_id),before=price.current;
    if(!row.product_id||!c||!before||price.amount===null)throw conflict();
    const wanted:Price={column_id:c.id,amount:price.amount,effective_date:source.effective_date,source_kind:'synthetic_import',source_label:source.source_label,source_column:price.source_column,last_batch_id:String(batch.id),revision:before.revision};
    const after=await writePrice(t,r,BigInt(row.product_id),c,before,wanted,'import',batch.id);if(after.revision===before.revision)throw conflict();changed++;
   }
   if(changed!==batch.changed_count)throw conflict();await audit(t,r,'catalog.price.import.apply',batch.id);return batchDto(batch);
  });
 }
 // A preflight with missing SKUs remains held. Draft materialization records
 // only the NEW_CANDIDATE subset and never writes catalog products or prices.
 @Post('imports/draft-candidates') @HttpCode(200) async materializeDraft(@Req() r:Request,@Body() body:unknown){
  staff(r,true);const x=parse(()=>exact(body,['request_id','plan_hash','source'])),request_id=parse(()=>requestUuid(x.request_id)),
   plan_hash=parse(()=>digest(x.plan_hash)),source=parse(()=>importSource(x.source)),request_hash=hash(source);
  if(source.source_mode!=='synthetic')throw conflict();
  return transaction(this.db,r,true,async t=>{
   const [previous]=await t.$queryRaw<DraftBatchRow[]>`SELECT ${draftFields} FROM saures_pilot.pilot_catalog_product_draft_batches WHERE actor_id=${r.actor.id} AND request_id=${request_id} FOR UPDATE`;
   if(previous){if(previous.request_hash!==request_hash||previous.plan_hash!==plan_hash)throw conflict();return draftDto(previous)}
   const {plan,defs}=await preview(t,source,true);if(plan.plan_hash!==plan_hash)throw conflict();
   let candidates;try{candidates=createDraftCandidates(source,plan,defs)}catch{throw conflict()}
   const ignored=source.rows.length-candidates.length;
   const [created]=await t.$queryRaw<DraftBatchRow[]>`INSERT INTO saures_pilot.pilot_catalog_product_draft_batches(actor_id,request_id,request_hash,plan_hash,source_label,source_date,candidate_count,ignored_existing_rows,candidates)
    VALUES (${r.actor.id},${request_id},${request_hash},${plan_hash},${source.source_label},${source.effective_date}::date,${candidates.length},${ignored},${JSON.stringify(candidates)}::jsonb)
    ON CONFLICT(actor_id,request_id) DO NOTHING RETURNING ${draftFields}`;
   if(!created)throw conflict();await audit(t,r,'catalog.product.draft.create',created.id);return draftDto(created);
  });
 }
 @Get('imports/drafts') async drafts(@Req() r:Request,@Query('page') rawPage:unknown){
  staff(r,true);const p=parse(()=>page(rawPage));return transaction(this.db,r,true,async t=>{
   const rows=await t.$queryRaw<DraftBatchRow[]>`SELECT ${draftFields} FROM saures_pilot.pilot_catalog_product_draft_batches ORDER BY id DESC OFFSET ${(p-1)*50} LIMIT 51`;
   const visible=rows.slice(0,50),ids=visible.map(d=>d.id);
   const promotions=ids.length?await t.$queryRaw<PromotionRow[]>`SELECT ${promotionFields} FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE draft_id IN (${Prisma.join(ids)}) ORDER BY id`:[];
   const archives=promotions.length?await t.$queryRaw<ArchiveRow[]>`SELECT ${archiveFields} FROM saures_pilot.pilot_catalog_product_promotion_archives WHERE promotion_id IN (${Prisma.join(promotions.map(pr=>pr.id))})`:[];
   return {rows:visible.map(d=>({...draftDto(d),promotions:promotions.filter(pr=>pr.draft_id===d.id).map(pr=>promotionDto(pr,archives.find(a=>a.promotion_id===pr.id)??null))})),has_more:rows.length>50,page:String(p)};
  });
 }
 // Explicit synthetic promotion; the admin must supply every legacy field.
 // The original candidate snapshot and price column revisions are revalidated
 // before inserting product, price batch, every price/history row and receipt.
 @Post('imports/drafts/:id/promote') @HttpCode(200) async promoteDraft(@Req() r:Request,@Param('id') raw:unknown,@Body() body:unknown){
  staff(r,true);const draft_id=parse(()=>bigint(raw)),x=parse(()=>exact(body,['request_id','sku','plan_hash','confirm_synthetic','legacy_base'])),
   request_id=parse(()=>requestUuid(x.request_id)),plan_hash=parse(()=>digest(x.plan_hash)),sku=parse(()=>boundedText(x.sku,100));
  if(x.confirm_synthetic!==true||!sku.startsWith('DEMO-')||sku.length<=5||sku!==sku.trim())throw new BadRequestException('Требуется явное подтверждение синтетической записи');
  const legacy=parse(()=>{const b=exact(x.legacy_base,['retail','dealer','stock','active']);
   if(b.active!=='1'||['retail','dealer','stock'].some(k=>typeof b[k]!=='string'||!/^(0|[1-9][0-9]{0,18})$/.test(b[k] as string)))throw Error('legacy');
   return {retail:b.retail as string,dealer:b.dealer as string,stock:b.stock as string,active:'1'};
  });
  const request_hash=hash({draft_id:String(draft_id),sku,plan_hash,confirm_synthetic:true,legacy});
  return transaction(this.db,r,true,async t=>{
   // This one operation uses READ COMMITTED and a short table DML fence.
   // Existing catalog CRUD can insert case variants and has exact-SKU unique
   // constraints only. Re-preflight AFTER the fence sees all committed product
   // changes while concurrent product writes wait. Fixed table/timeout, no I/O.
   await t.$executeRaw`SET LOCAL lock_timeout='2s'`;
   const [old]=await t.$queryRaw<PromotionRow[]>`SELECT ${promotionFields} FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE actor_id=${r.actor.id} AND request_id=${request_id} FOR UPDATE`;
   if(old){if(old.request_hash!==request_hash||old.draft_id!==draft_id||old.candidate_sku!==sku)throw conflict();return promotionDto(old,await archiveReceipt(t,old.id))}
   const [draft]=await t.$queryRaw<DraftBatchRow[]>`SELECT ${draftFields} FROM saures_pilot.pilot_catalog_product_draft_batches WHERE id=${draft_id} FOR UPDATE`;
   if(!draft)throw new NotFoundException();if(draft.plan_hash!==plan_hash)throw conflict();
   const dto=draftDto(draft),candidate=dto.candidates.find(c=>c.sku===sku);if(!candidate)throw new NotFoundException();
   if((await t.$queryRaw<PromotionRow[]>`SELECT ${promotionFields} FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE draft_id=${draft_id} AND candidate_sku=${sku}`).length)throw conflict();
   await t.$executeRaw`LOCK TABLE saures_pilot.products IN SHARE ROW EXCLUSIVE MODE`;
   const source=parse(()=>importSource({source_mode:'synthetic',source_label:draft.source_label,effective_date:draft.source_date,
    columns:candidate.prices.map(p=>({source_column:p.source_column,column_id:p.column_id,column_revision:p.column_revision})),
    rows:[{sku:candidate.sku,name:candidate.name,category:candidate.category,prices:candidate.prices.map(p=>p.amount)}]}));
   const {plan,defs}=await preview(t,source,true);
   let current;try{current=createDraftCandidates(source,plan,defs)}catch{throw conflict()}
   if(current.length!==1||hash(current[0])!==hash(candidate))throw conflict();
   const nonblank=candidate.prices.filter(p=>p.amount!==null);
   if(!nonblank.length||draft.source_date>today())throw conflict();
   const productData=parse(()=>productInput({sku:candidate.sku,name:candidate.name,category:candidate.category,...legacy}));
   if(productData.sku!==candidate.sku||productData.name!==candidate.name||productData.category!==candidate.category||productData.active!==1n)throw conflict();
   // Product creation and price writes are one transaction. Explicit legacy
   // prices/stock are synthetic values supplied by the administrator, not defaults.
   const created=await t.product.create({data:productData});
   const [batch]=await t.$queryRaw<BatchRow[]>`INSERT INTO saures_pilot.pilot_catalog_import_batches(actor_id,request_id,request_hash,plan_hash,source_label,source_date,changed_count,status)
    VALUES (${r.actor.id},${request_id},${request_hash},${plan.plan_hash},${draft.source_label},${draft.source_date}::date,${nonblank.length},'applied')
    ON CONFLICT(actor_id,request_id) DO NOTHING RETURNING ${batchFields}`;
   if(!batch)throw conflict();
   for(const p of nonblank){
    const c=defs.find(d=>d.id===p.column_id);if(!c||p.amount===null)throw conflict();
    const before=emptyPrice(c.id),wanted:Price={...before,amount:p.amount,effective_date:draft.source_date,source_kind:'synthetic_import',
     source_label:draft.source_label,source_column:p.source_column,last_batch_id:String(batch.id)};
    const after=await writePrice(t,r,created.id,c,before,wanted,'import',batch.id);
    if(after.revision!=='1')throw conflict();
   }
   const [receipt]=await t.$queryRaw<PromotionRow[]>`INSERT INTO saures_pilot.pilot_catalog_product_draft_promotions(draft_id,candidate_sku,actor_id,request_id,request_hash,product_id,price_batch_id)
    VALUES (${draft_id},${sku},${r.actor.id},${request_id},${request_hash},${created.id},${batch.id}) ON CONFLICT DO NOTHING RETURNING ${promotionFields}`;
   if(!receipt)throw conflict();await audit(t,r,'product.create',created.id);await audit(t,r,'catalog.product.draft.promote',receipt.id);
   return promotionDto(receipt);
  },Prisma.TransactionIsolationLevel.ReadCommitted);
 }
 @Get('imports/drafts/:id/promotions/:promotionId/archive-preview')
 async archivePreview(@Req() r:Request,@Param('id') raw:unknown,@Param('promotionId') rawPromotion:unknown){
  staff(r,true);const draft_id=parse(()=>bigint(raw)),promotion_id=parse(()=>bigint(rawPromotion));
  return transaction(this.db,r,true,async t=>archivePlan(t,await promotion(t,draft_id,promotion_id)));
 }
 @Post('imports/drafts/:id/promotions/:promotionId/archive') @HttpCode(200)
 async archivePromotion(@Req() r:Request,@Param('id') raw:unknown,@Param('promotionId') rawPromotion:unknown,@Body() body:unknown){
  staff(r,true);const draft_id=parse(()=>bigint(raw)),promotion_id=parse(()=>bigint(rawPromotion)),x=parse(()=>exact(body,['request_id','archive_hash','confirm_archive'])),
   request_id=parse(()=>requestUuid(x.request_id)),archive_hash=parse(()=>digest(x.archive_hash));
  if(x.confirm_archive!==true)throw new BadRequestException('Требуется явное подтверждение архивации');
  const request_hash=hash({draft_id:String(draft_id),promotion_id:String(promotion_id),archive_hash,confirm_archive:true});
  return transaction(this.db,r,true,async t=>{
   await t.$executeRaw`SET LOCAL lock_timeout='2s'`;
   const p=await promotion(t,draft_id,promotion_id,true);
   const [key]=await t.$queryRaw<ArchiveRow[]>`SELECT ${archiveFields} FROM saures_pilot.pilot_catalog_product_promotion_archives WHERE actor_id=${r.actor.id} AND request_id=${request_id} FOR UPDATE`;
   if(key){
    if(key.promotion_id!==p.id||key.request_hash!==request_hash||key.archive_hash!==archive_hash)throw archiveConflict();
    if((await archivePlan(t,p,true)).status!=='archived')throw archiveConflict();
    return promotionDto(p,key);
   }
   if(await archiveReceipt(t,p.id,true))throw archiveConflict();
   // Reference guards lock the product (even generic mappings without FKs).
   // READ COMMITTED observes references committed before the row lock;
   // later writers wait and then see the immutable archive receipt.
   await t.$executeRaw`LOCK TABLE saures_pilot.products IN SHARE ROW EXCLUSIVE MODE`;
   const plan=await archivePlan(t,p,true);
   if(!plan.can_archive||plan.archive_hash!==archive_hash)throw archiveConflict();
   const [saved]=await t.$queryRaw<Product[]>`UPDATE saures_pilot.products SET active=0 WHERE id=${p.product_id} AND active=1 RETURNING *`;
   if(!saved||!sameSnapshot({...plan.product,active:'0'},productSnapshot(saved)))throw archiveConflict();
   const [receipt]=await t.$queryRaw<ArchiveRow[]>`INSERT INTO saures_pilot.pilot_catalog_product_promotion_archives(promotion_id,actor_id,request_id,request_hash,archive_hash,product_snapshot)
    VALUES (${p.id},${r.actor.id},${request_id},${request_hash},${archive_hash},${JSON.stringify(productSnapshot(saved))}::jsonb) ON CONFLICT DO NOTHING RETURNING ${archiveFields}`;
   if(!receipt)throw archiveConflict();
   await audit(t,r,'catalog.product.draft.archive',p.id);return promotionDto(p,receipt);
  },Prisma.TransactionIsolationLevel.ReadCommitted);
 }
 @Get('imports') async imports(@Req() r:Request,@Query('page') rawPage:unknown){
  staff(r,true);const p=parse(()=>page(rawPage));return transaction(this.db,r,true,async t=>{
   const rows=await t.$queryRaw<BatchRow[]>`SELECT ${batchFields} FROM saures_pilot.pilot_catalog_import_batches ORDER BY id DESC OFFSET ${(p-1)*50} LIMIT 51`;
   const visible=rows.slice(0,50),ids=visible.map(b=>b.id);
   const linked=ids.length?await t.$queryRaw<{price_batch_id:bigint}[]>`SELECT price_batch_id FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE price_batch_id IN (${Prisma.join(ids)})`:[];
   const promoted=new Set(linked.map(x=>x.price_batch_id));
   return {rows:visible.map(b=>batchDto(b,!promoted.has(b.id))),has_more:rows.length>50,page:String(p)};
  });
 }
 @Post('imports/:id/rollback') @HttpCode(200) async rollback(@Req() r:Request,@Param('id') raw:string,@Body() body:unknown){
  staff(r,true);const i=parse(()=>bigint(raw)),x=parse(()=>exact(body,['revision'])),expected=parse(()=>rev(x.revision));
  return transaction(this.db,r,true,async t=>{
   const [batch]=await t.$queryRaw<BatchRow[]>`SELECT ${batchFields} FROM saures_pilot.pilot_catalog_import_batches WHERE id=${i} FOR UPDATE`;
   if((await t.$queryRaw<{id:bigint}[]>`SELECT id FROM saures_pilot.pilot_catalog_product_draft_promotions WHERE price_batch_id=${i}`).length)throw new ConflictException({statusCode:409,code:'CATALOG_PRODUCT_PROMOTION_NOT_REVERSIBLE',message:'Создание товара нельзя отменить откатом цен'});
   if(!batch)throw new NotFoundException();if(batch.status==='rolled_back'){if(expected!==batch.revision&&expected!==batch.revision-1n)throw conflict();return batchDto(batch)}
   if(batch.status!=='applied'||batch.revision!==expected||batch.changed_count<1||batch.changed_count>500)throw conflict();
   const history=await t.$queryRaw<HistoryRow[]>`SELECT ${historyFields} FROM saures_pilot.pilot_catalog_price_history WHERE batch_id=${i} AND action='import' ORDER BY product_id,column_id,id LIMIT 501`;
   if(history.length!==batch.changed_count||new Set(history.map(h=>String(h.product_id)+'/'+String(h.column_id))).size!==history.length)throw conflict();
   const defs=(await selectedColumns(t,history.map(h=>h.column_id),true)).map(colDto),products=[...new Set(history.map(h=>h.product_id))];
   const locked=await t.$queryRaw<{id:bigint;active:bigint}[]>`SELECT id,active FROM saures_pilot.products WHERE id IN (${Prisma.join(products)}) ORDER BY id FOR SHARE`;if(locked.length!==products.length||locked.some(p=>p.active!==1n))throw conflict();
   const current=priceMap(await priceRows(t,products,defs.map(c=>BigInt(c.id)),true));
   const changes=history.map(h=>{
    const dto=historyDto(h),c=defs.find(c=>c.id===dto.column_id),now=current.get(String(h.product_id)+'/'+dto.column_id);
    if(!c||!c.active||c.revision!==dto.column_revision||!now||!priceEquals(now,dto.after)||dto.after.source_kind!=='synthetic_import'||dto.after.last_batch_id!==String(i)||dto.after.amount===null)throw conflict();
    return {pid:h.product_id,c,now,wanted:{...dto.before,revision:now.revision}};
   });
   for(const ch of changes){const after=await writePrice(t,r,ch.pid,ch.c,ch.now,ch.wanted,'rollback',i);if(after.revision===ch.now.revision)throw conflict()}
   const [done]=await t.$queryRaw<BatchRow[]>`UPDATE saures_pilot.pilot_catalog_import_batches SET status='rolled_back',revision=revision+1,rolled_back_at=now(),rolled_back_by=${r.actor.id} WHERE id=${i} AND revision=${expected} AND status='applied' RETURNING ${batchFields}`;
   if(!done)throw conflict();await audit(t,r,'catalog.price.import.rollback',i);return batchDto(done);
  });
 }
}
