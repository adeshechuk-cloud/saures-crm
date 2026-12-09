/* Read-only operational rules. No automatic changes, messages or external actions. */
export type RuleSource={id:bigint;owner_id:bigint;title:string;due:string;status:string};
export type RuleKind='task.overdue'|'deal.followup'|'service.response';
export type RuleHint={key:string;kind:RuleKind;id:string;title:string;owner:string;due:string;action:string};
export function automationHints(actor:{id:bigint;role:string},sources:{tasks:RuleSource[];deals:RuleSource[];tickets:RuleSource[]},now:Date):RuleHint[]{
 if(!Number.isFinite(now.getTime()))throw Error('Invalid clock');if(!['admin','manager','viewer'].includes(actor.role))throw Error('Invalid role');
 const day=now.toISOString().slice(0,10),out:RuleHint[]=[];const own=(r:RuleSource)=>actor.role==='admin'||r.owner_id===actor.id;
 const add=(kind:RuleKind,r:RuleSource,action:string)=>out.push({key:kind+':'+r.id,kind,id:String(r.id),title:r.title,owner:String(r.owner_id),due:r.due,action});
 const validDay=(v:string)=>/^\d{4}-\d{2}-\d{2}$/.test(v)&&Number.isFinite(Date.parse(v))&&new Date(v).toISOString().slice(0,10)===v;
 for(const r of sources.tasks)if(own(r)&&!['Выполнена','Отменена'].includes(r.status)&&validDay(r.due)&&r.due<day)add('task.overdue',r,'Проверить срок и выполнить задачу');
 if(actor.role!=='viewer'){
  for(const r of sources.deals)if(own(r)&&!['Успешна','Проиграна','Отложена'].includes(r.status)&&validDay(r.due)&&r.due<=day)add('deal.followup',r,'Проверить договорённость и следующее действие');
  for(const r of sources.tickets)if(own(r)&&!['Решена','Закрыта'].includes(r.status)&&Number.isFinite(Date.parse(r.due))&&Date.parse(r.due)<now.getTime())add('service.response',r,'Проверить первую реакцию и приоритет обращения');
 }
 return [...new Map(out.map(x=>[x.key,x])).values()].sort((a,b)=>a.due.localeCompare(b.due)||a.key.localeCompare(b.key));
}
