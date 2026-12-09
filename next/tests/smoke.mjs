import assert from 'node:assert/strict';
const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){const r=await fetch(base+path,{method,headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)})});assert.equal(r.status,expected,`${method} ${path}: ${await r.clone().text()}`);return r.json()}
await call('summary',null,'GET',undefined,401);assert.equal((await fetch(base+'summary',{headers:{Origin:'https://example.invalid'}})).status,403);
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
const s=await call('summary',admin);assert.equal(s.mode,'demo');assert.equal(s.clients,'80');assert.equal(s.products,'8');assert.equal(s.orders,'24');assert.equal((await call('tasks',admin)).length,40);assert((await call('tasks',manager)).every(t=>t.owner_id==='2'));
const importedDetail=await call('orders/1',admin);
const imported=importedDetail.order;
assert.deepEqual(importedDetail.history[0],{id:'987654',actor_id:'1',action:'demo_history',detail:'{"заказ":"сверен"}',created:'2026-01-03T10:00:00+00:00'});
assert.equal(imported.delivery_method,'Самовывоз');
assert.equal(imported.notes,'Синтетический заказ');
for(const restricted of [manager,viewer]){
  const detail=await call('orders/1',restricted);
  assert(!('history' in detail));
  const {order}=detail;
  for(const field of ['address','delivery_method','notes','updated'])assert(!(field in order));
}
assert.match((await call('products',admin))[0].description,/демонстрационная позиция/);
const payload={name:'Демо Smoke',kind:'ИП',city:'Москва',status:'Потенциальный'};
await call('clients',viewer,'POST',payload,403);const client=await call('clients',manager,'POST',payload,201);await call('clients/'+client.id,manager,'PATCH',{...payload,status:'Активный'});assert.equal((await call('clients/'+client.id+'/360',manager)).client.status,'Активный');
const p={sku:'DEMO-SMOKE',name:'Тестовый товар',category:'Тест',retail:'12345',dealer:'10000',stock:'50',active:'1'};await call('products',manager,'POST',p,403);const product=await call('products',admin,'POST',p,201);
const task=await call('tasks',manager,'POST',{title:'Демо задача',client_id:client.id,due:'2028-02-29',status:'Открыта'},201);await call('tasks/'+task.id,manager,'PATCH',{title:'Демо задача',client_id:client.id,due:'2028-02-29',status:'Выполнена'});
const orderBody={client_id:client.id,request_id:'smoke-unique-1234567',delivery_fee:'300',items:[{product_id:product.id,quantity:'3'}]};const [order,parallelReplay]=await Promise.all([call('orders',manager,'POST',orderBody,201),call('orders',manager,'POST',orderBody,201)]);assert.equal(order.total,'37335');assert.equal(parallelReplay.id,order.id);assert.notEqual(parallelReplay.reused,order.reused);assert.equal((await call('orders',manager,'POST',orderBody,201)).id,order.id);await call('orders',manager,'POST',{...orderBody,delivery_fee:'301'},409);await call('products/'+product.id,admin,'PATCH',{...p,retail:'99999'});assert.equal((await call('orders/'+order.id,manager)).items[0].unit_price,'12345');await call('orders/'+order.id,manager,'PATCH',{status:'Отменён'});await call('orders/'+order.id,manager,'PATCH',{status:'Новый'},409);await call('orders/1',admin,'PATCH',{status:'Отменён'},403);// Sales workflow, same disposable demo database.
const leadBody={client_id:client.id,title:'Демо лид',pipeline:'B2B',source:'Вручную',need:'Подбор оборудования'};
await call('sales/leads',viewer,'POST',leadBody,403);
const lead=await call('sales/leads',manager,'POST',leadBody,201);
await call('sales/leads/'+lead.id+'/status',manager,'POST',{status:'Квалифицирован',reason:''},201);
const dbody={title:'Демо сделка',pipeline:'B2B',need:'Подбор оборудования',stage:'Переговоры',amount:'100000',probability:'50',next_action:'Подготовить КП',next_due:'2028-02-29',reason:''};
const deal=await call('sales/leads/'+lead.id+'/convert',manager,'POST',dbody,201);
assert.equal((await call('sales/leads/'+lead.id+'/convert',manager,'POST',dbody,201)).id,deal.id);
await call('sales/deals/'+deal.id,manager,'PATCH',dbody);
assert.equal((await call('sales/deals/'+deal.id,manager)).tasks.length,1);
await call('sales/deals/'+deal.id,viewer,'PATCH',dbody,403);
const qbody={title:'Демо КП',tier:'dealer',valid_until:'2099-12-31',terms:'Тест',items:[{product_id:product.id,quantity:'3',discount_bp:'1500'}]};
const quote=await call('sales/deals/'+deal.id+'/quotes',manager,'POST',qbody,201);assert.equal(quote.total,'25500');assert.equal(quote.status,'На согласовании');
await call('sales/quotes/'+quote.id+'/order',manager,'POST',undefined,409);
await call('sales/quotes/'+quote.id+'/decision',manager,'POST',{status:'Готово'},403);
await call('sales/quotes/'+quote.id+'/decision',admin,'POST',{status:'Готово'},201);
await call('products/'+product.id,admin,'PATCH',{...p,retail:'99999',dealer:'77777'});
const qo=await call('sales/quotes/'+quote.id+'/order',manager,'POST',undefined,201);assert.equal((await call('sales/quotes/'+quote.id+'/order',manager,'POST',undefined,201)).order_id,qo.order_id);
const snapshot=await call('orders/'+qo.order_id,manager);assert.equal(snapshot.items[0].unit_price,'10000');assert.equal(snapshot.order.total,'25500');
await call('sales/deals/'+deal.id+'/drafts',manager,'POST',{channel:'email',subject:'Демо',body:'Тестовый черновик'},201);
assert.equal((await call('sales/deals/'+deal.id,manager)).drafts.length,1);
await call('sales/deals/'+deal.id,manager,'PATCH',{...dbody,stage:'Проиграна'},400);
await call('sales/deals/'+deal.id,manager,'PATCH',{...dbody,stage:'Проиграна',reason:'Тест'});
await call('sales/deals/'+deal.id+'/quotes',manager,'POST',qbody,409);
console.log('Integrated demo sales smoke passed');
await call('auth/logout',manager,'POST');await call('summary',manager,'GET',undefined,401);console.log('Integrated demo core smoke passed');
