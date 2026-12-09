// Requires actual demo API and fresh PostgreSQL; not a local unit test.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
const c=await call('clients',manager,'POST',{name:'Демо AI Smoke',kind:'ИП',city:'Москва',status:'Активный'},201);
const p={external_id:'ai-smoke-call-0001',client_id:c.id,direction:'incoming',outcome:'answered',duration:'60',transcript:'Пришлите КП на R5, 2 шт.'};
const a=await call('communication/calls',manager,'POST',p,201);const payload={channel:'call',source_id:a.id};
const row=await call('ai/reviews',manager,'POST',payload,201);assert.equal((await call('ai/reviews',manager,'POST',payload,201)).id,row.id);
await call('ai/reviews',viewer,'GET',undefined,403);const d=await call('ai/reviews/'+row.id,manager);assert.equal(d.candidate.kind,'Сделка');assert.equal(d.candidate.facts[0].quote,p.transcript);
const review={decision:'approved',source_hash:d.source_hash};const path='ai/reviews/'+row.id+'/decision';assert.equal((await call(path,manager,'POST',review,201)).status,'approved');assert.equal((await call(path,manager,'POST',review,201)).status,'approved');await call(path,manager,'POST',{...review,decision:'rejected'},409);
const before=await call('communication/calls/'+a.id,manager);assert.equal(before.result,null);assert.equal(before.drafts.length,0);
const other=await call('communication/calls',admin,'POST',{...p,external_id:'ai-smoke-call-0002'},201);await call('ai/reviews',manager,'POST',{...payload,source_id:other.id},404);
const invalid={kind:'Сделка',summary:'Демо',next_action:'Уточнить',facts:[{label:'стоимость',quote:'Несуществующая цена'}],draft:''};await call('ai/reviews',manager,'POST',{...payload,candidate:invalid},400);
console.log('AI Gateway review smoke passed');
const taskPath='ai/reviews/'+row.id+'/task',taskBody={source_hash:d.source_hash,title:'Демо: уточнить КП',due:'2026-12-10'};
const task=await call(taskPath,manager,'POST',taskBody,201);assert.equal(task.reused,false);assert.equal((await call(taskPath,manager,'POST',taskBody,201)).task_id,task.task_id);await call(taskPath,manager,'POST',{...taskBody,title:'Изменить'},409);await call(taskPath,viewer,'POST',taskBody,403);
await call('ai/knowledge?q=R5',viewer,'GET',undefined,403);
const published=await call('service/knowledge',admin,'POST',{title:'DEMO-KNOWLEDGE-XYZ',category:'Тест',body:'DEMO-KNOWLEDGE-XYZ инструкция',published:'1'},201);
const privateDoc=await call('service/knowledge',admin,'POST',{title:'DEMO-KNOWLEDGE-XYZ draft',category:'Тест',body:'DEMO-KNOWLEDGE-XYZ черновик',published:'0'},201);
const evidence=await call('ai/knowledge?q=DEMO-KNOWLEDGE-XYZ',manager);assert(evidence.items.some(x=>x.id===published.id));assert(!evidence.items.some(x=>x.id===privateDoc.id));
