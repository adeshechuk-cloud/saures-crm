import {boundedText,columnConfig,exact,ident,priceAmount,priceSnapshot,priceUnits,revision,type VatMode} from './catalog-pricing-data';

export const MAX_MINOR=10000000000000n;
export const MAX_ACTIVE_ITEMS=100;
export type Basis=Exclude<VatMode,'unknown'>;
export type Snapshot={
 kind:'product'|'service';product_id:string|null;column_id:string|null;sku:string|null;name:string;
 column_code:string|null;column_label:string|null;currency:'RUB';vat_mode:Basis;vat_rate:string|null;
 source_amount:string;unit_minor:string;source_kind:'manual'|'synthetic_import'|'manual_service';
 source_label:string|null;source_column:string|null;effective_date:string|null;last_batch_id:string|null;
 column_revision:string|null;price_revision:string|null;
};
export type Line={id:string;kind:Snapshot['kind'];product_id:string|null;column_id:string|null;snapshot:Snapshot;unit_minor:string;quantity:string;discount_bp:string;override_unit_minor:string|null;override_reason:string|null;line_total_minor:string};
export type SetState={revision:string;total_minor:string;legacy_amount:string;managed:boolean;item:Line|null};
const bad=():never=>{throw Error('Invalid deal item')};
export function integer(v:unknown,min:bigint,max:bigint){const text=ident(v,min===0n),n=BigInt(text);if(n<min||n>max)return bad();return text}
export function minor(v:unknown){return integer(v,0n,MAX_MINOR)}
export function legacyMinor(v:unknown){return integer(v,0n,9223372036854775807n)}
export function quantity(v:unknown){return integer(v,1n,1000000n)}
export function discount(v:unknown){return integer(v,0n,10000n)}
export function exactUnit(raw:unknown){const amount=priceAmount(raw),units=priceUnits(amount);if(units%10000n!==0n||units/10000n>MAX_MINOR)return bad();return {amount,minor:String(units/10000n)}}
function vat(mode:unknown,rate:unknown):{vat_mode:Basis;vat_rate:string|null}{
 const c=columnConfig({code:'service',label:'Service',currency:'RUB',vat_mode:mode,vat_rate:rate});
 if(c.vat_mode==='unknown'||c.vat_mode!=='none'&&c.vat_rate===null)return bad();return {vat_mode:c.vat_mode,vat_rate:c.vat_rate};
}
export function lineEdit(raw:unknown){
 const x=exact(raw,['revision','quantity','discount_bp','override_unit_minor','override_reason']);
 if(x.override_unit_minor===null){if(x.override_reason!==null)return bad();return {revision:revision(x.revision,true),quantity:quantity(x.quantity),discount_bp:discount(x.discount_bp),override_unit_minor:null,override_reason:null}}
 return {revision:revision(x.revision,true),quantity:quantity(x.quantity),discount_bp:discount(x.discount_bp),override_unit_minor:minor(x.override_unit_minor),override_reason:boundedText(x.override_reason,500).trim()};
}
export function addInput(raw:unknown){
 const common=['revision','quantity','discount_bp','override_unit_minor','override_reason','kind'];
 if(!raw||typeof raw!=='object'||Array.isArray(raw))return bad();
 const kind=(raw as Record<string,unknown>).kind;
 const x=exact(raw,[...common,...(kind==='product'?['product_id','column_id','column_revision','price_revision']:kind==='service'?['name','unit_amount','vat_mode','vat_rate']:bad())]);
 const edit=lineEdit({revision:x.revision,quantity:x.quantity,discount_bp:x.discount_bp,override_unit_minor:x.override_unit_minor,override_reason:x.override_reason});
 if(kind==='product')return {...edit,kind:'product' as const,product_id:ident(x.product_id),column_id:ident(x.column_id),column_revision:revision(x.column_revision),price_revision:revision(x.price_revision)};
 return {...edit,kind:'service' as const,name:boundedText(x.name,250).trim(),unit:exactUnit(x.unit_amount),...vat(x.vat_mode,x.vat_rate)};
}
export function calcLine(unit:string,q:string,bp:string,override:string|null){
 const u=BigInt(minor(override??unit)),n=BigInt(quantity(q)),d=BigInt(discount(bp));
 const total=(u*n*(10000n-d)+5000n)/10000n;if(total>MAX_MINOR)return bad();return String(total);
}
export function calcSet(lines:Line[]){
 if(lines.length>MAX_ACTIVE_ITEMS)return bad();let amount=0n;const bases=new Set<Basis>();
 for(const l of lines){bases.add(l.snapshot.vat_mode);amount+=BigInt(minor(l.line_total_minor));if(amount>MAX_MINOR)return bad()}
 if(bases.size>1)return bad();return {total_minor:String(amount),vat_basis:[...bases][0]??null};
}
export function serviceSnapshot(input:Extract<ReturnType<typeof addInput>,{kind:'service'}>):Snapshot{
 return {kind:'service',product_id:null,column_id:null,sku:null,name:input.name,column_code:null,column_label:null,currency:'RUB',vat_mode:input.vat_mode,vat_rate:input.vat_rate,source_amount:input.unit.amount,unit_minor:input.unit.minor,source_kind:'manual_service',source_label:null,source_column:null,effective_date:null,last_batch_id:null,column_revision:null,price_revision:null};
}
export function productSnapshot(input:{product_id:string;sku:string;name:string;column:unknown;price:unknown}):Snapshot{
 const c=exact(input.column,['id','code','label','currency','vat_mode','vat_rate','active','revision']);
 const conf=columnConfig({code:c.code,label:c.label,currency:c.currency,vat_mode:c.vat_mode,vat_rate:c.vat_rate}),p=priceSnapshot(input.price);
 const ci=ident(c.id),cr=ident(c.revision),pr=ident(p.revision);
 if(c.active!==true||conf.currency!=='RUB'||p.column_id!==ci||p.amount===null||p.source_kind===null)return bad();
 const unit=exactUnit(p.amount),tax=vat(conf.vat_mode,conf.vat_rate);
 return {kind:'product',product_id:ident(input.product_id),column_id:ci,sku:boundedText(input.sku,100),name:boundedText(input.name,250),column_code:conf.code,column_label:conf.label,currency:'RUB',...tax,source_amount:unit.amount,unit_minor:unit.minor,source_kind:p.source_kind,source_label:p.source_label,source_column:p.source_column,effective_date:p.effective_date,last_batch_id:p.last_batch_id,column_revision:cr,price_revision:pr};
}
export function validateSnapshot(raw:unknown):Snapshot{
 const x=exact(raw,['kind','product_id','column_id','sku','name','column_code','column_label','currency','vat_mode','vat_rate','source_amount','unit_minor','source_kind','source_label','source_column','effective_date','last_batch_id','column_revision','price_revision']);
 if(x.currency!=='RUB')return bad();const unit=exactUnit(x.source_amount);if(x.unit_minor!==unit.minor)return bad();
 if(x.kind==='service'){
  if([x.product_id,x.column_id,x.sku,x.column_code,x.column_label,x.source_label,x.source_column,x.effective_date,x.last_batch_id,x.column_revision,x.price_revision].some(v=>v!==null)||x.source_kind!=='manual_service')return bad();
  return {kind:'service',product_id:null,column_id:null,sku:null,name:boundedText(x.name,250),column_code:null,column_label:null,currency:'RUB',...vat(x.vat_mode,x.vat_rate),source_amount:unit.amount,unit_minor:unit.minor,source_kind:'manual_service',source_label:null,source_column:null,effective_date:null,last_batch_id:null,column_revision:null,price_revision:null};
 }
 if(x.kind!=='product')return bad();
 return productSnapshot({product_id:ident(x.product_id),sku:boundedText(x.sku,100),name:boundedText(x.name,250),
  column:{id:x.column_id,code:x.column_code,label:x.column_label,currency:x.currency,vat_mode:x.vat_mode,vat_rate:x.vat_rate,active:true,revision:x.column_revision},
  price:{column_id:x.column_id,amount:x.source_amount,effective_date:x.effective_date,source_kind:x.source_kind,source_label:x.source_label,source_column:x.source_column,last_batch_id:x.last_batch_id,revision:x.price_revision}});
}
export function validateLine(raw:unknown):Line{
 const x=exact(raw,['id','kind','product_id','column_id','snapshot','unit_minor','quantity','discount_bp','override_unit_minor','override_reason','line_total_minor']),s=validateSnapshot(x.snapshot);
 if(x.kind!==s.kind||x.product_id!==s.product_id||x.column_id!==s.column_id||x.unit_minor!==s.unit_minor)return bad();
 const e=lineEdit({revision:'0',quantity:x.quantity,discount_bp:x.discount_bp,override_unit_minor:x.override_unit_minor,override_reason:x.override_reason});
 const total=calcLine(s.unit_minor,e.quantity,e.discount_bp,e.override_unit_minor);if(x.line_total_minor!==total)return bad();
 return {id:ident(x.id),kind:s.kind,product_id:s.product_id,column_id:s.column_id,snapshot:s,unit_minor:s.unit_minor,quantity:e.quantity,discount_bp:e.discount_bp,override_unit_minor:e.override_unit_minor,override_reason:e.override_reason,line_total_minor:total};
}
export function validateState(raw:unknown):SetState{
 const x=exact(raw,['revision','total_minor','legacy_amount','managed','item']);if(typeof x.managed!=='boolean')return bad();
 const s={revision:ident(x.revision,true),total_minor:minor(x.total_minor),legacy_amount:legacyMinor(x.legacy_amount),managed:x.managed,item:x.item===null?null:validateLine(x.item)};
 if(s.managed&&s.total_minor!==s.legacy_amount||s.revision==='0'&&(s.total_minor!=='0'||s.managed||s.item!==null))return bad();return s;
}
