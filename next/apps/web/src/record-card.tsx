import React,{type ReactNode} from 'react';
import type {Pipeline} from './pipeline-data';
export const kindLabel=(kind:unknown)=>kind==='Физлицо'?'Физическое лицо':String(kind??'—');
export function RecordHeader({path,title,meta,status,actions,children}:{path:string;title:string;meta?:ReactNode;status?:ReactNode;actions?:ReactNode;children?:ReactNode}){
 return <header className="record-header"><div className="record-heading"><div className="record-heading-copy"><small>{path}</small><h1>{title}</h1><div className="record-meta">{meta}{status}</div></div>{actions&&<div className="record-actions">{actions}</div>}</div>{children}</header>
}
export function RecordSummary({items}:{items:{label:string;value:ReactNode;onClick?:()=>void}[]}){
 return <div className="record-summary">{items.map(i=>i.onClick?<button type="button" className="record-summary-item" key={i.label} onClick={i.onClick}><small>{i.label}</small><strong>{i.value}</strong></button>:<div className="record-summary-item" key={i.label}><small>{i.label}</small><strong>{i.value}</strong></div>)}</div>
}
export function StageTrack({pipeline,current}:{pipeline?:Pipeline;current?:string|null}){
 const stages=pipeline?.stages.filter(s=>s.active||s.id===current)??[];
 if(!pipeline||!stages.some(s=>s.id===current))return <p role="status" className="record-stage-notice">Этап воронки не подтверждён.</p>;
 return <ol className="record-stage-track" aria-label="Этапы воронки">{stages.map(s=><li key={s.id} aria-current={s.id===current?'step':undefined} title={s.label+(s.active?'':' (архив)')} style={{'--stage-accent':s.color} as React.CSSProperties}><span>{s.label}{!s.active?' (архив)':''}</span>{s.id===current&&<small>Текущий этап</small>}</li>)}</ol>
}
