import React,{useEffect,useState} from 'react';
import {readDefinitions,readRecordFields,parseDraft,sameValue,toDraft,isId,entityLabels,type Entity,type Field,type FieldValue,type ValueDraft} from './custom-fields-data';
import type {CustomFieldsRequester} from './custom-fields';

export type RequiredContext={entity:Entity;id?:string};
export type FieldCommand={definition_id:string;definition_revision:string;value_revision:string;value:FieldValue};
type Group={entity:Entity;fields:Field[];drafts:Record<string,ValueDraft>};
type Load={key:string;groups:Group[]|null;error:string};
export function commands(group:Group):FieldCommand[]|null {
 const result:FieldCommand[]=[];
 for(const f of group.fields){
  const parsed=parseDraft(f,group.drafts[f.id]);
  if(!parsed.ok)return null;
  if(!sameValue(f.value,parsed.value))result.push({definition_id:f.id,definition_revision:f.revision,value_revision:f.value_revision,value:parsed.value});
 }
 return result;
}
export function useRequiredFields(request:CustomFieldsRequester,token:string,contexts:RequiredContext[]){
 const key=JSON.stringify(contexts),[state,setState]=useState<Load>({key:'',groups:null,error:''}),[rev,setRev]=useState(0);
 useEffect(()=>{
  const a=new AbortController(),targets=JSON.parse(key) as RequiredContext[];
  setState({key,groups:null,error:''});
  Promise.all(targets.map(async ({entity,id}):Promise<Group>=>{
   if(id!==undefined&&!isId(id))throw Error('Карточка обязательных полей не подтверждена.');
   const path=id===undefined?'custom-fields/search-definitions?entity='+entity:'custom-fields/records/'+entity+'/'+encodeURIComponent(id);
   const response=await request<unknown>(path,token,'GET',undefined,a.signal);
   const fields=id===undefined?readDefinitions(response,entity)?.map(d=>({...d,value:null,value_revision:'0'}))??null:readRecordFields(response,entity,id);
   if(!fields||fields.some(f=>!f.active||!f.visible))throw Error('Определения обязательных полей не подтверждены.');
   const required=fields.filter(f=>f.required).sort((a,b)=>a.sort_order-b.sort_order||a.id.localeCompare(b.id,'en',{numeric:true}));
   return {entity,fields:required,drafts:Object.fromEntries(required.map(f=>[f.id,toDraft(f.value)]))};
  })).then(groups=>{if(!a.signal.aborted)setState({key,groups,error:''})}).catch(e=>{if(!a.signal.aborted)setState({key,groups:null,error:e instanceof Error?e.message:'Обязательные поля недоступны.'})});
  return ()=>a.abort();
 },[key,token,request,rev]);
 const groups=contexts.length===0?[]:state.key===key?state.groups:null;
 const error=state.key===key?state.error:'';
 const values=groups?.map(commands)??null;
 const ready=!!values&&values.every(v=>v!==null);
 const dirty=groups?.some(g=>g.fields.some(f=>JSON.stringify(g.drafts[f.id])!==JSON.stringify(toDraft(f.value))))??false;
 function change(entity:Entity,id:string,draft:ValueDraft){
  setState(s=>s.key===key&&s.groups?{...s,groups:s.groups.map(g=>g.entity===entity?{...g,drafts:{...g.drafts,[id]:draft}}:g)}:s);
 }
 return {groups,error,ready,dirty,values:ready?values as FieldCommand[][]:null,change,reload:()=>setRev(n=>n+1)};
}
export function RequiredFields({model,disabled=false}:{model:ReturnType<typeof useRequiredFields>;disabled?:boolean}){
 if(model.error)return <div role="alert">{model.error} <button type="button" disabled={disabled} onClick={model.reload}>Повторить загрузку полей</button></div>;
 if(!model.groups)return <p role="status">Загрузка обязательных полей…</p>;
 return <>{model.groups.filter(g=>g.fields.length).map(g=><fieldset key={g.entity} data-required-fields={g.entity} disabled={disabled}>
  <legend>Обязательные поля · {entityLabels[g.entity]}</legend>
  {g.fields.map(f=>{const draft=g.drafts[f.id],value=typeof draft==='string'?draft:'',update=(v:ValueDraft)=>model.change(g.entity,f.id,v);
   return <div key={f.id} data-definition-id={f.id}>{f.type==='multiselect'?<fieldset><legend>{f.label} *</legend>{f.options.map(o=><label key={o}><input type="checkbox" checked={Array.isArray(draft)&&draft.includes(o)} onChange={e=>{const prev=Array.isArray(draft)?draft:[],next=e.target.checked?[...prev,o]:prev.filter(x=>x!==o);update(next.length?next:null)}}/>{o}</label>)}</fieldset>:<label>{f.label} *{f.type==='boolean'||f.type==='select'?<select required value={value} onChange={e=>update(e.target.value||null)}><option value="">Не заполнено</option>{f.type==='boolean'?<><option value="true">Да</option><option value="false">Нет</option></>:f.options.map(o=><option key={o} value={o}>{o}</option>)}</select>:f.type==='multiline'?<textarea required maxLength={4096} value={value} onChange={e=>update(e.target.value||null)}/>:<input required type={f.type==='date'?'date':'text'} inputMode={f.type==='integer'?'numeric':f.type==='number'?'decimal':undefined} maxLength={f.type==='link'?2048:4096} value={value} onChange={e=>update(e.target.value||null)}/>}</label>}{!parseDraft(f,draft).ok&&draft!==null&&<small role="status">Проверьте значение.</small>}</div>
  })}
 </fieldset>)}</>;
}
