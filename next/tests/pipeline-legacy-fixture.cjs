// Test-only adapter for the R22 stage projection in pre-existing controller
// fixtures. Real SQL binding, constraints, and backfill require PostgreSQL QA.
const {Prisma}=require('@prisma/client');const assert=require('node:assert/strict');
function stage(entity,key,semantic){let n=0n;for(const c of `${entity}/${key}/${semantic}`)n=(n*31n+BigInt(c.codePointAt(0)))%1000000007n;return {id:n+1n,pipeline_key:key,semantic,label:semantic,legacy:true,active:true,revision:1n,sort_order:0,color:'#64748B'}}
function pipelineQuery(strings,args,getRecord){const q=Prisma.sql(strings,...args),s=q.sql,a=q.values,e=s.includes('pilot_lead_')?'lead':s.includes('pilot_deal_')?'deal':null;
 // Legacy sales fixtures intentionally contain no custom definitions. The
 // fixed fence is still mandatory on every base write after migration 014.
 if(/SELECT entity FROM saures_pilot.pilot_custom_field_fences WHERE entity=\? FOR SHARE/.test(s))return [{entity:a[0]}];
 if(/SELECT .*FROM saures_pilot.pilot_custom_field_definitions WHERE entity=/s.test(s))return [];
 // Legacy deal fixtures have not opted into item-managed pricing; parent
 // row is still locked so adoption and ordinary amount edits serialize.
 if(/SELECT id,amount FROM saures_pilot.deals WHERE id=\? FOR UPDATE/.test(s)){const row=getRecord('deal',a[0]);return row?[{id:row.id,amount:row.amount}]:[]}
 if(/SELECT managed,total_minor FROM saures_pilot.pilot_deal_item_sets WHERE deal_id=\? FOR SHARE/.test(s))return [];
 if(!e)return undefined;
 if(/SELECT s\.\* FROM .* r JOIN .* s ON s.id=r.pipeline_stage_id WHERE r.id=\?/.test(s)){const row=getRecord(e,a[0]);return row?[stage(e,row.pipeline,e==='lead'?row.status:row.stage)]:[]}
 if(/SELECT \* FROM .*_pipelines WHERE pipeline_key=\? FOR SHARE/.test(s))return [{pipeline_key:a[0],active:true}];
 if(/SELECT \* FROM .*_pipeline_stages WHERE pipeline_key=\? AND semantic=\? AND legacy AND active FOR SHARE/.test(s))return [stage(e,a[0],a[1])];
 return undefined;
}
async function history(strings,...args){const s=Prisma.sql(strings,...args);assert.match(s.sql,/INSERT INTO saures_pilot\.pilot_(lead|deal)_stage_history/);return 1}
module.exports={stage,pipelineQuery,history};
