// Run only on fresh dedicated synthetic DB after earlier CI smoke tests.
import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)}),signal:AbortSignal.timeout(10000)});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');let seq=0;
async function event(kind,payload){const e=await call('integrations/events',admin,'POST',{provider:'cdek',direction:'inbound',event_key:'DEMO-CDEK-SMOKE-'+ ++seq,kind,payload},201);return (await call('integrations/events/'+e.event.id+'/run',admin,'POST')).event}
const result=e=>{assert.equal(e.state,'succeeded',e.error_code);return JSON.parse(e.result)};
const client=await call('clients',manager,'POST',{name:'Демо СДЭК',kind:'ИП',city:'Москва',status:'Активный'},201);
const product=await call('products',admin,'POST',{sku:'DEMO-CDEK-SMOKE',name:'Демо контроллер',category:'Тест',retail:'10000',dealer:'8000',stock:'5',active:'1'},201);
const make=(actor,key)=>call('orders',actor,'POST',{client_id:client.id,request_id:key,delivery_fee:'50000',items:[{product_id:product.id,quantity:'2'}]},201);
const order=await make(manager,'cdek-smoke-unique-01'),other=await make(admin,'cdek-smoke-unique-02');
const path='logistics/orders/'+order.id;const before=(await call('orders/'+order.id,manager)).order;
assert.equal((await call(path,manager)).shipment,null);await call(path,viewer,'GET',undefined,403);await call(path,null,'GET',undefined,401);await call('logistics/orders/'+other.id,manager,'GET',undefined,404);
const quoted_at=new Date(Date.now()-60000).toISOString(),expires_at=new Date(Date.now()+3600000).toISOString();
const q={quote_ref:'DEMO-CDEK-Q',order_id:order.id,service:'pickup',destination_ref:'DEMO-PVZ',fee_kopecks:'45000',min_days:'2',max_days:'4',quoted_at,expires_at};
assert.equal(result(await event('cdek.quote.snapshot',q)).decision,'created');assert.equal(result(await event('cdek.quote.snapshot',q)).decision,'duplicate');assert.equal((await event('cdek.quote.snapshot',{...q,fee_kopecks:'1'})).error_code,'QUOTE_CONFLICT');
const s={shipment_ref:'DEMO-CDEK-S',tracking_ref:'DEMO-CDEK-T',order_id:order.id,quote_ref:q.quote_ref,revision:'1',observed_at:quoted_at,status:'created'};
assert.equal((await event('cdek.shipment.snapshot',{...s,order_id:other.id})).error_code,'QUOTE_MAPPING_CONFLICT');assert.equal(result(await event('cdek.shipment.snapshot',s)).decision,'created');const next={...s,revision:'2',observed_at:new Date().toISOString(),status:'delivered'};assert.equal(result(await event('cdek.shipment.snapshot',next)).decision,'updated');assert.equal(result(await event('cdek.shipment.snapshot',s)).decision,'duplicate');assert.equal((await event('cdek.shipment.snapshot',{...next,revision:'3',status:'in_transit'})).error_code,'STATUS_REGRESSION');
const d=await call(path,manager);assert.equal(d.quotes[0].freshness,'valid');assert.equal(d.shipment.status,'delivered');assert.equal(d.history.length,2);const after=(await call('orders/'+order.id,manager)).order;assert.equal(after.total,before.total);assert.equal(after.delivery_fee,before.delivery_fee);assert.equal(after.shipping,before.shipping);assert.equal(after.payment,before.payment);assert.equal((await call(path,admin)).shipment.tracking_ref,s.tracking_ref);console.log('CDEK synthetic connector smoke passed');
