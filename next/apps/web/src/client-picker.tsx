import React,{useEffect,useState} from 'react';
import {isId} from './custom-fields-data';
type Requester=<T>(path:string,token?:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<T>;
type ClientChoice={id:string;name:string;city:string;kind:string};
function readRows(value:unknown):ClientChoice[]{
 if(!Array.isArray(value)||value.length>50)throw Error('Список клиентов не подтверждён.');
 const ids=new Set<string>();return value.map(v=>{if(!v||typeof v!=='object'||!isId(v.id)||ids.has(v.id)||typeof v.name!=='string'||typeof v.city!=='string'||typeof v.kind!=='string')throw Error('Список клиентов не подтверждён.');ids.add(v.id);return {id:v.id,name:v.name,city:v.city,kind:v.kind}});
}
/** Uses only the server-side, authenticated client registry. IDs remain the actual form values. */
export function ClientPicker({request,token,value,onChange,disabled=false,label='ID клиента',required=false}:{request:Requester;token:string;value:string;onChange:(id:string)=>void;disabled?:boolean;label?:string;required?:boolean}){
 const[query,setQuery]=useState(''),[page,setPage]=useState(1),[retry,setRetry]=useState(0),[result,setResult]=useState<{key:string;rows:ClientChoice[];error:string}|null>(null),[chosen,setChosen]=useState<{token:string;client:ClientChoice}|null>(null);
 const key=JSON.stringify([token,query,page,retry]);const current=result?.key===key?result:null,rows=current?.rows??[],selected=rows.find(c=>c.id===value)??(chosen?.token===token&&chosen.client.id===value?chosen.client:null);
 useEffect(()=>{const a=new AbortController();const timer=setTimeout(()=>{request<unknown>('clients?'+new URLSearchParams({page:String(page),q:query.trim()}),token,'GET',undefined,a.signal).then(data=>{if(!a.signal.aborted)setResult({key,rows:readRows(data),error:''})}).catch(e=>{if(!a.signal.aborted)setResult({key,rows:[],error:(e as Error).message})})},180);return()=>{clearTimeout(timer);a.abort()}},[request,token,query,page,key]);
 return <fieldset className="client-picker" disabled={disabled}><legend>Клиент / компания</legend><label>Найти клиента<input type="search" value={query} maxLength={100} placeholder="Название, город, телефон или ИНН" onChange={e=>{setQuery(e.target.value);setPage(1)}}/></label>
 {!current?<p role="status">Загрузка клиентов…</p>:current.error?<p role="alert">Не удалось загрузить клиентов: {current.error} <button type="button" onClick={()=>setRetry(x=>x+1)}>Повторить поиск</button></p>:rows.length?<label>Результаты поиска<select value={rows.some(c=>c.id===value)?value:''} onChange={e=>{const c=rows.find(r=>r.id===e.target.value);if(c){setChosen({token,client:c});onChange(c.id)}}}><option value="" disabled>Выберите клиента</option>{rows.map(c=><option key={c.id} value={c.id}>{c.name} · {c.city||'город не указан'} · {c.kind} · №{c.id}</option>)}</select></label>:<p role="status">Нет доступных клиентов{query.trim()?' по запросу':' в реестре'}. {query.trim()?'Измените запрос.':'Создайте клиента в разделе «Клиенты».'}</p>}
 <div className="inline"><button type="button" disabled={!current||page===1} onClick={()=>setPage(n=>n-1)}>Предыдущие клиенты</button><small>Страница {page}</small><button type="button" disabled={!current||rows.length<50||page>=100000} onClick={()=>setPage(n=>n+1)}>Следующие клиенты</button></div>
 {selected&&<p role="status"><strong>Выбран: {selected.name}</strong> · {selected.kind} · №{selected.id}</p>}
 <label>{label}<input required={required} inputMode="numeric" pattern="[1-9][0-9]{0,18}" maxLength={19} value={value} onChange={e=>{setChosen(null);onChange(e.target.value)}}/></label><small className="muted">Выберите запись из списка; при необходимости укажите известный ID вручную. Сохранение проверяется сервером.</small></fieldset>;
}
