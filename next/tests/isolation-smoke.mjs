// Runs against dedicated demo API after other smoke suites.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
const a=await call('clients',admin,'POST',{name:'Демо изоляция задач',kind:'ИП',city:'Москва',status:'Активный'},201);
const p={client_id:a.id,title:'DEMO PRIVATE',due:'2099-12-31',status:'Открыта'};const secret=await call('tasks',admin,'POST',p,201);const mine=await call('tasks',manager,'POST',{...p,title:'DEMO OWN'},201);
assert((await call('tasks',admin)).some(t=>t.id===secret.id));assert((await call('tasks',manager)).every(t=>t.owner_id==='2'));assert((await call('tasks',viewer)).every(t=>t.owner_id==='3'));
for(const [token,expected] of [[admin,[secret.id,mine.id]],[manager,[mine.id]],[viewer,[]]]){const d=await call('clients/'+a.id+'/360',token);assert.deepEqual(d.tasks.map(t=>t.id).sort(),expected.sort());}
await call('tasks/'+secret.id,manager,'PATCH',p,404);await call('tasks/'+mine.id,manager,'PATCH',{...p,client_id:null},409);await call('tasks/'+mine.id,manager,'PATCH',{...p,status:'Выполнена'});console.log('Task isolation smoke passed');
