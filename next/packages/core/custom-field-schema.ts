const fieldTypes = ['text', 'integer', 'boolean'] as const;
type FieldType = typeof fieldTypes[number];
type FieldValue = string | number | boolean | null;

export type CustomFieldDefinition = Readonly<{
  entity: string;
  code: string;
  scope: string;
  type: FieldType;
  required: boolean;
  version: number;
}>;

export function validateCustomField(field: CustomFieldDefinition): void {
  const identifier = /^[a-z][a-z0-9_]{0,47}$/;
  if (![field.entity, field.code, field.scope].every(value => typeof value === 'string' && identifier.test(value))
      || field.code === 'constructor' || field.code === 'prototype'
      || !fieldTypes.includes(field.type) || typeof field.required !== 'boolean'
      || !Number.isSafeInteger(field.version) || field.version < 1) {
    throw new Error('Invalid custom field definition');
  }
}

function accepts(field: CustomFieldDefinition, value: unknown): value is FieldValue {
  if (value === null) return !field.required;
  switch (field.type) {
    case 'text': return typeof value === 'string' && value.length <= 4096;
    case 'integer': return typeof value === 'number' && Number.isSafeInteger(value);
    case 'boolean': return typeof value === 'boolean';
  }
}

export function inspectCustomFieldRevision(
  current: CustomFieldDefinition,
  proposed: CustomFieldDefinition,
  existingValues: Iterable<unknown>,
) {
  validateCustomField(current);
  validateCustomField(proposed);
  if (current.entity !== proposed.entity || current.scope !== proposed.scope || current.code !== proposed.code
      || proposed.version !== current.version + 1) {
    throw new Error('Custom field identity or version conflict');
  }
  let incompatible = 0;
  for (const value of existingValues) {
    if (!accepts(proposed, value)) incompatible++;
  }
  return { compatible: incompatible === 0, incompatible };
}

export function projectCustomFields(
  entity: string,
  scope: string,
  definitions: readonly CustomFieldDefinition[],
  values: Readonly<Record<string, unknown>>,
  readableCodes: ReadonlySet<string>,
): Record<string, FieldValue> {
  const result = Object.create(null) as Record<string, FieldValue>;
  const projected = new Set<string>();
  for (const field of definitions) {
    if (field.entity !== entity || field.scope !== scope || !readableCodes.has(field.code)) continue;
    validateCustomField(field);
    if (projected.has(field.code)) throw new Error('Duplicate active custom field definition');
    projected.add(field.code);
    if (!Object.hasOwn(values, field.code)) continue;
    const value = values[field.code];
    if (accepts(field, value)) result[field.code] = value;
  }
  return result;
}

// Persisted MVP fields use a separate contract; the historical dry-run helper
// above remains compatible with its original three declared types.
export const pilotFieldEntities=['client','company','contact','lead','deal'] as const;
export const pilotFieldTypes=['text','multiline','integer','number','date','select','multiselect','boolean','link'] as const;
export type PilotFieldEntity=typeof pilotFieldEntities[number];
export type PilotFieldType=typeof pilotFieldTypes[number];
export type PilotFieldValue=string|number|boolean|string[]|null;
export type PilotFieldConfig={label:string;type:PilotFieldType;required:boolean;options:string[];sort_order:number};
const invalid=():never=>{throw Error('Invalid custom field input')};
const clean=(v:unknown,max:number):v is string=>typeof v==='string'&&v.length<=max&&!/[\u0000\uD800-\uDFFF]/u.test(v);
export function exactPilotFieldInput(v:unknown,keys:readonly string[]){if(!v||typeof v!=='object'||Array.isArray(v)||Object.getPrototypeOf(v)!==Object.prototype||Object.keys(v).sort().join('|')!==[...keys].sort().join('|'))return invalid();return v as Record<string,unknown>}
export function pilotFieldEntity(v:unknown):PilotFieldEntity{if(typeof v!=='string'||!pilotFieldEntities.includes(v as PilotFieldEntity))return invalid();return v as PilotFieldEntity}
// Code namespace is never merged onto source records. Reject common system
// names too so a custom definition cannot masquerade as an editable system key.
const reserved=new Set('id entity code label type options required active revision version created created_at updated updated_at archived owner_id client_id lead_id deal_id contact_id name kind city status title stage pipeline source need reason amount probability next_action next_due phone email notes address inn kpp messenger website role password token constructor prototype'.split(' '));
export function pilotFieldCode(v:unknown):string{if(typeof v!=='string'||!/^[a-z][a-z0-9_]{0,47}$/.test(v)||reserved.has(v))return invalid();return v}
export function pilotFieldConfig(v:Record<string,unknown>):PilotFieldConfig{
 if(!clean(v.label,120)||!v.label.trim()||typeof v.type!=='string'||!pilotFieldTypes.includes(v.type as PilotFieldType)||typeof v.required!=='boolean'||typeof v.sort_order!=='number'||!Number.isSafeInteger(v.sort_order)||v.sort_order<0||v.sort_order>9999||!Array.isArray(v.options)||v.options.length>50)return invalid();
 const type=v.type as PilotFieldType,isOption=type==='select'||type==='multiselect';
 if(isOption!==Boolean(v.options.length)||!v.options.every(x=>clean(x,120)&&x.length>0&&x.trim()===x&&!/[\r\n\t]/.test(x))||new Set(v.options).size!==v.options.length)return invalid();
 return {label:v.label.trim(),type,required:v.required,options:[...v.options] as string[],sort_order:v.sort_order};
}
// Exact decimal wire representation. Preserve the user's explicit fractional
// zeros; never round/coerce through Number or accept a JSON numeric token.
export function isPilotDecimal(v:unknown):v is string{
 return typeof v==='string'&&/^-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,6})?$/.test(v)&&!(/^-0(?:\.0+)?$/.test(v));
}
export function acceptsPilotFieldValue(field:Pick<PilotFieldConfig,'type'|'required'|'options'>,v:unknown):v is PilotFieldValue{
 if(v===null)return !field.required;
 switch(field.type){
  case 'text':return clean(v,4096)&&!/[\r\n]/.test(v)&&(!field.required||Boolean(v.trim()));
  case 'multiline':return clean(v,4096)&&(!field.required||Boolean(v.trim()));
  case 'integer':return typeof v==='number'&&Number.isSafeInteger(v);
  case 'number':return isPilotDecimal(v);
  case 'boolean':return typeof v==='boolean';
  case 'date':return typeof v==='string'&&/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(v)&&Number.isFinite(Date.parse(v))&&new Date(v).toISOString().slice(0,10)===v;
  case 'select':return typeof v==='string'&&field.options.includes(v);
  case 'multiselect':return Array.isArray(v)&&v.length>=1&&v.length<=50&&v.every(x=>typeof x==='string'&&field.options.includes(x))&&new Set(v).size===v.length;
  case 'link':{
   if(!clean(v,2048)||!/^https?:\/\//i.test(v)||/[\s\u0001-\u001f\u007f\\]/u.test(v))return false;
   try{const u=new URL(v);return ['http:','https:'].includes(u.protocol)&&Boolean(u.hostname)&&!u.username&&!u.password}catch{return false}
  }
 }
}
