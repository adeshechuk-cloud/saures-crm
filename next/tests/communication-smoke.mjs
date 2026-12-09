// Run only after the previous smoke suites on a fresh synthetic PostgreSQL schema.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)})});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
await call('communication/calls',viewer,'GET',undefined,403);await call('analytics/segments',manager,'GET',undefined,403);
const client=await call('clients',manager,'POST',{name:'Демо Voice Smoke',kind:'ИП',city:'Москва',status:'Активный'},201);
const payload={external_id:'voice-smoke-00000001',client_id:client.id,direction:'incoming',outcome:'answered',duration:'60',transcript:'Пришлите КП на R5'};
const voice=await call('communication/calls',manager,'POST',payload,201);
assert.equal((await call('communication/calls',manager,'POST',payload,201)).id,voice.id);
const path='communication/calls/'+voice.id;
const p=await call(path+'/proposal',manager);assert.equal(p.kind,'Сделка');
const review=({revision,kind,title,comment,next_action,next_due,message,subject})=>({revision,kind,title,comment,next_action,next_due,message,subject});
await call(path+'/apply',manager,'POST',{...review(p),revision:'999'},409);
const applied=await call(path+'/apply',manager,'POST',review(p),201);assert(applied.deal_id&&applied.task_id);
assert.deepEqual(await call(path+'/apply',manager,'POST',review(p),201),applied);
const detail=await call(path,manager);assert.equal(detail.call.status,'Принят');assert.equal(detail.drafts.length,2);
assert.equal((await call('clients/'+client.id+'/360',manager)).calls[0].id,voice.id);
const support=await call('communication/calls',manager,'POST',{...payload,external_id:'voice-smoke-00000002',transcript:'R1 не передаёт показания'},201);
const sp=await call('communication/calls/'+support.id+'/proposal',manager);
const sr=await call('communication/calls/'+support.id+'/apply',manager,'POST',review(sp),201);assert(sr.ticket_id);
const other=await call('communication/calls',admin,'POST',{...payload,external_id:'voice-smoke-00000003'},201);
await call('communication/calls/'+other.id,manager,'GET',undefined,404);
const missed=await call('communication/calls',manager,'POST',{...payload,external_id:'voice-smoke-00000004',outcome:'missed',duration:'0',transcript:'',client_id:null},201);
const mp=await call('communication/calls/'+missed.id+'/proposal',manager);assert.equal(mp.kind,'Пропущенный');assert((await call('communication/calls/'+missed.id+'/apply',manager,'POST',review(mp),201)).task_id);
const today=new Date().toISOString().slice(0,10),month=today.slice(0,7);await call('analytics/plans',admin,'POST',{month,target:'1000000'},201);
const report=await call('analytics/summary?from=2000-01-01&to=2099-12-31',admin);assert.equal(report.plans.find(x=>x.month===month).target,'1000000');assert(report.calls.length);assert.equal(BigInt(report.orders[0].amount),report.monthly.reduce((n,x)=>n+BigInt(x.amount),0n));assert.equal(BigInt(report.orders[0].amount)-BigInt(report.orders[0].delivery),report.products.reduce((n,x)=>n+BigInt(x.amount),0n));
console.log('Communication and analytics smoke passed');
