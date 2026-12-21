import {isId} from './custom-fields-data';

export type PipelineEntity='lead'|'deal';
export const leadSemantics=['Новый','Квалифицирован','Конвертирован','Отклонён'] as const;
export const dealSemantics=['Выявление потребностей','Подбор оборудования','КП отправлено','Переговоры','Счёт выставлен','Успешна','Проиграна','Отложена'] as const;
export const semantics=(entity:PipelineEntity):readonly string[]=>entity==='lead'?leadSemantics:dealSemantics;
export const terminal=(entity:PipelineEntity,s:string)=>entity==='lead'?s==='Конвертирован'||s==='Отклонён':s==='Успешна'||s==='Проиграна';
export type PipelineStage={id:string;pipeline_key:string;semantic:string;label:string;sort_order:number;active:boolean;legacy:boolean;revision:string;color:string};
export type Pipeline={pipeline_key:string;label:string;sort_order:number;active:boolean;revision:string;stages:PipelineStage[];is_default:boolean;default_deal_pipeline_key:string|null};
export const pipelineEntityName=(e:PipelineEntity)=>e==='lead'?'Лиды':'Сделки';
const record=(v:unknown):v is Record<string,unknown>=>!!v&&typeof v==='object'&&!Array.isArray(v);
const nonempty=(v:unknown,max:number):v is string=>typeof v==='string'&&v===v.trim()&&v.length>0&&v.length<=max&&!/[\x00-\x1f\x7f]/.test(v);
const order=(v:unknown):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0&&v<=9999;
export function readStage(v:unknown,entity:PipelineEntity,key:string):PipelineStage|null{
 if(!record(v)||!isId(v.id)||!isId(v.revision)||v.pipeline_key!==key||!nonempty(v.label,120)||!order(v.sort_order)||typeof v.active!=='boolean'||typeof v.legacy!=='boolean'||typeof v.semantic!=='string'||!semantics(entity).includes(v.semantic)||typeof v.color!=='string'||!/^#[0-9A-F]{6}$/.test(v.color))return null;
 return {id:v.id,pipeline_key:key,revision:v.revision,label:v.label,sort_order:v.sort_order,active:v.active,legacy:v.legacy,semantic:v.semantic,color:v.color};
}
export function readPipeline(v:unknown,entity:PipelineEntity):Pipeline|null{
 if(!record(v)||!nonempty(v.pipeline_key,120)||!nonempty(v.label,120)||!order(v.sort_order)||typeof v.active!=='boolean'||typeof v.is_default!=='boolean'||v.is_default&&!v.active||!isId(v.revision)||!Array.isArray(v.stages))return null;
 const key=v.pipeline_key,mapping=v.default_deal_pipeline_key??null;
 if(entity==='lead'&&mapping!==null&&!nonempty(mapping,120)||entity==='deal'&&mapping!==null)return null;
 const stages=v.stages.map(s=>readStage(s,entity,key));
 if(!stages.every((s):s is PipelineStage=>!!s)||new Set(stages.map(s=>s.id)).size!==stages.length)return null;
 return {pipeline_key:key,label:v.label,sort_order:v.sort_order,active:v.active,revision:v.revision,is_default:v.is_default,default_deal_pipeline_key:mapping as string|null,stages:stages.sort((a,b)=>a.sort_order-b.sort_order||(BigInt(a.id)<BigInt(b.id)?-1:BigInt(a.id)>BigInt(b.id)?1:0))};
}
export function readPipelines(v:unknown,entity:PipelineEntity):Pipeline[]|null{
 if(!Array.isArray(v))return null;
 const rows=v.map(p=>readPipeline(p,entity));
 if(!rows.every((p):p is Pipeline=>!!p)||new Set(rows.map(p=>p.pipeline_key)).size!==rows.length||rows.filter(p=>p.is_default).length>1)return null;
 const stageIds=rows.flatMap(p=>p.stages.map(s=>s.id));
 if(new Set(stageIds).size!==stageIds.length)return null;
 return rows.sort((a,b)=>a.sort_order-b.sort_order||a.label.localeCompare(b.label,'ru')||a.pipeline_key.localeCompare(b.pipeline_key,'ru'));
}
export function findStage(pipelines:Pipeline[],key:unknown,id:unknown){return pipelines.find(p=>p.pipeline_key===key)?.stages.find(s=>s.id===id)}
export function allowedStages(pipelines:Pipeline[],key:string,allowed:readonly string[]){const pipeline=pipelines.find(p=>p.pipeline_key===key&&p.active);return pipeline?.stages.filter(s=>s.active&&allowed.includes(s.semantic))??[]}
export function choiceValid(pipelines:Pipeline[],key:string,id:string,allowed:readonly string[]){return allowedStages(pipelines,key,allowed).some(s=>s.id===id)}
export function pipelineLabel(pipelines:Pipeline[],key:string|null){const p=pipelines.find(p=>p.pipeline_key===key);return p?p.label+(p.active?'':' (архив)'):key??'—'}
export function stageLabel(pipelines:Pipeline[],r:Record<string,string|null>,semanticKey:'status'|'stage'){const s=findStage(pipelines,r.pipeline,r.pipeline_stage_id);return s?s.label+(s.active?'':' (архив)'):r[semanticKey]??'—'}
export function revisionNext(a:string,b:string){return isId(a)&&isId(b)&&BigInt(b)===BigInt(a)+1n}
export type BoardRow=Record<string,string|null>;
export type StageStat={pipeline_stage_id:string;count:string;amount:string|null};
export type Board={pipeline_key:string;pipeline_stage_id:string|null;page:string;rows:BoardRow[];stats:StageStat[];has_more:boolean};
const nonnegative=(v:unknown):v is string=>typeof v==='string'&&/^(0|[1-9]\d{0,30})$/.test(v);
export function boardQuery(pipeline:string,stage:string,q:string,page:number){const params=new URLSearchParams({pipeline,page:String(page)});if(stage)params.set('pipeline_stage_id',stage);if(q)params.set('q',q);return params.toString()}
export function readBoard(v:unknown,entity:PipelineEntity,pipeline:Pipeline,stage:string,page:number):Board|null{
 if(!record(v)||v.pipeline_key!==pipeline.pipeline_key||v.pipeline_stage_id!==(stage||null)||v.page!==String(page)||typeof v.has_more!=='boolean'||!Array.isArray(v.rows)||v.rows.length>50||v.has_more&&v.rows.length!==50||!Array.isArray(v.stats))return null;
 const ids=new Set<string>(),statsIds=new Set<string>();
 const rows:BoardRow[]=[];
 for(const r of v.rows){
  if(!record(r)||!isId(r.id)||ids.has(r.id)||typeof r.title!=='string'||r.pipeline!==pipeline.pipeline_key||!isId(r.pipeline_stage_id)||stage&&r.pipeline_stage_id!==stage)return null;
  const s=pipeline.stages.find(s=>s.id===r.pipeline_stage_id);if(!s||s.semantic!==r[entity==='lead'?'status':'stage'])return null;
  if(!Object.values(r).every(x=>x===null||typeof x==='string'))return null;
  ids.add(r.id);rows.push(r as BoardRow);
 }
 const stats:StageStat[]=[];
 for(const s of v.stats){if(!record(s)||!isId(s.pipeline_stage_id)||statsIds.has(s.pipeline_stage_id)||!pipeline.stages.some(x=>x.id===s.pipeline_stage_id)||!nonnegative(s.count)||s.count==='0'||(entity==='lead'?s.amount!==null:!nonnegative(s.amount)))return null;statsIds.add(s.pipeline_stage_id);stats.push({pipeline_stage_id:s.pipeline_stage_id,count:s.count,amount:s.amount as string|null})}
 for(const s of pipeline.stages){const count=rows.filter(r=>r.pipeline_stage_id===s.id).length;const total=stats.find(st=>st.pipeline_stage_id===s.id)?.count??'0';if(BigInt(total)<BigInt(count))return null}
 return {pipeline_key:pipeline.pipeline_key,pipeline_stage_id:stage||null,page:String(page),rows,stats,has_more:v.has_more}
}
