import {entityForClient,isId,type Entity} from './custom-fields-data';

const kinds=['Организация','ИП','Физлицо'] as const;
export type ClientKind=typeof kinds[number];
export const isClientKind=(v:unknown):v is ClientKind=>typeof v==='string'&&(kinds as readonly string[]).includes(v);
export type KindTransition={id:string;kind:ClientKind;allowedKinds:ClientKind[]};

export function readKindTransition(v:unknown,id:string,kind:unknown):KindTransition|null{
 if(!isId(id)||!isClientKind(kind)||!v||typeof v!=='object'||Array.isArray(v))return null;
 const p=v as Record<string,unknown>,allowed=p.allowedKinds;
 if(Object.keys(p).sort().join('|')!=='allowedKinds|id|kind'||p.id!==id||p.kind!==kind||!Array.isArray(allowed)||!allowed.every(isClientKind)||new Set(allowed).size!==allowed.length||!allowed.includes(kind))return null;
 return {id,kind,allowedKinds:allowed};
}

// Cross-category edits must load *target definitions as new values*, not
// historical source record values (and never reuse a same-named field).
export function clientKindFieldContext(kind:unknown,row?:{id:unknown;kind:unknown}):{entity:Entity;id?:string}|null{
 const entity=entityForClient(kind);if(!entity)return null;
 if(!row)return {entity};
 if(!isId(row.id)||!isClientKind(row.kind))return null;
 return entity===entityForClient(row.kind)?{entity,id:row.id}:{entity};
}
