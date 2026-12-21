import {isId,nextRevision} from './custom-fields-data';
import {money,nonnegative,readBoard,validVat,date,type Column,type Price,type Board,type VatMode} from './catalog-pricing-data';
export const MAX_MINOR=10000000000000n;
// R25 prices are exact major currency decimals; an eligible RUB line must be
// exactly representable in integer kopecks, with no silent rounding of prices.
export function exactMinor(amount:unknown):string|null{
 if(!money(amount))return null;
 const [whole,fraction='']=amount.split('.');
 if(/[1-9]/.test(fraction.slice(2)))return null;
 const n=BigInt(whole)*100n+BigInt(fraction.slice(0,2).padEnd(2,'0'));
 return n<=MAX_MINOR?n.toString():null;
}
export function eligiblePrice(column:Column,price:Price):boolean{
 return column.active&&column.currency==='RUB'&&knownVat(column.vat_mode,column.vat_rate)&&column.id===price.column_id&&isId(price.revision)&&price.amount!==null&&exactMinor(price.amount)!==null;
}
export function lineMinor(unit:string,quantity:string,discountBp:string):string|null{
 if(!nonnegative(unit)||BigInt(unit)>MAX_MINOR||!validQuantity(quantity)||!validDiscount(discountBp))return null;
 const line=(BigInt(unit)*BigInt(quantity)*(10000n-BigInt(discountBp))+5000n)/10000n;
 return line<=MAX_MINOR?line.toString():null;
}
export function readPicker(raw:unknown,page:number):Board|null{
 const board=readBoard(raw,page);
 if(!board||board.rows.some(r=>r.product.active!=='1'))return null;
 return board;
}
export const validQuantity=(v:unknown):v is string=>nonnegative(v)&&BigInt(v)>=1n&&BigInt(v)<=1000000n;
export const validDiscount=(v:unknown):v is string=>nonnegative(v)&&BigInt(v)<=10000n;
export const validMinor=(v:unknown):v is string=>nonnegative(v)&&BigInt(v)<=MAX_MINOR;
export function percentToBp(v:string):string|null{
 if(!/^(0|[1-9][0-9]{0,2})(\.[0-9]{1,2})?$/.test(v))return null;
 const [whole,fraction='']=v.split('.'),bp=BigInt(whole)*100n+BigInt(fraction.padEnd(2,'0'));return bp<=10000n?bp.toString():null;
}
export const minorToMajor=(v:string)=>{const n=BigInt(v);return (n/100n).toString()+'.'+(n%100n).toString().padStart(2,'0')};
export const bpToPercent=minorToMajor;
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const exact=(v:Record<string,unknown>,keys:string[])=>Object.keys(v).length===keys.length&&keys.every(k=>Object.hasOwn(v,k));
const text=(v:unknown,max:number):v is string=>typeof v==='string'&&v.trim().length>0&&v.length<=max&&!/[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v);
export const productIdentityEligible=(p:Record<string,string|null>)=>text(p.sku,100)&&text(p.name,250);
const revision=(v:unknown):v is string=>v==='0'||isId(v);
const iso=(v:unknown):v is string=>typeof v==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(v)&&Number.isFinite(Date.parse(v))&&new Date(v).toISOString()===v;
type KnownVat=Exclude<VatMode,'unknown'>;
export function knownVat(mode:unknown,rate:unknown):mode is KnownVat{return mode!=='unknown'&&validVat(mode,rate)&&(mode==='none'?rate===null:rate!==null)}
export type Snapshot={kind:'product'|'service';product_id:string|null;column_id:string|null;sku:string|null;name:string;column_code:string|null;column_label:string|null;currency:'RUB';vat_mode:KnownVat;vat_rate:string|null;source_amount:string;unit_minor:string;source_kind:'manual'|'synthetic_import'|'manual_service';source_label:string|null;source_column:string|null;effective_date:string|null;last_batch_id:string|null;column_revision:string|null;price_revision:string|null};
export type MutableLine={quantity:string;discount_bp:string;override_unit_minor:string|null;override_reason:string|null};
export type Line=MutableLine&{id:string;kind:'product'|'service';product_id:string|null;column_id:string|null;snapshot:Snapshot;unit_minor:string;line_total_minor:string};
export type DealItems={deal_id:string;revision:string;total_minor:string;legacy_amount:string;managed:boolean;amount_matches:boolean;editable:boolean;vat_basis:KnownVat|null;items:Line[]};
export type ProductCommand=MutableLine&{revision:string;kind:'product';product_id:string;column_id:string;column_revision:string;price_revision:string};
export type ServiceCommand=MutableLine&{revision:string;kind:'service';name:string;unit_amount:string;vat_mode:KnownVat;vat_rate:string|null};
export type CreateCommand=ProductCommand|ServiceCommand;
export type EditCommand=MutableLine&{revision:string};
export type HistoryState={revision:string;total_minor:string;legacy_amount:string;managed:boolean;item:Line|null};
export type HistoryEvent={id:string;item_id:string|null;action:'create'|'update'|'remove'|'adopt';set_revision:string;actor_id:string;before:HistoryState;after:HistoryState;created_at:string};
const same=(a:unknown,b:unknown)=>JSON.stringify(a)===JSON.stringify(b);
export function validMutable(v:MutableLine){
 return validQuantity(v.quantity)&&validDiscount(v.discount_bp)&&(v.override_unit_minor===null&&v.override_reason===null||validMinor(v.override_unit_minor)&&text(v.override_reason,500));
}
export function readSnapshot(v:unknown):Snapshot|null{
 if(!object(v)||!exact(v,['kind','product_id','column_id','sku','name','column_code','column_label','currency','vat_mode','vat_rate','source_amount','unit_minor','source_kind','source_label','source_column','effective_date','last_batch_id','column_revision','price_revision'])||v.currency!=='RUB'||!knownVat(v.vat_mode,v.vat_rate)||!validMinor(v.unit_minor)||exactMinor(v.source_amount)!==v.unit_minor||typeof v.name!=='string'||!v.name.trim())return null;
 if(v.kind==='service'){
  if([v.product_id,v.column_id,v.sku,v.column_code,v.column_label,v.source_label,v.source_column,v.effective_date,v.last_batch_id,v.column_revision,v.price_revision].some(x=>x!==null)||v.source_kind!=='manual_service'||!text(v.name,250))return null;
 }else if(v.kind==='product'){
  if(!isId(v.product_id)||!isId(v.column_id)||!text(v.sku,100)||!text(v.name,250)||!text(v.column_code,63)||!text(v.column_label,120)||!isId(v.column_revision)||!isId(v.price_revision)||!date(v.effective_date)||!text(v.source_label,200)||!(v.source_kind==='manual'&&v.source_column===null&&v.last_batch_id===null||v.source_kind==='synthetic_import'&&text(v.source_column,200)&&isId(v.last_batch_id)))return null;
 }else return null;
 return v as Snapshot;
}
export function readLine(v:unknown):Line|null{
 if(!object(v)||!exact(v,['id','kind','product_id','column_id','snapshot','unit_minor','quantity','discount_bp','override_unit_minor','override_reason','line_total_minor'])||!isId(v.id)||!validMinor(v.line_total_minor)||!validMutable(v as unknown as MutableLine))return null;
 const snapshot=readSnapshot(v.snapshot);
 if(!snapshot||v.kind!==snapshot.kind||v.product_id!==snapshot.product_id||v.column_id!==snapshot.column_id||v.unit_minor!==snapshot.unit_minor||lineMinor((v.override_unit_minor??v.unit_minor) as string,v.quantity as string,v.discount_bp as string)!==v.line_total_minor)return null;
 // Normalize key order for exact snapshot/receipt comparisons.
 return {id:v.id,kind:snapshot.kind,product_id:snapshot.product_id,column_id:snapshot.column_id,snapshot,unit_minor:v.unit_minor as string,quantity:v.quantity as string,discount_bp:v.discount_bp as string,override_unit_minor:v.override_unit_minor as string|null,override_reason:v.override_reason as string|null,line_total_minor:v.line_total_minor as string};
}
export function readDealItems(v:unknown,id:string):DealItems|null{
 if(!object(v)||!exact(v,['deal_id','revision','total_minor','legacy_amount','managed','amount_matches','editable','vat_basis','items'])||v.deal_id!==id||!isId(id)||!revision(v.revision)||!validMinor(v.total_minor)||!nonnegative(v.legacy_amount)||typeof v.managed!=='boolean'||typeof v.amount_matches!=='boolean'||v.amount_matches!==(v.total_minor===v.legacy_amount)||v.managed&&!v.amount_matches||typeof v.editable!=='boolean'||!Array.isArray(v.items)||v.items.length>100||v.revision==='0'&&(v.managed||v.items.length!==0)||!(v.vat_basis===null||v.vat_basis==='included'||v.vat_basis==='excluded'||v.vat_basis==='none'))return null;
 const items:Line[]=[],ids=new Set<string>();let total=0n;
 for(const raw of v.items){const l=readLine(raw);if(!l||ids.has(l.id))return null;ids.add(l.id);items.push(l);total+=BigInt(l.line_total_minor)}
 if(total.toString()!==v.total_minor||v.vat_basis!==(items[0]?.snapshot.vat_mode??null)||items.some(x=>x.snapshot.vat_mode!==v.vat_basis))return null;
 return {deal_id:id,revision:v.revision,total_minor:v.total_minor,legacy_amount:v.legacy_amount,managed:v.managed,amount_matches:v.amount_matches,editable:v.editable,vat_basis:v.vat_basis,items};
}
const mutableEqual=(l:Line,c:MutableLine)=>l.quantity===c.quantity&&l.discount_bp===c.discount_bp&&l.override_unit_minor===c.override_unit_minor&&l.override_reason===c.override_reason;
const snapshotEqual=(a:Snapshot,b:Snapshot)=>Object.keys(a).every(k=>a[k as keyof Snapshot]===b[k as keyof Snapshot]);
const lineEqual=(a:Line,b:Line)=>a.id===b.id&&a.kind===b.kind&&a.product_id===b.product_id&&a.column_id===b.column_id&&snapshotEqual(a.snapshot,b.snapshot)&&mutableEqual(a,b)&&a.unit_minor===b.unit_minor&&a.line_total_minor===b.line_total_minor;
function mutationBase(raw:unknown,b:DealItems,adopt=false){const a=readDealItems(raw,b.deal_id);return a&&nextRevision(b.revision,a.revision)&&a.managed===(adopt||b.managed)&&a.editable===b.editable&&(a.managed?a.legacy_amount===a.total_minor:a.legacy_amount===b.legacy_amount)?a:null}
const oldLinesUnchanged=(a:DealItems,b:DealItems,skip?:string)=>b.items.filter(x=>x.id!==skip).every(x=>a.items.some(y=>lineEqual(x,y)));
export type ProductEvidence={product_id:string;column:Column;price:Price;sku:string;name:string};
export function createAck(raw:unknown,b:DealItems,c:CreateCommand,selected?:ProductEvidence):DealItems|null{
 const a=mutationBase(raw,b);if(!a||c.revision!==b.revision||a.items.length!==b.items.length+1||!oldLinesUnchanged(a,b))return null;
 const newLine=a.items.find(x=>!b.items.some(y=>x.id===y.id));if(!newLine||newLine.kind!==c.kind||!mutableEqual(newLine,c))return null;const s=newLine.snapshot;
 if(c.kind==='service')return s.name===c.name&&s.source_amount===c.unit_amount&&s.vat_mode===c.vat_mode&&s.vat_rate===c.vat_rate?a:null;
 if(!selected||s.product_id!==c.product_id||s.column_id!==c.column_id||s.column_revision!==c.column_revision||s.price_revision!==c.price_revision||s.product_id!==selected.product_id||s.sku!==selected.sku||s.name!==selected.name||s.column_code!==selected.column.code||s.column_label!==selected.column.label||s.vat_mode!==selected.column.vat_mode||s.vat_rate!==selected.column.vat_rate||s.source_amount!==selected.price.amount||s.source_kind!==selected.price.source_kind||s.source_label!==selected.price.source_label||s.source_column!==selected.price.source_column||s.effective_date!==selected.price.effective_date||s.last_batch_id!==selected.price.last_batch_id)return null;
 return a;
}
export function editAck(raw:unknown,b:DealItems,id:string,c:EditCommand):DealItems|null{
 const a=mutationBase(raw,b),old=b.items.find(x=>x.id===id),updated=a?.items.find(x=>x.id===id);
 return a&&old&&updated&&c.revision===b.revision&&a.items.length===b.items.length&&oldLinesUnchanged(a,b,id)&&snapshotEqual(old.snapshot,updated.snapshot)&&mutableEqual(updated,c)?a:null;
}
export function removeAck(raw:unknown,b:DealItems,id:string):DealItems|null{
 const a=mutationBase(raw,b);return a&&b.items.some(x=>x.id===id)&&!a.items.some(x=>x.id===id)&&a.items.length===b.items.length-1&&oldLinesUnchanged(a,b,id)?a:null;
}
export function adoptAck(raw:unknown,b:DealItems):DealItems|null{
 const a=mutationBase(raw,b,true);return a&&!b.managed&&b.items.length>0&&a.total_minor===b.total_minor&&a.items.length===b.items.length&&oldLinesUnchanged(a,b)?a:null;
}
function historyState(v:unknown):HistoryState|null{
 if(!object(v)||!exact(v,['revision','total_minor','legacy_amount','managed','item'])||!revision(v.revision)||!validMinor(v.total_minor)||!nonnegative(v.legacy_amount)||typeof v.managed!=='boolean'||v.managed&&v.total_minor!==v.legacy_amount)return null;
 const item=v.item===null?null:readLine(v.item);return v.item!==null&&!item?null:{revision:v.revision,total_minor:v.total_minor,legacy_amount:v.legacy_amount,managed:v.managed,item};
}
export function readHistory(raw:unknown,page:number):{rows:HistoryEvent[];page:string;has_more:boolean}|null{
 if(!object(raw)||!exact(raw,['rows','page','has_more'])||raw.page!==String(page)||typeof raw.has_more!=='boolean'||!Array.isArray(raw.rows)||raw.rows.length>50||raw.has_more&&raw.rows.length!==50)return null;
 const rows:HistoryEvent[]=[];let last:bigint|null=null;
 for(const r of raw.rows){if(!object(r)||!exact(r,['id','item_id','action','set_revision','actor_id','before','after','created_at'])||!isId(r.id)||!isId(r.actor_id)||!isId(r.set_revision)||!iso(r.created_at)||last!==null&&BigInt(r.id)>=last)return null;const b=historyState(r.before),a=historyState(r.after);if(!b||!a||!nextRevision(b.revision,a.revision)||r.set_revision!==a.revision||!(r.action==='adopt'&&r.item_id===null&&!b.item&&!a.item&&!b.managed&&a.managed||r.action==='create'&&isId(r.item_id)&&!b.item&&a.item?.id===r.item_id||r.action==='update'&&isId(r.item_id)&&b.item?.id===r.item_id&&a.item?.id===r.item_id||r.action==='remove'&&isId(r.item_id)&&b.item?.id===r.item_id&&!a.item))return null;last=BigInt(r.id);rows.push({...r,before:b,after:a} as HistoryEvent)}
 return {rows,page:raw.page,has_more:raw.has_more};
}
