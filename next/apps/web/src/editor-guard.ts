import {useCallback,useLayoutEffect,useMemo} from 'react';

export type EditorGuardChange=(guard:(()=>boolean)|null)=>void;

/** Separate simultaneous card editors must never overwrite each other's navigation guard. */
export function useGuardGroup(onGuardChange:EditorGuardChange){
 return useMemo(()=>{
  const active=new Map<string,()=>boolean>();
  const combined=()=>Array.from(active.values()).every(guard=>guard());
  const slot=(key:string):EditorGuardChange=>guard=>{
   if(guard)active.set(key,guard);else active.delete(key);
   onGuardChange(active.size?combined:null);
  };
  return {primary:slot('primary'),secondary:slot('secondary'),tertiary:slot('tertiary'),quaternary:slot('quaternary')};
 },[onGuardChange]);
}
export function useEditorGuard(dirty:boolean,busy:boolean,onGuardChange:EditorGuardChange,uncertain=false){
 const confirmExit=useCallback(()=>{
  if(busy){window.alert('Дождитесь завершения сохранения.');return false}
  return !dirty||window.confirm(uncertain
   ?'Результат сохранения не подтверждён. Перед повторным созданием проверьте реестр. Выйти из формы?'
   :'В форме есть несохранённые изменения. Выйти без сохранения?');
 },[dirty,busy,uncertain]);
 useLayoutEffect(()=>{
  onGuardChange(confirmExit);
  const protect=(event:BeforeUnloadEvent)=>{event.preventDefault();event.returnValue=true};
  if(dirty||busy)window.addEventListener('beforeunload',protect);
  return()=>{onGuardChange(null);window.removeEventListener('beforeunload',protect)};
 },[confirmExit,onGuardChange,dirty,busy]);
 return confirmExit;
}
