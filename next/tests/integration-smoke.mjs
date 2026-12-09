// Fresh demo database only. Never calls any external provider.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const a=await log('admin'),m=await log('manager');const path='integrations/events';
await call(path,m,'GET',undefined,403);await call(path,null,'GET',undefined,401);const systems=await call('integrations/providers',a);assert.equal(systems.length,9);assert(systems.every(s=>!s.enabled&&!s.network));
const input={provider:'unf',direction:'inbound',kind:'ping',event_key:'DEMO-SMOKE-INTEGRATION-1',payload:{fail_first:1}};
const first=await call(path,a,'POST',input,201);const eid=first.event.id;assert.equal(first.event.state,'queued');assert.equal((await call(path,a,'POST',input,201)).event.id,eid);await call(path,a,'POST',{...input,payload:{fail_first:2}},409);
await call(path+'/'+eid+'/run',m,'POST',undefined,403);assert.equal((await call(path+'/'+eid+'/run',a,'POST')).event.state,'retry_wait');await call(path+'/'+eid+'/run',a,'POST',undefined,409);await new Promise(r=>setTimeout(r,5200));assert.equal((await call(path+'/'+eid+'/run',a,'POST')).event.state,'succeeded');assert((await call(path+'/'+eid+'/run',a,'POST')).reused);assert.equal((await call(path+'/'+eid,a)).attempts.length,2);
const second=await call(path,a,'POST',{...input,event_key:'DEMO-SMOKE-INTEGRATION-2'},201);await call(path+'/'+second.event.id+'/cancel',a,'POST');await call(path+'/'+second.event.id+'/run',a,'POST',undefined,409);
const check=await call(path,a,'POST',{provider:'unf',direction:'outbound',kind:'order.check',event_key:'DEMO-SMOKE-INTEGRATION-3',payload:{order_id:'1'}},201);const checked=await call(path+'/'+check.event.id+'/run',a,'POST');assert.equal(checked.event.state,'succeeded');assert.equal(JSON.parse(checked.event.result).external_write,false);
console.log('Integrated simulation queue smoke passed');
