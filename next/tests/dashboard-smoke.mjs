// Run only with fresh synthetic CI DB and local authenticated API.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
await call('dashboard',null,'GET',undefined,401);
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
for(const bad of ['days=0','days=7&days=30','pipeline=unknown'])await call('dashboard?'+bad,admin,'GET',undefined,400);
const a=await call('dashboard',admin),m=await call('dashboard',manager),v=await call('dashboard',viewer);
assert.equal(a.scope,'Все сотрудники');assert.equal(m.scope,'Мои записи');assert.equal(v.tickets,null);assert.equal(v.shipments,null);assert.equal(v.messages.length,0);assert.equal(v.cloudSnapshots,null);assert.equal(m.cloudSnapshots,null);assert(a.openTasks>=m.openTasks);assert.equal(a.stages.reduce((s,x)=>s+x.count,0),a.deals);
const filtered=await call('dashboard?days=7&pipeline=B2B',admin);assert.equal(filtered.period.days,7);assert.equal(filtered.period.pipeline,'B2B');assert.equal(filtered.orders,null);assert.equal(filtered.orderTotal,null);assert(filtered.deals<=a.deals);
const stamp=new Date().toISOString().slice(0,10),title='DEMO-DASHBOARD-ADMIN-ONLY';
const task=await call('tasks',admin,'POST',{title,client_id:null,due:stamp,status:'Открыта'},201);
const aa=await call('dashboard',admin),mm=await call('dashboard',manager);assert.equal(aa.openTasks,a.openTasks+1);assert.equal(mm.openTasks,m.openTasks);assert(![...mm.tasks,...mm.recentTasks].some(t=>t.id===task.id));assert(aa.recentTasks.some(t=>t.id===task.id));
await call('tasks/'+task.id,admin,'PATCH',{expected:{title:task.title,client_id:task.client_id,due:task.due,status:task.status,owner_id:task.owner_id},data:{title,client_id:null,due:stamp,status:'Выполнена'}});assert.equal((await call('dashboard',admin)).openTasks,a.openTasks);
console.log('Integrated dashboard smoke passed');
