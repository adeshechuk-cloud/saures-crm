// Run only on fresh dedicated synthetic DB after earlier smoke tests.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager');let seq=0;
async function event(kind,payload,direction='inbound'){const e=await call('integrations/events',admin,'POST',{provider:'unf',direction,event_key:'DEMO-UNF-SMOKE-'+ ++seq,kind,payload},201);return (await call('integrations/events/'+e.event.id+'/run',admin,'POST')).event}
const result=e=>{assert.equal(e.state,'succeeded',e.error_code);return JSON.parse(e.result)};
const client=await call('clients',manager,'POST',{name:'Демо УНФ',kind:'ИП',city:'Москва',status:'Активный'},201);
const product=await call('products',admin,'POST',{sku:'DEMO-UNF-SMOKE',name:'Демо контроллер',category:'Тест',retail:'10000',dealer:'8000',stock:'5',active:'1'},201);
const order=await call('orders',manager,'POST',{client_id:client.id,request_id:'unf-smoke-unique-01',delivery_fee:'0',items:[{product_id:product.id,quantity:'2'}]},201);
assert.equal(result(await event('unf.order.prepare',{order_id:order.id},'outbound')).ready,false);
for(const [entity,entity_id,external_id] of [['client',client.id,'DEMO-U-CLIENT'],['product',product.id,'DEMO-U-PRODUCT']]){const p={entity,entity_id,external_id};assert.equal(result(await event('unf.map',p)).decision,'apply');assert.equal(result(await event('unf.map',p)).decision,'duplicate');assert.equal((await event('unf.map',{...p,external_id:external_id+'-OTHER'})).error_code,'MAPPING_CONFLICT')}
assert.equal(result(await event('unf.order.prepare',{order_id:order.id},'outbound')).ready,true);
const p={external_id:'DEMO-U-PRODUCT',revision:'2',retail:'12000',dealer:'9000',stock:'7'};
assert.equal(result(await event('unf.product.snapshot',p)).decision,'apply');assert.equal(result(await event('unf.product.snapshot',p)).decision,'duplicate');assert.equal(result(await event('unf.product.snapshot',{...p,revision:'1',retail:'1'})).decision,'stale');assert.equal((await event('unf.product.snapshot',{...p,retail:'1'})).error_code,'REVISION_CONFLICT');
assert.equal((await call('products',admin)).find(x=>x.id===product.id).retail,'12000');assert.equal((await call('orders/'+order.id,manager)).items[0].unit_price,'10000');
assert.equal(result(await event('unf.map',{entity:'order',entity_id:order.id,external_id:'DEMO-U-ORDER'})).decision,'apply');assert.equal(result(await event('unf.order.prepare',{order_id:order.id},'outbound')).decision,'already_mapped');
const f={external_id:'DEMO-U-ORDER',revision:'1',invoiced:'20000',paid:'10000',realized:'0'};assert.equal(result(await event('unf.finance.snapshot',f)).unpaid,'10000');assert.equal(result(await event('unf.finance.snapshot',{...f,revision:'2',paid:'21000',realized:'20000'})).overpayment,'1000');assert.equal(result(await event('unf.finance.snapshot',f)).paid,'21000');
assert.equal((await call('integrations/unf/finance',admin)).find(x=>x.order_id===order.id).paid,'21000');await call('integrations/unf/finance',manager,'GET',undefined,403);await call('integrations/unf/mappings',manager,'GET',undefined,403);
console.log('UNF synthetic connector smoke passed');
