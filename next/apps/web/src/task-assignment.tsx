import React,{useEffect,useLayoutEffect,useRef,useState} from 'react';
import {ApiError} from './edit-snapshot';
import {useEditorGuard,type EditorGuardChange} from './editor-guard';
import type {CustomFieldsRequester} from './custom-fields';
import {validAssignmentAck,readAssignedCreateIntent,clearAssignedCreateIntent,validAssignedCreateAck,type AssignedCreateIntent,type Assignee,type AssignmentSnapshot} from './task-assignment-data';
export function AssignedTaskRecovery({intent,actor,request,token,onGuardChange,onSaved}:{intent:AssignedCreateIntent;actor:string;request:CustomFieldsRequester;token:string;onGuardChange:EditorGuardChange;onSaved:()=>void}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('');const pending=useRef<AbortController>();
 useEditorGuard(false,busy,onGuardChange);
 useEffect(()=>()=>pending.current?.abort(),[]);
 async function retry(){
  if(pending.current)return;const a=new AbortController();pending.current=a;setBusy(true);setError('');
  try{const saved=readAssignedCreateIntent(actor,sessionStorage);if(!saved||JSON.stringify(saved)!==JSON.stringify(intent))throw Error('Сохранённый запрос изменился. Обновите страницу.');const ack=await request<object>('tasks/assigned',token,'POST',saved,a.signal);if(a.signal.aborted)return;if(!validAssignedCreateAck(ack,saved))throw Error('Результат назначения не подтверждён.');clearAssignedCreateIntent(actor,saved,sessionStorage);onSaved()}
  catch(e){if(!a.signal.aborted)setError(e instanceof Error?e.message:'Результат назначения не подтверждён.')}
  finally{pending.current=undefined;if(!a.signal.aborted)setBusy(false)}
 }
 return <section className="editor" aria-label="Восстановление назначения"><h2>Проверка предыдущего назначения</h2><p>Результат создания назначенной задачи не подтверждён. Повторяется только сохранённый запрос с тем же ключом и составом; новые назначения временно недоступны.</p><p>{intent.title} · Ответственный ID {intent.owner_id} · Клиент {intent.client_id??'—'} · Срок {intent.due} · {intent.status}</p>{error&&<p role="alert">{error}</p>}<button disabled={busy} onClick={()=>void retry()}>{busy?'Проверка…':'Повторить сохранённое назначение'}</button></section>
}
export function AssignmentDialog({snapshot,assignees,request,token,onGuardChange,onClose,onSaved}:{snapshot:AssignmentSnapshot;assignees:Assignee[];request:CustomFieldsRequester;token:string;onGuardChange:EditorGuardChange;onClose:(refresh:boolean)=>void;onSaved:()=>void}){
 const [owner,setOwner]=useState(''),[busy,setBusy]=useState(false),[locked,setLocked]=useState(false),[error,setError]=useState('');const dialog=useRef<HTMLDialogElement>(null),pending=useRef<AbortController>();
 const confirmExit=useEditorGuard(!!owner||locked,busy,onGuardChange,locked);
 useLayoutEffect(()=>{const d=dialog.current;if(d&&!d.open)d.showModal();return()=>d?.close()},[]);
 useEffect(()=>()=>pending.current?.abort(),[]);
 async function save(){if(pending.current||locked||!assignees.some(a=>a.id===owner&&a.id!==snapshot.owner_id)||!window.confirm('Изменить ответственного за задачу?'))return;const a=new AbortController();pending.current=a;setBusy(true);setError('');try{const v=await request<object>('tasks/'+encodeURIComponent(snapshot.id!)+'/assign',token,'POST',{owner_id:owner,expected:snapshot},a.signal);if(a.signal.aborted)return;if(!validAssignmentAck(v,snapshot,owner))throw Error('Переназначение не подтверждено.');onSaved()}catch(e){if(!a.signal.aborted){setError(e instanceof Error?e.message:'Переназначение недоступно');if(!(e instanceof ApiError&&e.status===400))setLocked(true)}}finally{pending.current=undefined;if(!a.signal.aborted)setBusy(false)}}
 return <dialog ref={dialog} className="custom-field-dialog" aria-label="Переназначение задачи" onCancel={e=>{e.preventDefault();if(confirmExit())onClose(locked)}}><h2>Переназначение задачи №{snapshot.id}</h2><p>{snapshot.title} · Текущий ответственный ID {snapshot.owner_id}</p><p className="muted">Только открытая задача без бизнес-связей; сервер проверяет назначение и права на клиента.</p><form className="editor" onSubmit={e=>{e.preventDefault();void save()}}><label>Новый ответственный<select disabled={busy||locked} value={owner} onChange={e=>setOwner(e.target.value)}><option value="">Выберите сотрудника</option>{assignees.filter(a=>a.id!==snapshot.owner_id).map(a=><option key={a.id} value={a.id}>{a.name} · ID {a.id}</option>)}</select></label>{error&&<p role="alert">{error}</p>}{locked&&<p>Состояние задачи не подтверждено. Обновите список перед новым назначением.</p>}<button disabled={busy||locked||!owner}>Назначить</button><button type="button" disabled={busy} onClick={()=>{if(confirmExit())onClose(locked)}}>{locked?'Отменить и обновить список':'Отмена'}</button></form></dialog>;
}
