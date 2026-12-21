import {createHash} from 'node:crypto';

export type VatMode='included'|'excluded'|'none'|'unknown';
export type Column={id:string;code:string;label:string;currency:string;vat_mode:VatMode;vat_rate:string|null;active:boolean;revision:string};
export type Price={column_id:string;amount:string|null;effective_date:string|null;source_kind:'manual'|'synthetic_import'|null;source_label:string|null;source_column:string|null;last_batch_id:string|null;revision:string};
export type Source={source_mode:'synthetic'|'real_preflight';source_label:string;effective_date:string;columns:{source_column:string;column_id:string;column_revision:string}[];rows:{sku:string;name:string;category:string;prices:(string|null)[]}[]};
export type ProductMatch={requested_sku:string;id:string;sku:string;name:string;active:boolean};
const invalid=():never=>{throw Error('Invalid catalog pricing data')};
const plain=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v)&&Object.getPrototypeOf(v)===Object.prototype;
export function exact(v:unknown,required:readonly string[],optional:readonly string[]=[]){if(!plain(v)||required.some(k=>!Object.hasOwn(v,k))||Object.keys(v).some(k=>!required.includes(k)&&!optional.includes(k)))return invalid();return v}
export function boundedText(v:unknown,max:number,empty=false){if(typeof v!=='string'||v.length>max||/[\u0000-\u001f\u007f\uD800-\uDFFF]/u.test(v)||(!empty&&!v.trim()))return invalid();return v}
export function ident(v:unknown,zero=false){if(typeof v!=='string'||!(zero?/^(0|[1-9][0-9]{0,18})$/:/^[1-9][0-9]{0,18}$/).test(v)||BigInt(v)>9223372036854775807n)return invalid();return v}
export function revision(v:unknown,zero=false){const s=ident(v,zero);if(BigInt(s)>=9223372036854775807n)return invalid();return s}
export function priceAmount(v:unknown){if(typeof v!=='string'||!/^(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?$/.test(v))return invalid();return v}
export function dateIso(v:unknown){if(typeof v!=='string'||!/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(v)||!Number.isFinite(Date.parse(v))||new Date(v).toISOString().slice(0,10)!==v)return invalid();return v}
export function priceUnits(v:string){const [whole,fraction='']=v.split('.');return BigInt(whole)*1000000n+BigInt(fraction.padEnd(6,'0'))}
function rate(v:unknown,mode:VatMode){
 if(v===null)return null;if(mode==='none'||mode==='unknown'||typeof v!=='string'||!/^(0|[1-9][0-9]{0,2})(\.[0-9]{1,2})?$/.test(v)||priceUnits(v)>100000000n)return invalid();return v;
}
export function columnLabel(v:unknown){return boundedText(v,120).trim()}
export function columnConfig(v:unknown){
 const x=exact(v,['code','label','currency','vat_mode','vat_rate']);
 if(typeof x.code!=='string'||!/^[a-z][a-z0-9_]{0,62}$/.test(x.code)||typeof x.currency!=='string'||!/^[A-Z]{3}$/.test(x.currency)||typeof x.vat_mode!=='string'||!['included','excluded','none','unknown'].includes(x.vat_mode))return invalid();
 const vat_mode=x.vat_mode as VatMode;return {code:x.code,label:columnLabel(x.label),currency:x.currency,vat_mode,vat_rate:rate(x.vat_rate,vat_mode)};
}
export function emptyPrice(column_id:string):Price{return {column_id,amount:null,effective_date:null,source_kind:null,source_label:null,source_column:null,last_batch_id:null,revision:'0'}}
export function priceSnapshot(v:unknown):Price{
 const x=exact(v,['column_id','amount','effective_date','source_kind','source_label','source_column','last_batch_id','revision']),column_id=ident(x.column_id),rev=ident(x.revision,true);
 if(x.amount===null){
  if([x.effective_date,x.source_kind,x.source_label,x.source_column,x.last_batch_id].some(y=>y!==null))return invalid();
  return {...emptyPrice(column_id),revision:rev};
 }
 if(rev==='0'||x.source_kind!=='manual'&&x.source_kind!=='synthetic_import')return invalid();
 const base={column_id,amount:priceAmount(x.amount),effective_date:dateIso(x.effective_date),source_label:boundedText(x.source_label,200),revision:rev};
 if(x.source_kind==='manual'){if(x.source_column!==null||x.last_batch_id!==null)return invalid();return {...base,source_kind:'manual',source_column:null,last_batch_id:null}}
 return {...base,source_kind:'synthetic_import',source_column:boundedText(x.source_column,200),last_batch_id:ident(x.last_batch_id)};
}
export function priceEquals(a:Price,b:Price){return a.column_id===b.column_id&&a.amount===b.amount&&a.effective_date===b.effective_date&&a.source_kind===b.source_kind&&a.source_label===b.source_label&&a.source_column===b.source_column&&a.last_batch_id===b.last_batch_id&&a.revision===b.revision}
export function manualValue(raw:unknown){
 const x=exact(raw,['column_revision','price_revision','amount','effective_date','source_label']),column_revision=revision(x.column_revision),price_revision=revision(x.price_revision,true);
 if(x.amount===null){if(x.effective_date!==null||x.source_label!==null)return invalid();return {column_revision,price_revision,amount:null,effective_date:null,source_label:null}}
 return {column_revision,price_revision,amount:priceAmount(x.amount),effective_date:dateIso(x.effective_date),source_label:boundedText(x.source_label,200)};
}
export function requestUuid(v:unknown){if(typeof v!=='string'||!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(v))return invalid();return v}
export function digest(v:unknown){if(typeof v!=='string'||!/^[0-9a-f]{64}$/.test(v))return invalid();return v}
export function hash(v:unknown){return createHash('sha256').update(JSON.stringify(v),'utf8').digest('hex')}
export function importSource(v:unknown):Source{
 const x=exact(v,['source_mode','source_label','effective_date','columns','rows']);
 if(x.source_mode!=='synthetic'&&x.source_mode!=='real_preflight'||!Array.isArray(x.columns)||x.columns.length<1||x.columns.length>50||!Array.isArray(x.rows)||x.rows.length<1||x.rows.length>500||x.rows.length*x.columns.length>5000)return invalid();
 const columns=Array.from(x.columns,raw=>{const c=exact(raw,['source_column','column_id','column_revision']);return {source_column:boundedText(c.source_column,200),column_id:ident(c.column_id),column_revision:revision(c.column_revision)}});
 if(new Set(columns.map(c=>c.source_column)).size!==columns.length||new Set(columns.map(c=>c.column_id)).size!==columns.length)return invalid();
 const rows=Array.from(x.rows,raw=>{
  const r=exact(raw,['sku','name','prices'],['category']),sku=boundedText(r.sku,100),name=boundedText(r.name,x.source_mode==='real_preflight'?800:250),category=r.category===undefined?'':boundedText(r.category,250,true);
  if(sku!==sku.trim()||!Array.isArray(r.prices)||r.prices.length!==columns.length)return invalid();
  return {sku,name,category,prices:Array.from(r.prices,p=>p===null?null:priceAmount(p))};
 });
 return {source_mode:x.source_mode,source_label:boundedText(x.source_label,200),effective_date:dateIso(x.effective_date),columns,rows};
}
export type PreviewIssue='NEW_CANDIDATE'|'DUPLICATE_SKU'|'AMBIGUOUS_SKU'|'NAME_MISMATCH'|'INACTIVE_PRODUCT'|'NON_SYNTHETIC_SKU'|'NEWER_PRICE'|'UNKNOWN_VAT'|'FUTURE_DATE';
export type PreviewPrice={source_column:string;column_id:string;amount:string|null;current:Price|null;status:'change'|'unchanged'|'blank'|'blocked'};
export type PreviewRow={sku:string;name:string;category:string;product_id:string|null;status:'ready'|'unchanged'|'held';issues:PreviewIssue[];prices:PreviewPrice[]};
// Pure deterministic dry-run. No import is authorized by the caller's label;
// apply separately revalidates the exact current plan in a serializable tx.
export function buildPlan(source:Source,columns:Column[],matches:ProductMatch[],prices:Map<string,Price>,today:string){
 const counts=new Map<string,number>();for(const r of source.rows){const key=r.sku.toLowerCase();counts.set(key,(counts.get(key)??0)+1)}
 const rows:PreviewRow[]=source.rows.map(r=>{
  const issues:PreviewIssue[]=[],add=(i:PreviewIssue)=>{if(!issues.includes(i))issues.push(i)};
  const found=matches.filter(m=>m.requested_sku===r.sku),p=found.length===1&&found[0].sku===r.sku?found[0]:null;
  if((counts.get(r.sku.toLowerCase())??0)>1)add('DUPLICATE_SKU');
  if(!found.length)add('NEW_CANDIDATE');else if(!p)add('AMBIGUOUS_SKU');
  if(p&&p.name!==r.name)add('NAME_MISMATCH');if(p&&!p.active)add('INACTIVE_PRODUCT');
  if(source.source_mode==='synthetic'&&!r.sku.startsWith('DEMO-'))add('NON_SYNTHETIC_SKU');
  const entries:PreviewPrice[]=source.columns.map((m,i)=>{
   const amount=r.prices[i],current=p?(prices.get(p.id+'/'+m.column_id)??emptyPrice(m.column_id)):null,c=columns.find(c=>c.id===m.column_id);
   if(!c||!c.active||c.revision!==m.column_revision)return invalid();
   if(amount!==null){if(c.vat_mode==='unknown')add('UNKNOWN_VAT');if(source.effective_date>today)add('FUTURE_DATE');if(current?.effective_date&&current.effective_date>source.effective_date)add('NEWER_PRICE')}
   return {source_column:m.source_column,column_id:m.column_id,amount,current,status:amount===null?'blank':current?.amount===amount&&current.effective_date===source.effective_date?'unchanged':'change'};
  });
  if(issues.length)for(const e of entries)if(e.amount!==null)e.status='blocked';
  return {sku:r.sku,name:r.name,category:r.category,product_id:p?.id??null,status:issues.length?'held':entries.some(e=>e.status==='change')?'ready':'unchanged',issues,prices:entries};
 });
 const summary={rows:rows.length,ready:rows.filter(r=>r.status==='ready').length,held:rows.filter(r=>r.status==='held').length,changes:rows.reduce((n,r)=>n+r.prices.filter(p=>p.status==='change').length,0)};
 const can_apply=source.source_mode==='synthetic'&&summary.held===0&&summary.changes>0&&summary.changes<=500;
 return {source_mode:source.source_mode,source_label:source.source_label,effective_date:source.effective_date,plan_hash:hash({source,columns,rows}),can_apply,rows,summary,network:false as const};
}

// Historical, synthetic-only candidates are not catalog products or live prices.
// Include the complete named-column snapshot, not inferred legacy fields.
export type DraftCandidate={sku:string;name:string;category:string;prices:{
 source_column:string;column_id:string;column_revision:string;column_code:string;column_label:string;
 currency:string;vat_mode:VatMode;vat_rate:string|null;amount:string|null;
}[]};
export function draftCandidates(v:unknown):DraftCandidate[]{
 if(!Array.isArray(v)||v.length<1||v.length>100)return invalid();
 const rows=v.map(raw=>{
  const r=exact(raw,['sku','name','category','prices']),sku=boundedText(r.sku,100);
  if(!sku.startsWith('DEMO-')||sku.length<=5||sku!==sku.trim()||!Array.isArray(r.prices)||r.prices.length<1||r.prices.length>50)return invalid();
  const prices=r.prices.map(rawPrice=>{
   const p=exact(rawPrice,['source_column','column_id','column_revision','column_code','column_label','currency','vat_mode','vat_rate','amount']);
   const c=columnConfig({code:p.column_code,label:p.column_label,currency:p.currency,vat_mode:p.vat_mode,vat_rate:p.vat_rate});
   const amount=p.amount===null?null:priceAmount(p.amount);
   if(amount!==null&&c.vat_mode==='unknown')return invalid();
   return {source_column:boundedText(p.source_column,200),column_id:ident(p.column_id),column_revision:revision(p.column_revision),
    column_code:c.code,column_label:c.label,currency:c.currency,vat_mode:c.vat_mode,vat_rate:c.vat_rate,amount};
  });
  if(new Set(prices.map(p=>p.column_id)).size!==prices.length||new Set(prices.map(p=>p.source_column)).size!==prices.length)return invalid();
  return {sku,name:boundedText(r.name,250),category:boundedText(r.category,250,true),prices};
 });
 if(new Set(rows.map(r=>r.sku.toLowerCase())).size!==rows.length||rows.reduce((n,r)=>n+r.prices.length,0)>500)return invalid();
 return rows;
}
export function createDraftCandidates(source:Source,plan:ReturnType<typeof buildPlan>,columns:Column[]):DraftCandidate[]{
 if(source.source_mode!=='synthetic'||plan.source_mode!=='synthetic')return invalid();
 const held=plan.rows.filter(r=>r.status==='held');
 if(!held.length||held.some(r=>r.product_id!==null||r.issues.length!==1||r.issues[0]!=='NEW_CANDIDATE'))return invalid();
 return draftCandidates(held.map(r=>({sku:r.sku,name:r.name,category:r.category,prices:r.prices.map(p=>{
  const c=columns.find(x=>x.id===p.column_id);
  if(!c||!c.active)return invalid();
  return {source_column:p.source_column,column_id:c.id,column_revision:c.revision,column_code:c.code,column_label:c.label,
   currency:c.currency,vat_mode:c.vat_mode,vat_rate:c.vat_rate,amount:p.amount};
 })})));
}
