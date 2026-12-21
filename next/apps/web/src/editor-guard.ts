import {useCallback,useLayoutEffect} from 'react';

export type EditorGuardChange=(guard:(()=>boolean)|null)=>void;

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
