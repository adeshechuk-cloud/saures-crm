export const entities=['client','company','contact','lead','deal'] as const;
export type Entity=typeof entities[number];
export const entityLabels:Record<Entity,string>={client:'Физлица',company:'Компании / ИП',contact:'Контактные лица',lead:'Лиды',deal:'Сделки'};
export const fieldTypes=['text','multiline','integer','number','date','select','multiselect','boolean','link'] as const;
export type FieldType=typeof fieldTypes[number];
export const typeLabels:Record<FieldType,string>={text:'Строка',multiline:'Многострочный текст',integer:'Целое число',number:'Десятичное число',date:'Дата',select:'Список',multiselect:'Множественный выбор',boolean:'Да / нет',link:'Ссылка'};
export type DefinitionInput={label:string;type:FieldType;required:boolean;options:string[];sort_order:number};
export type Definition=DefinitionInput&{id:string;entity:Entity;code:string;revision:string;active:boolean;visible:boolean};
export type FieldValue=string|number|boolean|string[]|null;
export type Field=Definition&{value:FieldValue;value_revision:string};
export const isId=(v:unknown):v is string=>typeof v==='string'&&/^[1-9][0-9]{0,18}$/.test(v)&&BigInt(v)<=9223372036854775807n;
const revision=(v:unknown,zero=false):v is string=>zero&&v==='0'||isId(v);
const obj=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
export const isFieldType=(v:unknown):v is FieldType=>typeof v==='string'&&(fieldTypes as readonly string[]).includes(v);
const optionsType=(v:FieldType)=>v==='select'||v==='multiselect';
const clean=(v:unknown,max:number):v is string=>typeof v==='string'&&v.length<=max&&!/[\u0000\uD800-\uDFFF]/u.test(v);
export function validDefinitionInput(x:DefinitionInput){return clean(x.label,120)&&x.label===x.label.trim()&&!!x.label&&isFieldType(x.type)&&typeof x.required==='boolean'&&Number.isSafeInteger(x.sort_order)&&x.sort_order>=0&&x.sort_order<=9999&&Array.isArray(x.options)&&(optionsType(x.type)?x.options.length>0&&x.options.length<=50&&x.options.every(o=>clean(o,120)&&o===o.trim()&&o.length>0&&!/[\r\n\t]/.test(o))&&new Set(x.options).size===x.options.length:x.options.length===0)}
const reserved=new Set('id entity code label type options required active revision version created created_at updated updated_at archived owner_id client_id lead_id deal_id contact_id name kind city status title stage pipeline source need reason amount probability next_action next_due phone email notes address inn kpp messenger website role password token constructor prototype'.split(' '));
export const validCode=(v:unknown):v is string=>typeof v==='string'&&/^[a-z][a-z0-9_]{0,47}$/.test(v)&&!reserved.has(v);
export function readDefinition(v:unknown,entity?:Entity):Definition|null{
 if(!obj(v)||!isId(v.id)||!revision(v.revision)||!validCode(v.code)||typeof v.active!=='boolean'||typeof v.visible!=='boolean'||!(entities as readonly unknown[]).includes(v.entity)||entity&&v.entity!==entity||!validDefinitionInput(v as unknown as DefinitionInput))return null;
 return v as unknown as Definition;
}
function validDate(v:string){if(!/^\d{4}-\d{2}-\d{2}$/.test(v)||v.slice(0,4)==='0000')return false;try{return new Date(v+'T00:00:00Z').toISOString().slice(0,10)===v}catch{return false}}
export const validDecimal=(v:unknown):v is string=>typeof v==='string'&&v===v.trim()&&/^-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?$/.test(v)&&! /^-0(\.0+)?$/.test(v);
export function validValue(d:DefinitionInput,v:unknown,allowMissing=false):v is FieldValue{
 if(v===null)return allowMissing||!d.required;
 switch(d.type){case 'text':case 'multiline':return clean(v,4096)&&(d.type==='multiline'||!/[\r\n]/.test(v))&&(!d.required||!!v.trim());case 'integer':return typeof v==='number'&&Number.isSafeInteger(v);case 'number':return validDecimal(v);case 'boolean':return typeof v==='boolean';case 'date':return typeof v==='string'&&validDate(v);case 'select':return typeof v==='string'&&d.options.includes(v);case 'multiselect':return Array.isArray(v)&&v.length>0&&v.length<=50&&v.every(o=>typeof o==='string'&&d.options.includes(o))&&new Set(v).size===v.length;case 'link':if(!clean(v,2048)||/[\s\u0001-\u001f\u007f\\]/u.test(v)||!/^https?:\/\//i.test(v))return false;try{const u=new URL(v);return !!u.hostname&&!u.username&&!u.password&&['http:','https:'].includes(u.protocol)}catch{return false}}
}
// Historical closed rows can retain a typed blank value written before the field
// became required. Reads preserve it; parseDraft/command validation stays strict.
export function readField(v:unknown,entity:Entity):Field|null{const d=readDefinition(v,entity);if(!d?.active||!d.visible||!obj(v)||!revision(v.value_revision,true)||!validValue({...d,required:false},v.value,true)||v.value_revision==='0'&&v.value!==null)return null;return v as unknown as Field}
const unique=(rows:Definition[])=>new Set(rows.map(r=>r.id)).size===rows.length&&new Set(rows.map(r=>r.code)).size===rows.length;
export function readDefinitions(v:unknown,entity:Entity):Definition[]|null{if(!Array.isArray(v))return null;const rows=v.map(d=>readDefinition(d,entity));return rows.every((r):r is Definition=>!!r)&&unique(rows)?rows:null}
export function readRecordFields(v:unknown,entity:Entity,id:string):Field[]|null{if(!obj(v)||v.entity!==entity||v.id!==id||!Array.isArray(v.fields))return null;const rows=v.fields.map(d=>readField(d,entity));return rows.every((r):r is Field=>!!r)&&unique(rows)?rows:null}
export const sameInput=(a:DefinitionInput,b:DefinitionInput)=>a.label===b.label&&a.type===b.type&&a.required===b.required&&a.sort_order===b.sort_order&&JSON.stringify(a.options)===JSON.stringify(b.options);
export const sameDefinition=(a:Definition,b:Definition)=>a.id===b.id&&a.entity===b.entity&&a.code===b.code&&a.revision===b.revision&&a.active===b.active&&a.visible===b.visible&&sameInput(a,b);
export const nextRevision=(old:string,newRevision:string)=>revision(old,true)&&revision(newRevision)&&BigInt(newRevision)===BigInt(old)+1n;
export const sameValue=(a:FieldValue,b:FieldValue)=>JSON.stringify(a)===JSON.stringify(b);
export type ValueDraft=string|string[]|null;
export function toDraft(v:FieldValue):ValueDraft{return v===null?null:Array.isArray(v)?[...v]:String(v)}
export function parseDraft(d:DefinitionInput,draft:ValueDraft):{ok:true;value:FieldValue}|{ok:false}{let v:unknown=draft;if(draft!==null&&d.type==='integer'){if(typeof draft!=='string'||! /^-?(0|[1-9]\d*)$/.test(draft))return {ok:false};v=Number(draft)}if(draft!==null&&d.type==='boolean'){if(draft!=='true'&&draft!=='false')return {ok:false};v=draft==='true'}return validValue(d,v)?{ok:true,value:v}:{ok:false}}
export const entityForClient=(kind:unknown):Entity|null=>kind==='Физлицо'?'client':kind==='Организация'||kind==='ИП'?'company':null;
export function displayValue(v:FieldValue){return v===null?'Не заполнено':v===true?'Да':v===false?'Нет':Array.isArray(v)?v.join(', '):String(v)}
export function displayStoredFieldValue(d:DefinitionInput,v:FieldValue){return d.required&&v!==null&&!validValue(d,v)?'Не заполнено (сохранённое пустое значение)':displayValue(v)}
export function displayRecordField(f:Field){return displayStoredFieldValue(f,f.value)}
export type SearchOperator='all'|'equals'|'contains';
export type FieldSearchRequest={entity:Entity;definition_id:string;definition_revision:string;operator:SearchOperator;value:FieldValue;sort:'asc'|'desc';page:string};
export type FieldSearchRow={id:string;parent_client_id:string|null;value:FieldValue;value_revision:string};
export type FieldSearchResult={rows:FieldSearchRow[];has_more:boolean};
export const containsAllowed=(d:DefinitionInput)=>['text','multiline','link'].includes(d.type);
export function searchValue(d:DefinitionInput,operator:SearchOperator,draft:ValueDraft):{ok:true;value:FieldValue}|{ok:false}{
 if(operator==='all')return {ok:true,value:null};
 if(operator==='contains')return containsAllowed(d)&&clean(draft,200)&&draft.trim().length>0?{ok:true,value:draft}:{ok:false};
 return parseDraft({...d,required:false},draft);
}
export function readSearchResult(v:unknown,expected:FieldSearchRequest,d:Definition):FieldSearchResult|null{
 if(!obj(v)||v.entity!==expected.entity||v.definition_id!==expected.definition_id||v.definition_revision!==expected.definition_revision||v.page!==expected.page||typeof v.has_more!=='boolean'||!Array.isArray(v.rows)||v.rows.length>50||(v.has_more&&v.rows.length!==50))return null;
 const rows:FieldSearchRow[]=[];const ids=new Set<string>();
 for(const r of v.rows){if(!obj(r)||!isId(r.id)||ids.has(r.id)||!isId(r.value_revision)||!validValue({...d,required:false},r.value)||(expected.entity==='contact'?!isId(r.parent_client_id):r.parent_client_id!==null))return null;ids.add(r.id);rows.push({id:r.id,parent_client_id:r.parent_client_id as string|null,value:r.value,value_revision:r.value_revision})}
 return {rows,has_more:v.has_more};
}
