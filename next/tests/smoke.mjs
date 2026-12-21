import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)})});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
await call('summary',null,'GET',undefined,401);assert.equal((await fetch(base+'summary',{headers:{Origin:'https://example.invalid'}})).status,403);
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
const coreCall=async(token,method='GET',body,id)=>{const response=await fetch('http://127.0.0.1:8790/api/v1/admin/modules'+(id?'/'+encodeURIComponent(id):''),{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)})});return response};
assert.equal((await coreCall(null)).status,401);
assert.equal((await coreCall(manager)).status,403);
const moduleSnapshot=await (await coreCall(admin)).json();
assert.equal(moduleSnapshot.modules.length,5);
const healthFlag=moduleSnapshot.modules.find(module=>module.id==='health');
assert(healthFlag?.mutable);
assert.equal((await fetch('http://127.0.0.1:8790/api/v1/admin/modules/health',{method:'PATCH',headers:{Authorization:'Bearer '+manager,'Content-Type':'application/json'},body:JSON.stringify({enabled:!healthFlag.enabled,version:moduleSnapshot.version,reason:'synthetic smoke ACL'})})).status,403);
const flagChange=await coreCall(admin,'PATCH',{enabled:!healthFlag.enabled,version:moduleSnapshot.version,reason:'synthetic smoke version check'},'health');
assert.equal(flagChange.status,200);const changedFlag=await flagChange.json();
assert.equal(changedFlag.version,moduleSnapshot.version+1);assert.equal(changedFlag.module.enabled,!healthFlag.enabled);
assert.equal((await coreCall(admin,'PATCH',{enabled:healthFlag.enabled,version:moduleSnapshot.version,reason:'synthetic stale version'},'health')).status,409);
assert.equal((await coreCall(admin,'PATCH',{enabled:healthFlag.enabled,version:changedFlag.version,reason:'synthetic smoke restore'},'health')).status,200);
const authSnapshot=await (await coreCall(admin)).json();
assert.equal((await fetch('http://127.0.0.1:8790/api/v1/admin/modules/auth',{method:'PATCH',headers:{Authorization:'Bearer '+admin,'Content-Type':'application/json'},body:JSON.stringify({enabled:false,version:authSnapshot.version,reason:'synthetic safety check'})})).status,403);
const s=await call('summary',admin);assert.equal(s.mode,'demo');assert.equal(s.clients,'80');assert.equal(s.products,'8');assert.equal(s.orders,'24');assert.equal((await call('tasks',admin)).length,40);assert((await call('tasks',manager)).every(t=>t.owner_id==='2'));
const profile=await call('clients/1/profile',manager);
assert.equal(profile.details.phone,'+70000000001');
assert.equal(profile.dealerDetails.website,'https://example.invalid/dealer');
assert(!('phone' in (await call('clients/1/360',manager)).client));
await call('clients/1/360',viewer,'GET',undefined,404);
await call('clients/1/profile',viewer,'GET',undefined,403);
const byPhone='clients?q='+encodeURIComponent('+7 (000) 000-00-01');
assert.deepEqual((await call(byPhone,manager)).map(c=>c.id),['1']);
assert.deepEqual((await call('clients?q=0000000000',admin)).map(c=>c.id),['1']);
assert.deepEqual(await call(byPhone,viewer),[]);
assert.deepEqual((await call('clients?q='+encodeURIComponent('8 (000) 000-00-01'),manager)).map(c=>c.id),['1']);
assert.deepEqual(await call('orders?q=1',viewer),[]);
assert.deepEqual((await call('orders?q=demo-1',admin)).map(o=>o.id),['1']);
assert.deepEqual(await call('orders?q=demo-1',manager),[]);
assert.deepEqual(await call('orders?q=demo-1',viewer),[]);
assert.deepEqual(await call('orders?q=%25',admin),[]);
const migratedPhoto=await call('dispatch/photos/987654',admin);
assert.equal(migratedPhoto.mime,'image/png');
assert.equal(migratedPhoto.base64,'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf2kAAAAASUVORK5CYII=');
assert.deepEqual(await call('dispatch/photos/987654',manager),migratedPhoto);
await call('dispatch/photos/987654',viewer,'GET',undefined,403);
const importedDetail=await call('orders/1',admin);
const imported=importedDetail.order;
assert.deepEqual(importedDetail.history[0],{id:'987654',actor_id:'1',action:'demo_history',detail:'{"заказ":"сверен"}',created:'2026-01-03T10:00:00+00:00'});
assert.equal(imported.delivery_method,'Самовывоз');
assert.equal(imported.notes,'Синтетический заказ');
for(const restricted of [manager,viewer])await call('orders/1',restricted,'GET',undefined,404);
assert.match((await call('products',admin))[0].description,/демонстрационная позиция/);
const payload={name:'Демо Smoke',kind:'ИП',city:'Москва',status:'Потенциальный'};
await call('clients',viewer,'POST',payload,403);const client=await call('clients',manager,'POST',payload,201);await call('clients/'+client.id,manager,'PATCH',{expected:{...payload,owner_id:client.owner_id},data:{...payload,status:'Активный'}});assert.equal((await call('clients/'+client.id+'/360',manager)).client.status,'Активный');
const p={sku:'DEMO-SMOKE',name:'Тестовый товар',category:'Тест',retail:'12345',dealer:'10000',stock:'50',active:'1'};await call('products',manager,'POST',p,403);const product=await call('products',admin,'POST',p,201);
const task=await call('tasks',manager,'POST',{title:'Демо задача',client_id:client.id,due:'2028-02-29',status:'Открыта'},201);await call('tasks/'+task.id,manager,'PATCH',{expected:{title:task.title,client_id:task.client_id,due:task.due,status:task.status,owner_id:task.owner_id},data:{title:'Демо задача',client_id:client.id,due:'2028-02-29',status:'Выполнена'}});
const orderBody={client_id:client.id,request_id:'smoke-unique-1234567',delivery_fee:'300',items:[{product_id:product.id,quantity:'3'}]};const [order,parallelReplay]=await Promise.all([call('orders',manager,'POST',orderBody,201),call('orders',manager,'POST',orderBody,201)]);assert.equal(order.total,'37335');assert.equal(parallelReplay.id,order.id);assert.notEqual(parallelReplay.reused,order.reused);assert.equal((await call('orders',manager,'POST',orderBody,201)).id,order.id);await call('orders',manager,'POST',{...orderBody,delivery_fee:'301'},409);await call('products/'+product.id,admin,'PATCH',{expected:p,data:{...p,retail:'99999'}});assert.equal((await call('orders/'+order.id,manager)).items[0].unit_price,'12345');await call('orders/'+order.id,manager,'PATCH',{status:'Отменён'});await call('orders/'+order.id,manager,'PATCH',{status:'Новый'},409);await call('orders/1',admin,'PATCH',{status:'Отменён'},403);// Sales workflow, same disposable demo database.
const ownOrderQuery='orders?q=2-'+orderBody.request_id;
assert.deepEqual((await call(ownOrderQuery,manager)).map(o=>o.id),[order.id]);
assert.deepEqual(await call(ownOrderQuery,viewer),[]);
const leadBody={client_id:client.id,title:'Демо лид',pipeline:'B2B',source:'Вручную',need:'Подбор оборудования'};
await call('sales/leads',viewer,'POST',leadBody,403);
const lead=await call('sales/leads',manager,'POST',leadBody,201);
await call('sales/leads/'+lead.id+'/status',manager,'POST',{status:'Квалифицирован',reason:''},201);
const dbody={title:'Демо сделка',pipeline:'B2B',need:'Подбор оборудования',stage:'Переговоры',amount:'100000',probability:'50',next_action:'Подготовить КП',next_due:'2028-02-29',reason:''};
const deal=await call('sales/leads/'+lead.id+'/convert',manager,'POST',dbody,201);
assert.equal((await call('sales/leads/'+lead.id+'/convert',manager,'POST',dbody,201)).id,deal.id);
const dealExpected={...dbody,client_id:deal.client_id,owner_id:deal.owner_id,lead_id:deal.lead_id};
await call('sales/deals/'+deal.id,manager,'PATCH',{expected:dealExpected,data:dbody});
assert.equal((await call('sales/deals/'+deal.id,manager)).tasks.length,1);
await call('sales/deals/'+deal.id,viewer,'PATCH',dbody,403);
assert(!(await call('sales/leads',viewer)).some(l=>l.id===lead.id));
assert(!(await call('sales/deals',viewer)).some(d=>d.id===deal.id));
await call('sales/deals/'+deal.id,viewer,'GET',undefined,404);
const qbody={title:'Демо КП',tier:'dealer',valid_until:'2099-12-31',terms:'Тест',items:[{product_id:product.id,quantity:'3',discount_bp:'1500'}]};
const quote=await call('sales/deals/'+deal.id+'/quotes',manager,'POST',qbody,201);assert.equal(quote.total,'25500');assert.equal(quote.status,'На согласовании');await call('sales/quotes/'+quote.id,viewer,'GET',undefined,404);
await call('sales/quotes/'+quote.id+'/order',manager,'POST',undefined,409);
await call('sales/quotes/'+quote.id+'/decision',manager,'POST',{status:'Готово'},403);
await call('sales/quotes/'+quote.id+'/decision',admin,'POST',{status:'Готово'},201);
await call('products/'+product.id,admin,'PATCH',{expected:{...p,retail:'99999'},data:{...p,retail:'99999',dealer:'77777'}});
const qo=await call('sales/quotes/'+quote.id+'/order',manager,'POST',undefined,201);assert.equal((await call('sales/quotes/'+quote.id+'/order',manager,'POST',undefined,201)).order_id,qo.order_id);
const snapshot=await call('orders/'+qo.order_id,manager);assert.equal(snapshot.items[0].unit_price,'10000');assert.equal(snapshot.order.total,'25500');
await call('sales/deals/'+deal.id+'/drafts',manager,'POST',{channel:'email',subject:'Демо',body:'Тестовый черновик'},201);
assert.equal((await call('sales/deals/'+deal.id,manager)).drafts.length,1);
await call('sales/deals/'+deal.id,manager,'PATCH',{expected:dealExpected,data:{...dbody,stage:'Проиграна'}},400);
await call('sales/deals/'+deal.id,manager,'PATCH',{expected:dealExpected,data:{...dbody,stage:'Проиграна',reason:'Тест'}});
await call('sales/deals/'+deal.id+'/quotes',manager,'POST',qbody,409);
console.log('Integrated demo sales smoke passed');

await import('./health-api.cjs');
// W1.1 development contract. The legacy URLs exercise the same service.
const platform = 'http://127.0.0.1:8790/api/v1/';
for (const path of ['health/live', 'ready']) {
  const response = await fetch(platform + path);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get('cache-control'), 'no-store');
  assert.deepEqual(await response.json(), {ok:true});
  assert.equal((await fetch(platform + path, {headers:{Origin:'https://example.invalid'}})).status, 403);
}
const schemaResponse = await fetch(platform + 'openapi.json');
assert.equal(schemaResponse.status, 200);
const schema = await schemaResponse.json();
assert.equal(schema.openapi, '3.0.3');
const traceContract = schema.paths['/api/v1/admin/core'].get.responses['200']
  .content['application/json'].schema.properties.monitoring.properties.traces.properties;
assert.equal(traceContract.recent.maxItems, traceContract.limit.enum[0]);
assert.equal(traceContract.recent.items.additionalProperties, false);
assert.equal(traceContract.recent.items.properties.database.additionalProperties, false);
assert.deepEqual(Object.keys(schema.paths).sort(), ['/api/v1/admin/core','/api/v1/admin/modules','/api/v1/admin/modules/{id}','/api/v1/health/live','/api/v1/ready']);
assert.equal(schema.paths['/api/v1/admin/modules/{id}'].patch.requestBody.content['application/json'].schema.additionalProperties, false);
assert.equal(schema.paths['/api/v1/admin/modules/{id}'].patch.responses[409].description.includes('устарела'), true);
assert.equal(schema.paths['/api/v1/ready'].get.responses[503].content['application/json'].schema.properties.statusCode.enum[0], 503);
const docs = await fetch(platform + 'docs');
assert.equal(docs.status, 200);
assert.match(docs.headers.get('content-security-policy'), /script-src 'self'/);
assert.match(await docs.text(), /swagger-ui-bundle\.js/);
for (const asset of ['swagger-ui.css','swagger-ui-bundle.js','init.js']) {
  const response = await fetch(platform + 'docs/' + asset);
  assert.equal(response.status, 200);
  assert((await response.arrayBuffer()).byteLength > 30);
}
assert.equal((await fetch(platform + 'docs/package.json')).status, 404);
const diagnosticsUrl = platform + 'admin/core';
assert.equal((await fetch(diagnosticsUrl)).status, 401);
for (const token of [manager, viewer]) {
  assert.equal((await fetch(diagnosticsUrl, {headers:{Authorization:'Bearer '+token}})).status, 403);
}
const telemetryFixture = 'DEMO-UNTRUSTED-REQUEST-FIXTURE';
const unmatched = await fetch(platform + 'no-handler-' + telemetryFixture + '?token=' + telemetryFixture,
  {headers:{'X-Request-Id':telemetryFixture}});
assert.equal(unmatched.status, 404);
assert.notEqual(unmatched.headers.get('x-request-id'), telemetryFixture);
const tracedSummary = await Promise.all([admin, manager].map(token =>
  fetch(platform.replace('/v1/', '/pilot/') + 'summary?trace=' + telemetryFixture,
    {headers:{Authorization:'Bearer '+token}})));
const traceIds = new Set(tracedSummary.map(response => response.headers.get('x-request-id')));
assert.equal(traceIds.size, 2);
for (const response of tracedSummary) {
  assert.equal(response.status, 200);
  await response.json();
}
const diagnostics = await fetch(diagnosticsUrl, {headers:{Authorization:'Bearer '+admin}});
assert.equal(diagnostics.status, 200);
assert.match(diagnostics.headers.get('x-request-id'), /^[0-9a-f-]{36}$/);
const {monitoring, ...coreDiagnostics} = await diagnostics.json();
assert.deepEqual(coreDiagnostics, {
  queue:{state:'disabled',counts:null},
  scope:'synthetic-core',
  dependencyOrder:['database','health','auth','outbox-lifecycle','core-diagnostics'],
  modules:[
    ...['database','health','auth','outbox-lifecycle','core-diagnostics'].map(id=>({id,available:true,unavailableReasons:[],unavailableOptionalDependencies:[]})),
  ],
  featureFlags:{liveModelTransport:false,genericHttpTransport:false,externalDispatch:false},
});
assert(monitoring.postgres.connections > 0);
assert(monitoring.postgres.visibleLockWaits >= 0);
assert(monitoring.process.rssBytes > 0);
const summaryMetric = monitoring.http.routes.find(row => row.route === '/api/pilot/summary' && row.method === 'GET');
assert(summaryMetric.requests > 0);
assert.equal(summaryMetric.latencyCount.reduce((sum, count) => sum + count), summaryMetric.requests);
assert(monitoring.http.routes.length <= monitoring.http.groupLimit);
assert(monitoring.http.routes.some(row => row.route === 'OTHER' && row.clientErrors > 0));
assert(!JSON.stringify(monitoring).includes(telemetryFixture));
assert(monitoring.traces.recent.length <= monitoring.traces.limit);
for (const requestId of traceIds) {
  const trace = monitoring.traces.recent.find(entry => entry.requestId === requestId);
  assert.equal(trace.route, '/api/pilot/summary');
  assert.equal(trace.statusCode, 200);
  assert(trace.database.operations > 0);
  assert.equal(trace.database.errors, 0);
  assert(trace.database.workMicros >= 0);
  assert.deepEqual(Object.keys(trace.database).sort(), ['errors', 'operations', 'workMicros']);
}
const {dependencyOrder} = await import('../dist/api/apps/api/src/core-diagnostics.js');
for (const [manifests, reason] of [
  [[{id:'one',version:'1.0.0',optional:false,mutable:true,dependencies:[{id:'missing',minimumVersion:'1.0.0',maximumExclusiveVersion:'2.0.0',required:true}]}], /Required Core module unavailable/],
  [[{id:'one',version:'1.0.0',optional:false,mutable:true,dependencies:[{id:'two',minimumVersion:'1.0.0',maximumExclusiveVersion:'2.0.0',required:true}]},
    {id:'two',version:'1.0.0',optional:false,mutable:true,dependencies:[{id:'one',minimumVersion:'1.0.0',maximumExclusiveVersion:'2.0.0',required:true}]}], /cycle/],
  [[{id:'one',version:'1.0.0',optional:false,mutable:true,dependencies:[]},{id:'one',version:'1.0.0',optional:false,mutable:true,dependencies:[]}], /Duplicate/],
]) assert.throws(() => dependencyOrder(manifests), reason);

await call('auth/logout',manager,'POST');await call('summary',manager,'GET',undefined,401);console.log('Integrated demo core smoke passed');
