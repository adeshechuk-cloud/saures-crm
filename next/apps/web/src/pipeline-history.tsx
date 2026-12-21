import React,{useEffect,useState} from 'react';
import {isId} from './custom-fields-data';
import type {CustomFieldsRequester} from './custom-fields';
import type {Pipeline,PipelineEntity} from './pipeline-data';
type Event={id:string;record_id:string;from_stage_id:string|null;to_stage_id:string;actor_id:string;action:'create'|'move'|'convert'|'call';created:string};
const labels={create:'Создание',move:'Перемещение',convert:'Конвертация',call:'Создание по звонку'} as const;
export function readPipelineHistory(value:unknown,id:string):Event[]|null{
 if(!Array.isArray(value)||value.length>100)return null;
 const rows:Event[]=[];let last:bigint|null=null;
 for(const r of value){
  if(!r||!isId(r.id)||r.record_id!==id||!(r.from_stage_id===null||isId(r.from_stage_id))||!isId(r.to_stage_id)||r.from_stage_id===r.to_stage_id||!isId(r.actor_id)||typeof r.action!=='string'||!Object.hasOwn(labels,r.action)||typeof r.created!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/.test(r.created)||!Number.isFinite(Date.parse(r.created))||new Date(r.created).toISOString()!==r.created||r.action==='move'&&r.from_stage_id===null||['create','call'].includes(r.action)&&r.from_stage_id!==null||last!==null&&BigInt(r.id)>=last)return null;
  last=BigInt(r.id);rows.push(r);
 }
 return rows;
}
function stageText(pipelines:Pipeline[],id:string|null){
 if(id===null)return '—';
 const p=pipelines.find(p=>p.stages.some(s=>s.id===id)),s=p?.stages.find(s=>s.id===id);
 return s&&p?`${p.label} [${p.pipeline_key}] · ${s.label} [этап ID ${id}]`:'Этап ID '+id+' (воронка неизвестна)';
}
export function PipelineHistory({entity,id,pipelines,request,token,revision}:{entity:PipelineEntity;id:string;pipelines:Pipeline[];request:CustomFieldsRequester;token:string;revision:number}){
 const [state,setState]=useState<{key:string;rows:Event[]|null;error:string}>({key:'',rows:null,error:''}),[reload,setReload]=useState(0),key=entity+':'+id+':'+revision+':'+reload;
 useEffect(()=>{const a=new AbortController();setState({key,rows:null,error:''});if(!isId(id))return;request<unknown>('sales/pipelines/'+entity+'/records/'+encodeURIComponent(id)+'/history',token,'GET',undefined,a.signal).then(v=>{if(a.signal.aborted)return;const rows=readPipelineHistory(v,id);if(!rows)throw Error('История не соответствует карточке.');setState({key,rows,error:''})}).catch(e=>{if(!a.signal.aborted)setState({key,rows:null,error:e.message})});return ()=>a.abort()},[key,id,entity,token,request]);
 const rows=state.key===key?state.rows:null,error=state.key===key?state.error:'';
 return <section data-pipeline-history={entity}><h3>История этапов</h3><p className="muted">Последние 100 сохранённых событий. Названия воронок и этапов — текущие, не исторические.</p>{error?<p role="alert">{error}</p>:rows===null?<p role="status">Загрузка истории…</p>:!rows.length?<p>Нет сохранённых событий.</p>:<div className="table"><table><thead><tr>{['Дата (UTC)','Событие','Сотрудник','Из','В'].map(h=><th key={h}>{h}</th>)}</tr></thead><tbody>{rows.map(r=><tr key={r.id}><td>{new Date(r.created).toISOString()}</td><td>{labels[r.action]}</td><td>ID {r.actor_id}</td><td>{stageText(pipelines,r.from_stage_id)}</td><td>{stageText(pipelines,r.to_stage_id)}</td></tr>)}</tbody></table></div>}<button type="button" onClick={()=>setReload(n=>n+1)}>Обновить историю</button></section>;
}
