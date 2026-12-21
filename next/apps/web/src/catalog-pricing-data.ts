import {isId,nextRevision} from './custom-fields-data';
export const MAX_BIGINT=9223372036854775807n;
export const nonnegative=(v:unknown):v is string=>typeof v==='string'&&/^(0|[1-9][0-9]{0,18})$/.test(v)&&BigInt(v)<=MAX_BIGINT;
const object=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const normalizedInteger=(v:unknown)=>typeof v==='string'&&/^[0-9]{1,19}$/.test(v)&&BigInt(v)<=MAX_BIGINT?BigInt(v).toString():null;
export function legacyProductAck(raw:unknown,expectedId:string|null|undefined,requestBody:unknown){
 if(!object(raw)||!isId(raw.id)||expectedId&&raw.id!==expectedId||!object(requestBody))return false;
 const desired=object(requestBody.data)?requestBody.data:requestBody;
 for(const key of ['sku','name','category'])if(typeof desired[key]!=='string'||raw[key]!==desired[key].trim())return false;
 for(const key of ['retail','dealer','stock','active']){const amount=normalizedInteger(desired[key]);if(amount===null||raw[key]!==amount)return false}
 return true;
}
type Row=Record<string,string|null>;
export type VatMode='included'|'excluded'|'none'|'unknown';
export type Column={id:string;code:string;label:string;currency:string;vat_mode:VatMode;vat_rate:string|null;active:boolean;revision:string};
export type Price={column_id:string;amount:string|null;effective_date:string|null;source_kind:'manual'|'synthetic_import'|null;source_label:string|null;source_column:string|null;last_batch_id:string|null;revision:string};
export type ProductPrices={product:Row;columns:Column[];prices:Price[]};
export type Board={columns:Column[];rows:{product:Row;prices:Price[]}[];has_more:boolean;page:string};
export type PriceHistory={id:string;column_id:string;column_revision:string;column_label:string;currency:string;vat_mode:VatMode;vat_rate:string|null;action:'manual'|'import'|'rollback';before:Price;after:Price;actor_id:string;batch_id:string|null;created_at:string};
export type PriceFilter={column:string;min:string;max:string;sort:'id'|'price_asc'|'price_desc'};
export const initialFilter:PriceFilter={column:'',min:'',max:'',sort:'id'};
const exact=(v:Record<string,unknown>,keys:string[])=>Object.keys(v).length===keys.length&&keys.every(k=>Object.hasOwn(v,k));
const text=(v:unknown,max:number,empty=false):v is string=>typeof v==='string'&&v.length<=max&&(empty||v.trim().length>0)&&!/[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v);
const nullText=(v:unknown,max:number)=>v===null||text(v,max);
export const money=(v:unknown):v is string=>typeof v==='string'&&/^(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?$/.test(v);
export const code=(v:unknown):v is string=>typeof v==='string'&&/^[a-z][a-z0-9_]{0,62}$/.test(v);
const currency=(v:unknown):v is string=>typeof v==='string'&&/^[A-Z]{3}$/.test(v);
export const vatModes=['included','excluded','none','unknown'] as const;
export const vatLabels:Record<VatMode,string>={included:'НДС включён',excluded:'НДС не включён',none:'Без НДС',unknown:'НДС неизвестен'};
export const date=(v:unknown):v is string=>typeof v==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(v)&&v.slice(0,4)!=='0000'&&Number.isFinite(Date.parse(v+'T00:00:00Z'))&&new Date(v+'T00:00:00Z').toISOString().slice(0,10)===v;
const timestamp=(v:unknown):v is string=>typeof v==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(v)&&Number.isFinite(Date.parse(v))&&new Date(v).toISOString()===v;
export function validVat(mode:unknown,rate:unknown):mode is VatMode{
 return (vatModes as readonly unknown[]).includes(mode)&&(rate===null||(mode==='included'||mode==='excluded')&&typeof rate==='string'&&/^(0|[1-9][0-9]{0,2})(\.[0-9]{1,2})?$/.test(rate)&&Number(rate)<=100);
}
export const vatText=(c:Pick<Column,'vat_mode'|'vat_rate'>)=>vatLabels[c.vat_mode]+(c.vat_rate!==null?' '+c.vat_rate+' %':'');
export function formatPrice(amount:string|null|undefined,currency:string){return amount==null?'Не задана':amount.replace('.',',')+' '+currency}
export function readColumn(v:unknown):Column|null{
 if(!object(v)||!exact(v,['id','code','label','currency','vat_mode','vat_rate','active','revision'])||!isId(v.id)||!code(v.code)||!text(v.label,120)||v.label!==v.label.trim()||!currency(v.currency)||!validVat(v.vat_mode,v.vat_rate)||typeof v.active!=='boolean'||!isId(v.revision))return null;
 return v as Column;
}
export function readColumns(v:unknown,activeOnly=false):Column[]|null{
 if(!Array.isArray(v))return null;const rows:Column[]=[],ids=new Set<string>(),codes=new Set<string>();
 for(const x of v){const c=readColumn(x);if(!c||ids.has(c.id)||codes.has(c.code)||activeOnly&&!c.active)return null;ids.add(c.id);codes.add(c.code);rows.push(c)}
 return rows;
}
export function readPrice(v:unknown,columnId?:string):Price|null{
 if(!object(v)||!exact(v,['column_id','amount','effective_date','source_kind','source_label','source_column','last_batch_id','revision'])||!isId(v.column_id)||columnId!==undefined&&v.column_id!==columnId||!(v.revision==='0'||isId(v.revision)))return null;
 if(v.amount===null){if(v.effective_date!==null||v.source_kind!==null||v.source_label!==null||v.source_column!==null||v.last_batch_id!==null)return null}
 else if(v.revision==='0'||!money(v.amount)||!date(v.effective_date)||!text(v.source_label,200)||!(v.source_kind==='manual'&&v.source_column===null&&v.last_batch_id===null||v.source_kind==='synthetic_import'&&text(v.source_column,200)&&isId(v.last_batch_id)))return null;
 return v as Price;
}
export function readProduct(v:unknown,id?:string):Row|null{
 const storedInt=(x:unknown)=>typeof x==='string'&&/^-?(0|[1-9][0-9]{0,18})$/.test(x)&&BigInt(x)>=-9223372036854775808n&&BigInt(x)<=MAX_BIGINT;
 if(!object(v)||!isId(v.id)||id!==undefined&&v.id!==id||typeof v.sku!=='string'||typeof v.name!=='string'||typeof v.category!=='string'||!['retail','dealer','stock','active'].every(k=>storedInt(v[k]))||!Object.values(v).every(x=>x===null||typeof x==='string'))return null;
 return v as Row;
}
function readPrices(v:unknown,columns:Column[]):Price[]|null{
 if(!Array.isArray(v)||v.length!==columns.length)return null;const result:Price[]=[],ids=new Set<string>();
 for(const x of v){const p=readPrice(x);if(!p||ids.has(p.column_id)||!columns.some(c=>c.id===p.column_id))return null;ids.add(p.column_id);result.push(p)}
 return result;
}
export function readProductPrices(v:unknown,id:string):ProductPrices|null{
 if(!object(v))return null;const product=readProduct(v.product,id),columns=readColumns(v.columns,true);if(!product||!columns)return null;const prices=readPrices(v.prices,columns);return prices?{product,columns,prices}:null;
}
export function filterValid(f:PriceFilter):boolean{
 if(!f.column)return !f.min&&!f.max&&f.sort==='id';
 if(!isId(f.column)||!['id','price_asc','price_desc'].includes(f.sort)||f.min!==''&&!money(f.min)||f.max!==''&&!money(f.max))return false;
 const scaled=(s:string)=>{const [a,b='']=s.split('.');return BigInt(a)*1000000n+BigInt(b.padEnd(6,'0'))};
 return !f.min||!f.max||scaled(f.min)<=scaled(f.max);
}
export function boardPath(page:number,q:string,active:string,f:PriceFilter){
 const params=new URLSearchParams({page:String(page),q,sort:f.sort});if(active)params.set('active','1');if(f.column)params.set('price_column_id',f.column);if(f.min)params.set('price_min',f.min);if(f.max)params.set('price_max',f.max);return 'catalog/pricing/products?'+params;
}
export function readBoard(v:unknown,page:number):Board|null{
 if(!object(v)||v.page!==String(page)||typeof v.has_more!=='boolean'||!Array.isArray(v.rows)||v.rows.length>50||v.has_more&&v.rows.length!==50)return null;
 const columns=readColumns(v.columns,true);if(!columns)return null;
 const rows:Board['rows']=[],ids=new Set<string>();
 for(const r of v.rows){if(!object(r))return null;const product=readProduct(r.product),prices=readPrices(r.prices,columns);if(!product||!prices||ids.has(product.id!))return null;ids.add(product.id!);rows.push({product,prices})}
 return {columns,rows,has_more:v.has_more,page:v.page};
}
export function readHistory(v:unknown,page:number,columnId?:string):{rows:PriceHistory[];page:string;has_more:boolean}|null{
 if(!object(v)||v.page!==String(page)||typeof v.has_more!=='boolean'||!Array.isArray(v.rows)||v.rows.length>50||v.has_more&&v.rows.length!==50)return null;
 const rows:PriceHistory[]=[];let last:bigint|null=null;
 for(const x of v.rows){
  if(!object(x)||!isId(x.id)||!isId(x.column_id)||columnId&&x.column_id!==columnId||!isId(x.column_revision)||!text(x.column_label,250)||!currency(x.currency)||!validVat(x.vat_mode,x.vat_rate)||!isId(x.actor_id)||!timestamp(x.created_at)||last!==null&&BigInt(x.id)>=last||!(x.action==='manual'&&x.batch_id===null||(x.action==='import'||x.action==='rollback')&&isId(x.batch_id)))return null;
  const before=readPrice(x.before,x.column_id),after=readPrice(x.after,x.column_id);if(!before||!after||!nextRevision(before.revision,after.revision))return null;
  last=BigInt(x.id);rows.push({...x,before,after} as PriceHistory);
 }
 return {rows,page:v.page,has_more:v.has_more};
}
export type PriceWrite={column_revision:string;price_revision:string;amount:string|null;effective_date:string|null;source_label:string|null};
export function priceAck(v:unknown,column:Column,before:Price,cmd:PriceWrite):Price|null{
 const p=readPrice(v,column.id);
 if(!p||before.column_id!==column.id||cmd.column_revision!==column.revision||cmd.price_revision!==before.revision||!nextRevision(before.revision,p.revision)||p.amount!==cmd.amount||p.effective_date!==cmd.effective_date||p.source_label!==cmd.source_label||p.source_kind!==(cmd.amount===null?null:'manual')||p.source_column!==null||p.last_batch_id!==null)return null;
 return p;
}
export function columnAck(v:unknown,old:Column|null,desired:Pick<Column,'code'|'label'|'currency'|'vat_mode'|'vat_rate'|'active'>):Column|null{
 const c=readColumn(v);if(!c||Object.entries(desired).some(([k,x])=>c[k as keyof Column]!==x)||(old?c.id!==old.id||!nextRevision(old.revision,c.revision):c.revision!=='1'))return null;return c;
}
export type ImportSource={source_mode:'synthetic'|'real_preflight';source_label:string;effective_date:string;columns:{source_column:string;column_id:string;column_revision:string}[];rows:{sku:string;name:string;category?:string;prices:(string|null)[]}[]};
export type ImportTemplate=Omit<ImportSource,'columns'>&{columns:{source_column:string;column_id:string|null;column_revision:string|null}[]};
export type PreviewPrice={source_column:string;column_id:string;amount:string|null;current:Price|null;status:'change'|'unchanged'|'blank'|'blocked'};
export type PreviewRow={sku:string;name:string;category:string;product_id:string|null;status:'ready'|'unchanged'|'held';issues:string[];prices:PreviewPrice[]};
export type Preview={source_mode:ImportSource['source_mode'];source_label:string;effective_date:string;plan_hash:string;can_apply:boolean;rows:PreviewRow[];summary:{rows:number;ready:number;held:number;changes:number};network:false};
export type Batch={id:string;request_id:string;plan_hash:string;source_label:string;source_date:string;changed_count:number;status:'applied'|'rolled_back';revision:string;created_at:string;rolled_back_at:string|null;rollback_supported:boolean};
const hash=(v:unknown):v is string=>typeof v==='string'&&/^[0-9a-f]{64}$/.test(v);
const uuid=(v:unknown):v is string=>typeof v==='string'&&/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(v);
const count=(v:unknown,max:number):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0&&v<=max;
const issues=['NEW_CANDIDATE','DUPLICATE_SKU','AMBIGUOUS_SKU','NAME_MISMATCH','INACTIVE_PRODUCT','NON_SYNTHETIC_SKU','NEWER_PRICE','UNKNOWN_VAT','FUTURE_DATE'];
export const issueLabels:Record<string,string>={NEW_CANDIDATE:'Новый SKU: не применяется как цена существующего товара',DUPLICATE_SKU:'Повтор SKU',AMBIGUOUS_SKU:'Неоднозначный SKU',NAME_MISMATCH:'Название не совпадает',INACTIVE_PRODUCT:'Товар неактивен',NON_SYNTHETIC_SKU:'Не синтетический SKU',NEWER_PRICE:'Есть более новая цена',UNKNOWN_VAT:'НДС не подтверждён',FUTURE_DATE:'Дата в будущем'};
export function readTemplate(v:unknown,columns:Column[]):ImportTemplate|null{
 if(!object(v)||!exact(v,['source_mode','source_label','effective_date','columns','rows'])||v.source_mode!=='synthetic'&&v.source_mode!=='real_preflight'||!text(v.source_label,200)||v.source_label!==v.source_label.trim()||!date(v.effective_date)||!Array.isArray(v.columns)||v.columns.length<1||v.columns.length>50||!Array.isArray(v.rows)||v.rows.length<1||v.rows.length>500||v.columns.length*v.rows.length>5000)return null;
 const seen=new Set<string>(),sourceSeen=new Set<string>();
 for(const m of v.columns){if(!object(m)||!exact(m,['source_column','column_id','column_revision'])||!text(m.source_column,200)||m.source_column!==m.source_column.trim()||sourceSeen.has(m.source_column))return null;sourceSeen.add(m.source_column);if(m.column_id===null&&m.column_revision===null)continue;if(!isId(m.column_id)||!isId(m.column_revision)||seen.has(m.column_id)||!columns.some(c=>c.id===m.column_id&&c.revision===m.column_revision&&c.active))return null;seen.add(m.column_id)}
 for(const r of v.rows){if(!object(r)||!exact(r,Object.hasOwn(r,'category')?['sku','name','category','prices']:['sku','name','prices'])||!text(r.sku,100)||r.sku!==r.sku.trim()||!text(r.name,v.source_mode==='real_preflight'?800:250)||r.name!==r.name.trim()||Object.hasOwn(r,'category')&&(!text(r.category,250,true)||r.category!==r.category.trim())||!Array.isArray(r.prices)||r.prices.length!==v.columns.length||!r.prices.every(p=>p===null||money(p)))return null}
 return v as ImportTemplate;
}
export function readSource(v:unknown,columns:Column[]):ImportSource|null{
 const t=readTemplate(v,columns);return t&&t.columns.every(m=>m.column_id!==null&&m.column_revision!==null)?t as ImportSource:null;
}
export function readMappingDraft(v:unknown,columns:Column[]):{source:ImportSource|null;error:string;statuses:('LISTED'|'DISCONTINUED')[]}{
 const bad=(error='Некорректный формат файла сопоставления.')=>({source:null,error,statuses:[]});
 if(!object(v)||!exact(v,['scope','source_mode','source_label','effective_date','proposed_columns','rows'])||!text(v.scope,200)||v.source_mode!=='real_preflight'||!Array.isArray(v.proposed_columns)||v.proposed_columns.length<1||v.proposed_columns.length>50||!Array.isArray(v.rows)||v.rows.length<1||v.rows.length>500)return bad();
 const mapped:ImportSource['columns']=[],missing:string[]=[];
 for(const p of v.proposed_columns){
  if(!object(p)||!exact(p,['source_column','source_code','column_id','column_revision','currency','vat_mode','vat_rate'])||!text(p.source_column,200)||!code(p.source_code)||p.column_id!==null||p.column_revision!==null||p.currency!=='RUB'||p.vat_mode!=='included'||p.vat_rate!=='22')return bad();
  const found=columns.filter(c=>c.active&&c.code===p.source_code&&c.currency===p.currency&&c.vat_mode===p.vat_mode&&c.vat_rate===p.vat_rate);
  if(found.length!==1){missing.push(p.source_code);continue}
  mapped.push({source_column:p.source_column,column_id:found[0].id,column_revision:found[0].revision});
 }
 if(missing.length)return bad('Создайте или проверьте активные колонки с точным кодом, валютой RUB и НДС 22% (включён): '+missing.join(', ')+'.');
 const rows:unknown[]=[],statuses:('LISTED'|'DISCONTINUED')[]=[];
 for(const r of v.rows){if(!object(r)||!exact(r,['source_row','source_status','sku','name','category','prices'])||!Number.isSafeInteger(r.source_row)||Number(r.source_row)<1||(r.source_status!=='LISTED'&&r.source_status!=='DISCONTINUED'))return bad();statuses.push(r.source_status);rows.push({sku:r.sku,name:r.name,category:r.category,prices:r.prices})}
 const source=readSource({source_mode:'real_preflight',source_label:v.source_label,effective_date:v.effective_date,columns:mapped,rows},columns);
 return source?{source,error:'',statuses}:bad();
}
export function readPreview(v:unknown,s:ImportSource):Preview|null{
 if(!object(v)||!exact(v,['source_mode','source_label','effective_date','plan_hash','can_apply','rows','summary','network'])||v.source_mode!==s.source_mode||v.source_label!==s.source_label||v.effective_date!==s.effective_date||!hash(v.plan_hash)||typeof v.can_apply!=='boolean'||v.network!==false||!Array.isArray(v.rows)||v.rows.length!==s.rows.length||!object(v.summary)||!exact(v.summary,['rows','ready','held','changes'])||v.summary.rows!==s.rows.length||!count(v.summary.ready,s.rows.length)||!count(v.summary.held,s.rows.length)||!count(v.summary.changes,5000))return null;
 let held=0,ready=0,changes=0;
 for(let i=0;i<v.rows.length;i++){const r=v.rows[i],src=s.rows[i];if(!object(r)||r.sku!==src.sku||r.name!==src.name||r.category!==(src.category??'')||!(r.product_id===null||isId(r.product_id))||!['ready','unchanged','held'].includes(String(r.status))||!Array.isArray(r.issues)||!r.issues.every(x=>typeof x==='string'&&issues.includes(x))||!Array.isArray(r.prices)||r.prices.length!==s.columns.length)return null;
  if(r.status==='held'){held++;if(!r.issues.length)return null}else if(!isId(r.product_id)||r.issues.length)return null;
  if(r.status==='ready')ready++;
  for(let j=0;j<r.prices.length;j++){const p=r.prices[j],m=s.columns[j];if(!object(p)||p.source_column!==m.source_column||p.column_id!==m.column_id||p.amount!==src.prices[j]||!(p.current===null||readPrice(p.current,m.column_id))||!['change','unchanged','blank','blocked'].includes(String(p.status)))return null;if(p.status==='change')changes++}
 }
 if(held!==v.summary.held||ready!==v.summary.ready||changes!==v.summary.changes||v.can_apply&&(s.source_mode!=='synthetic'||held!==0||changes<1||changes>500))return null;
 return v as Preview;
}
export function readBatch(v:unknown):Batch|null{
 if(!object(v)||!exact(v,['id','request_id','plan_hash','source_label','source_date','changed_count','status','revision','created_at','rolled_back_at','rollback_supported'])||!isId(v.id)||!uuid(v.request_id)||!hash(v.plan_hash)||!text(v.source_label,250)||!date(v.source_date)||!count(v.changed_count,500)||!isId(v.revision)||!timestamp(v.created_at)||typeof v.rollback_supported!=='boolean'||!v.rollback_supported&&v.status!=='applied'||!(v.status==='applied'&&v.rolled_back_at===null||v.status==='rolled_back'&&timestamp(v.rolled_back_at)))return null;
 return v as Batch;
}
export function readBatches(v:unknown,page:number):{rows:Batch[];page:string;has_more:boolean}|null{
 if(!object(v)||v.page!==String(page)||typeof v.has_more!=='boolean'||!Array.isArray(v.rows)||v.rows.length>50||v.has_more&&v.rows.length!==50)return null;
 const rows:Batch[]=[];let last:bigint|null=null;for(const x of v.rows){const b=readBatch(x);if(!b||last!==null&&BigInt(b.id)>=last)return null;last=BigInt(b.id);rows.push(b)}return {rows,page:v.page,has_more:v.has_more};
}
export function batchAck(raw:unknown,requestId:string,s:ImportSource,p:Preview):Batch|null{
 const b=readBatch(raw);return b&&b.rollback_supported&&b.request_id===requestId&&b.plan_hash===p.plan_hash&&b.source_label===s.source_label&&b.source_date===s.effective_date&&b.changed_count===p.summary.changes&&(b.status==='applied'&&b.revision==='1'||b.status==='rolled_back'&&b.revision==='2')?b:null;
}
export function rollbackAck(raw:unknown,old:Batch):Batch|null{
 const b=readBatch(raw);return b&&b.rollback_supported&&old.rollback_supported&&b.id===old.id&&b.request_id===old.request_id&&b.plan_hash===old.plan_hash&&b.source_label===old.source_label&&b.source_date===old.source_date&&b.changed_count===old.changed_count&&b.created_at===old.created_at&&b.status==='rolled_back'&&nextRevision(old.revision,b.revision)?b:null;
}

// A saved candidate is an immutable synthetic snapshot, not an existing product.
export type DraftPrice={source_column:string;column_id:string;column_revision:string;column_code:string;column_label:string;currency:string;vat_mode:VatMode;vat_rate:string|null;amount:string|null};
export type DraftCandidate={sku:string;name:string;category:string;prices:DraftPrice[]};
export type CatalogDraft={id:string;request_id:string;plan_hash:string;source_mode:'synthetic';source_label:string;source_date:string;candidate_count:number;ignored_existing_rows:number;candidates:DraftCandidate[];created_at:string;status:'candidate_snapshot';products_created_by_draft:0;prices_applied_by_draft:0;network:false};
export type Promotion={id:string;draft_id:string;candidate_sku:string;request_id:string;product_id:string;price_batch_id:string;created_at:string;status:'synthetic_product_created'|'synthetic_product_archived';rollback_supported:false;archive_supported:true;archived_at:string|null;archive_request_id:string|null;network:false};
export type DraftRecord=CatalogDraft&{promotions:Promotion[]};
export type LegacyBase={retail:string;dealer:string;stock:string;active:'1'};
const syntheticSku=(v:unknown):v is string=>text(v,100)&&v.startsWith('DEMO-')&&v.length>5&&v===v.trim();
const cleanText=(v:unknown,max:number,empty=false):v is string=>text(v,max,empty)&&v===v.trim();
function readCandidate(v:unknown):DraftCandidate|null{
 if(!object(v)||!exact(v,['sku','name','category','prices'])||!syntheticSku(v.sku)||!cleanText(v.name,250)||!cleanText(v.category,250,true)||!Array.isArray(v.prices)||v.prices.length<1||v.prices.length>50)return null;
 const ids=new Set<string>(),labels=new Set<string>();
 for(const p of v.prices){if(!object(p)||!exact(p,['source_column','column_id','column_revision','column_code','column_label','currency','vat_mode','vat_rate','amount'])||!cleanText(p.source_column,200)||!isId(p.column_id)||!isId(p.column_revision)||!code(p.column_code)||!cleanText(p.column_label,120)||!currency(p.currency)||!validVat(p.vat_mode,p.vat_rate)||!(p.amount===null||p.vat_mode!=='unknown'&&money(p.amount))||ids.has(p.column_id)||labels.has(p.source_column))return null;ids.add(p.column_id);labels.add(p.source_column)}
 return v as DraftCandidate;
}
export function expectedCandidates(s:ImportSource,p:Preview,columns:Column[]):DraftCandidate[]|null{
 if(s.source_mode!=='synthetic'||p.source_mode!=='synthetic'||p.source_label!==s.source_label||p.effective_date!==s.effective_date)return null;
 const held=p.rows.filter(r=>r.status==='held');if(held.length<1||held.length>100||held.length*s.columns.length>500||held.some(r=>r.product_id!==null||r.issues.length!==1||r.issues[0]!=='NEW_CANDIDATE'))return null;
 const cs:DraftCandidate[]=[];
 for(const r of held){const prices:DraftPrice[]=[];for(let i=0;i<r.prices.length;i++){const x=r.prices[i],m=s.columns[i],c=columns.find(c=>c.id===m.column_id&&c.revision===m.column_revision&&c.active);if(!c||x.column_id!==m.column_id||x.source_column!==m.source_column||x.current!==null||x.status!==(x.amount===null?'blank':'blocked'))return null;prices.push({source_column:x.source_column,column_id:c.id,column_revision:c.revision,column_code:c.code,column_label:c.label,currency:c.currency,vat_mode:c.vat_mode,vat_rate:c.vat_rate,amount:x.amount})}const candidate=readCandidate({sku:r.sku,name:r.name,category:r.category,prices});if(!candidate)return null;cs.push(candidate)}
 return new Set(cs.map(c=>c.sku.toLowerCase())).size===cs.length?cs:null;
}
export function readCatalogDraft(v:unknown):CatalogDraft|null{
 if(!object(v)||!exact(v,['id','request_id','plan_hash','source_mode','source_label','source_date','candidate_count','ignored_existing_rows','candidates','created_at','status','products_created_by_draft','prices_applied_by_draft','network'])||!isId(v.id)||!uuid(v.request_id)||!hash(v.plan_hash)||v.source_mode!=='synthetic'||!cleanText(v.source_label,200)||!date(v.source_date)||!count(v.candidate_count,100)||v.candidate_count<1||!count(v.ignored_existing_rows,499)||v.candidate_count+v.ignored_existing_rows>500||!timestamp(v.created_at)||v.status!=='candidate_snapshot'||v.products_created_by_draft!==0||v.prices_applied_by_draft!==0||v.network!==false||!Array.isArray(v.candidates)||v.candidates.length!==v.candidate_count)return null;
 let cells=0;const skus=new Set<string>();for(const raw of v.candidates){const c=readCandidate(raw);if(!c||skus.has(c.sku.toLowerCase()))return null;skus.add(c.sku.toLowerCase());cells+=c.prices.length}return cells<=500?v as CatalogDraft:null;
}
const sameCandidate=(a:DraftCandidate,b:DraftCandidate)=>a.sku===b.sku&&a.name===b.name&&a.category===b.category&&a.prices.length===b.prices.length&&a.prices.every((p,i)=>(Object.keys(p) as (keyof DraftPrice)[]).every(k=>p[k]===b.prices[i][k]));
export function draftAck(raw:unknown,requestId:string,s:ImportSource,p:Preview,expected:DraftCandidate[]):CatalogDraft|null{
 const d=readCatalogDraft(raw);return d&&d.request_id===requestId&&d.plan_hash===p.plan_hash&&d.source_label===s.source_label&&d.source_date===s.effective_date&&d.ignored_existing_rows===s.rows.length-expected.length&&d.candidates.length===expected.length&&d.candidates.every((c,i)=>sameCandidate(c,expected[i]))?d:null;
}
export function readPromotion(v:unknown):Promotion|null{
 if(!object(v)||!exact(v,['id','draft_id','candidate_sku','request_id','product_id','price_batch_id','created_at','status','rollback_supported','archive_supported','archived_at','archive_request_id','network'])||!isId(v.id)||!isId(v.draft_id)||!syntheticSku(v.candidate_sku)||!uuid(v.request_id)||!isId(v.product_id)||!isId(v.price_batch_id)||!timestamp(v.created_at)||v.rollback_supported!==false||v.archive_supported!==true||v.network!==false||!(v.status==='synthetic_product_created'&&v.archived_at===null&&v.archive_request_id===null||v.status==='synthetic_product_archived'&&timestamp(v.archived_at)&&uuid(v.archive_request_id)))return null;return v as Promotion;
}
export function promotionAck(raw:unknown,requestId:string,d:CatalogDraft,c:DraftCandidate):Promotion|null{
 const p=readPromotion(raw);return p&&p.request_id===requestId&&p.draft_id===d.id&&p.candidate_sku===c.sku?p:null;
}
export function readDrafts(v:unknown,page:number):{rows:DraftRecord[];page:string;has_more:boolean}|null{
 if(!object(v)||!exact(v,['rows','page','has_more'])||v.page!==String(page)||typeof v.has_more!=='boolean'||!Array.isArray(v.rows)||v.rows.length>50||v.has_more&&v.rows.length!==50)return null;
 const rows:DraftRecord[]=[];let last:bigint|null=null;
 for(const x of v.rows){if(!object(x)||!Array.isArray(x.promotions))return null;const {promotions,...rest}=x,d=readCatalogDraft(rest);if(!d||last!==null&&BigInt(d.id)>=last||promotions.length>d.candidates.length)return null;last=BigInt(d.id);const ps:Promotion[]=[],used=new Set<string>();let lastPromotion=0n;for(const raw of promotions){const p=readPromotion(raw);if(!p||p.draft_id!==d.id||!d.candidates.some(c=>c.sku===p.candidate_sku)||used.has(p.candidate_sku)||BigInt(p.id)<=lastPromotion)return null;used.add(p.candidate_sku);lastPromotion=BigInt(p.id);ps.push(p)}rows.push({...d,promotions:ps})}
 return {rows,page:v.page,has_more:v.has_more};
}
export function canPromoteCandidate(c:DraftCandidate,columns:Column[]):boolean{
 return c.prices.some(p=>p.amount!==null)&&c.prices.every(p=>columns.some(x=>x.id===p.column_id&&x.active&&x.revision===p.column_revision&&x.code===p.column_code&&x.label===p.column_label&&x.currency===p.currency&&x.vat_mode===p.vat_mode&&x.vat_rate===p.vat_rate));
}
export function legacyBase(retail:unknown,dealer:unknown,stock:unknown,confirmed:boolean):LegacyBase|null{
 return confirmed&&nonnegative(retail)&&BigInt(retail)<=10000000000000n&&nonnegative(dealer)&&BigInt(dealer)<=10000000000000n&&nonnegative(stock)&&BigInt(stock)<=100000000n?{retail,dealer,stock,active:'1'}:null;
}

export const archiveReasons={ALREADY_ARCHIVED:'Товар уже архивирован',PRODUCT_CHANGED:'Базовые данные товара изменились',PRODUCT_INACTIVE:'Товар уже неактивен',PRICE_CHANGED:'Сохранённые цены изменились',COLUMN_CHANGED:'Колонки цен изменились',REFERENCED_PRODUCT:'Есть ссылки на товар из других записей',SOURCE_CHANGED:'Исходный снимок изменился'} as const;
export type ArchivePreview={promotion_id:string;draft_id:string;product_id:string;status:'eligible'|'blocked'|'archived';can_archive:boolean;archive_hash:string|null;reasons:(keyof typeof archiveReasons)[];product:Row;network:false};
export function readArchivePreview(v:unknown,p:Promotion):ArchivePreview|null{
 if(!object(v)||!exact(v,['promotion_id','draft_id','product_id','status','can_archive','archive_hash','reasons','product','network'])||v.promotion_id!==p.id||v.draft_id!==p.draft_id||v.product_id!==p.product_id||v.network!==false||!Array.isArray(v.reasons)||v.reasons.length>7||!v.reasons.every(x=>typeof x==='string'&&Object.hasOwn(archiveReasons,x))||new Set(v.reasons).size!==v.reasons.length)return null;
 const product=readProduct(v.product,p.product_id);if(!product)return null;
 if(v.status==='eligible'){if(p.status!=='synthetic_product_created'||v.can_archive!==true||!hash(v.archive_hash)||v.reasons.length||product.active!=='1'||product.sku!==p.candidate_sku)return null}
 else if(v.status==='blocked'){if(v.can_archive!==false||v.archive_hash!==null||!v.reasons.length||v.reasons.includes('ALREADY_ARCHIVED'))return null}
 else if(v.status==='archived'){if(v.can_archive!==false||v.archive_hash!==null||!v.reasons.includes('ALREADY_ARCHIVED'))return null}
 else return null;return v as ArchivePreview;
}
export function archiveAck(raw:unknown,requestId:string,p:Promotion):Promotion|null{
 const a=readPromotion(raw);return a&&a.id===p.id&&a.draft_id===p.draft_id&&a.product_id===p.product_id&&a.price_batch_id===p.price_batch_id&&a.candidate_sku===p.candidate_sku&&a.request_id===p.request_id&&a.created_at===p.created_at&&a.status==='synthetic_product_archived'&&a.archive_request_id===requestId?a:null;
}