// Runs against dedicated synthetic API after other smoke suites.
import assert from 'node:assert/strict';

const base='http://127.0.0.1:8790/api/pilot/';
async function call(path,token,method='GET',body,expected=200){
 const headers=token?{Authorization:'Bearer '+token}:{};
 if(body!==undefined)headers['Content-Type']='application/json';
 const response=await fetch(base+path,{method,headers,body:JSON.stringify(body),signal:AbortSignal.timeout(10000)});
 assert.equal(response.status,expected,method+' '+path);
 return response.json();
}
const log=async role=>(await call('auth/login',null,'POST',{login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD']})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
const client={kind:'ИП',city:'Москва',status:'Активный'};
const initialClients=await call('summary',manager);
const own=await call('clients',manager,'POST',{...client,name:'DEMO ACL own client'},201);
const foreign=await call('clients',admin,'POST',{...client,name:'DEMO ACL private client'},201);
const scope=await call('summary',manager);
assert.equal(BigInt(scope.clients)-BigInt(initialClients.clients),1n);
for(const token of [manager,viewer]){
 for(const query of [foreign.id,foreign.name])assert.deepEqual(await call('clients?q='+encodeURIComponent(query),token),[]);
 const hidden=await call('clients/'+foreign.id+'/360',token,'GET',undefined,404);
 const missing=await call('clients/9999999999/360',token,'GET',undefined,404);
 assert.deepEqual(hidden,missing);
}
await call('clients/'+foreign.id+'/profile',manager,'GET',undefined,404);
await call('clients/'+foreign.id,manager,'PATCH',{...client,name:'Blocked edit'},404);
await call('clients/'+own.id,manager,'PATCH',{expected:{...client,name:own.name,owner_id:own.owner_id},data:{...client,name:own.name,owner_id:'1'}},400);

const task={client_id:own.id,title:'DEMO ACL private task',due:'2099-12-31',status:'Открыта'};
const secret=await call('tasks',admin,'POST',task,201);
const mine=await call('tasks',manager,'POST',{...task,title:'DEMO ACL own task'},201);
await call('tasks',manager,'POST',{...task,client_id:foreign.id},400);
assert((await call('tasks',admin)).some(t=>t.id===secret.id));
assert((await call('tasks',manager)).every(t=>t.owner_id==='2'));
assert((await call('tasks',viewer)).every(t=>t.owner_id==='3'));
for(const [token,expected] of [[admin,[secret.id,mine.id]],[manager,[mine.id]]]){
 const detail=await call('clients/'+own.id+'/360',token);
 assert.deepEqual(detail.tasks.map(t=>t.id).sort(),expected.sort());
}
await call('clients/'+own.id+'/360',viewer,'GET',undefined,404);
await call('tasks/'+secret.id,manager,'PATCH',task,404);
const mineExpected={title:mine.title,client_id:mine.client_id,status:mine.status,due:mine.due,owner_id:mine.owner_id};
await call('tasks/'+mine.id,manager,'PATCH',{expected:mineExpected,data:{...task,client_id:null}},409);
await call('tasks/'+mine.id,manager,'PATCH',{expected:mineExpected,data:{...task,status:'Выполнена'}});

const lead={client_id:own.id,title:'DEMO ACL private lead',pipeline:'B2B',source:'Вручную',need:'Demo'};
const privateLead=await call('sales/leads',admin,'POST',lead,201);
await call('sales/leads',manager,'POST',{...lead,client_id:foreign.id},400);
await call('sales/leads/'+privateLead.id+'/status',manager,'POST',{status:'Квалифицирован',reason:''},404);

const makeDeal=(client_id,amount)=>({client_id,deal:{
 title:'DEMO ACL deal',pipeline:'B2B',need:'Demo',stage:'Переговоры',amount,
 probability:'50',next_action:'Follow up',next_due:'2099-12-31',reason:'',
}});
const initialSales=await call('sales/summary',manager);
const initialAdminSales=await call('sales/summary',admin);
const privateDealInput=makeDeal(own.id,'880000');
privateDealInput.deal.title='DEMO PRIVATE DEAL SEARCH';
const privateDeal=await call('sales/deals',admin,'POST',privateDealInput,201);
const managerDeal=await call('sales/deals',manager,'POST',makeDeal(own.id,'4200'),201);
await call('sales/deals',manager,'POST',makeDeal(foreign.id,'9999'),400);
await call('sales/deals/'+privateDeal.id,manager,'GET',undefined,404);
for(const query of [privateDeal.id,privateDealInput.deal.title]){
 assert.deepEqual(await call('sales/deals?q='+encodeURIComponent(query),manager),[]);
 assert.deepEqual((await call('sales/deals?q='+encodeURIComponent(query),admin)).map(row=>row.id),[privateDeal.id]);
}
assert.deepEqual((await call('sales/deals?q='+managerDeal.id,manager)).map(row=>row.id),[managerDeal.id]);
await call('sales/deals/'+privateDeal.id,manager,'PATCH',makeDeal(own.id,'1').deal,404);
await call('sales/deals/'+managerDeal.id,viewer,'GET',undefined,404);
const own360=await call('clients/'+own.id+'/360',manager);
assert(!own360.leads.some(row=>row.id===privateLead.id));
assert.deepEqual(own360.deals.map(row=>row.id),[managerDeal.id]);
for(const field of ['finance','details','requisites'])assert(!(field in own360));
const admin360=await call('clients/'+own.id+'/360',admin);
assert(admin360.leads.some(row=>row.id===privateLead.id));
assert(admin360.deals.some(row=>row.id===privateDeal.id));
const sales=await call('sales/summary',manager),adminSales=await call('sales/summary',admin);
assert.equal(BigInt(sales.amount)-BigInt(initialSales.amount),4200n);
assert.equal(BigInt(sales.weighted)-BigInt(initialSales.weighted),2100n);
assert.equal(BigInt(sales.count)-BigInt(initialSales.count),1n);
assert.equal(BigInt(adminSales.amount)-BigInt(initialAdminSales.amount),884200n);

const product=(await call('products?active=1',admin))[0];
const quote=await call('sales/deals/'+privateDeal.id+'/quotes',admin,'POST',{
 title:'DEMO ACL self-approval denied',tier:'retail',valid_until:'2099-12-31',terms:'Demo',
 items:[{product_id:product.id,quantity:'1',discount_bp:'1500'}],
},201);
assert.equal(quote.status,'На согласовании');
await call('sales/quotes/'+quote.id,manager,'GET',undefined,404);
await call('sales/quotes/'+quote.id+'/decision',admin,'POST',{status:'Готово'},403);
assert.equal((await call('sales/quotes/'+quote.id,admin)).quote.status,quote.status);
const impersonated=await fetch(base+'analytics/summary',{headers:{Authorization:'Bearer '+manager,'X-Role':'admin'}});
assert.equal(impersonated.status,403);
console.log('Scoped client, linked records, deal aggregation and separation-of-duty smoke passed');

// Exercise a stale authenticated request using the real guard and mutator.
const {AuthGuard,SecurityController}=await import('../dist/api/apps/api/src/auth.js');
const {SalesController}=await import('../dist/api/apps/api/src/sales.js');
const {CustomerAdminController}=await import('../dist/api/apps/api/src/customer.js');
const {DispatchController}=await import('../dist/api/apps/api/src/partner.js');
const {ServiceController}=await import('../dist/api/apps/api/src/service.js');
const {CommunicationController}=await import('../dist/api/apps/api/src/communication.js');
const {Database}=await import('../dist/api/apps/api/src/db.js');
const db=new Database();
await db.onModuleInit();
try{
 const guard=new AuthGuard(db),security=new SecurityController(db),salesController=new SalesController(db);
 async function authorize(token){
  const request={headers:{authorization:'Bearer '+token}};
  assert.equal(await guard.canActivate({switchToHttp:()=>({getRequest:()=>request})}),true);
  return request;
 }
 const stale=await authorize(await log('manager')),operator=await authorize(admin);
 const session=(await security.list(stale,'2')).find(row=>row.current);
 assert(session);
 assert.deepEqual(await security.revoke(operator,'2',{handle:session.handle}),{revoked:1});
 const count=await db.deal.count(),audit=await db.pilotAudit.count();
 await assert.rejects(()=>salesController.createDeal(stale,makeDeal(own.id,'1')),{status:401});
 assert.equal(await db.deal.count(),count);
 assert.equal(await db.pilotAudit.count(),audit);

 const racing=await authorize(await log('manager'));
 // Login is audited. Capture the baseline after creating the racing session.
 const racingAudit=await db.pilotAudit.count();
 const {pending,waited}=await db.$transaction(async tx=>{
  const [{pid}]=await tx.$queryRaw`SELECT pg_backend_pid() AS pid`;
  await tx.$queryRaw`SELECT user_id FROM pilot_credentials WHERE user_id=${racing.actor.id} FOR UPDATE`;
  const pending=salesController.createDeal(racing,makeDeal(own.id,'8')).then(
   ()=>201,error=>error.status,
  );
  let waited=false;
  const deadline=Date.now()+3500;
  while(Date.now()<deadline && !waited){
   await tx.$queryRaw`SELECT pg_stat_clear_snapshot()::text`;
   const [probe]=await tx.$queryRaw`
    SELECT EXISTS(SELECT FROM pg_stat_activity
     WHERE ${pid}=ANY(pg_blocking_pids(pid))) AS waited`;
   waited=probe.waited;
   if(!waited)await new Promise(resolve=>setTimeout(resolve,20));
  }
  await tx.pilotSession.deleteMany({where:{digest:racing.digest}});
  return {pending,waited};
 },{timeout:6000});
 const racingStatus=await pending;
 assert.equal(waited,true,'domain write must have reached the credential lock before revocation');
 assert([401,409].includes(racingStatus),'revoked write must fail closed');
 assert.equal(await db.deal.count(),count);
 assert.equal(await db.pilotAudit.count(),racingAudit);

 // Change the synthetic authorization between guard and transaction. Restore
 // the test-only fixture user immediately even if the denial check fails.
 const downgraded=await authorize(manager);
 await db.user.update({where:{id:downgraded.actor.id},data:{role:'viewer'}});
 try{
  await assert.rejects(()=>salesController.createDeal(downgraded,makeDeal(own.id,'1')),{status:403});
 }finally{
  await db.user.update({where:{id:downgraded.actor.id},data:{role:'manager'}});
 }
 assert.equal(await db.deal.count(),count);
 assert.equal(await db.pilotAudit.count(),racingAudit);

 // Customer access administration must recheck the same staff authority as
 // other domain commands, including after guard admission and before writes.
 const customers=new CustomerAdminController(db);
 const customerInput={client_id:own.id,login:'acl-customer-admin-probe',password:'Synthetic-Customer-ACL-1'};
 const customer=await customers.create(operator,customerInput);
 const customerId=String(customer.id);
 const revokedAdmin=await authorize(await log('admin'));
 const currentAdminSession=(await security.list(revokedAdmin,String(revokedAdmin.actor.id))).find(row=>row.current);
 assert(currentAdminSession);
 assert.deepEqual(await security.revoke(operator,String(revokedAdmin.actor.id),{handle:currentAdminSession.handle}),{revoked:1});
 const accountCount=await db.customerAccount.count();
 const customerAudit=await db.pilotAudit.count();
 const candidate={...customerInput,login:'acl-customer-denied-probe'};
 const dispatch=new DispatchController(db),service=new ServiceController(db),communication=new CommunicationController(db);
 const sideEffects=()=>Promise.all([
  db.partnerUser.count(),db.partnerRequest.count(),db.serviceObject.count(),
  db.serviceKnowledge.count(),db.call.count(),
 ]);
 const sideEffectBaseline=await sideEffects();
 const commands=request=>[
  ()=>dispatch.createAccount(request,{dealer_id:'1',name:'ACL probe',role:'owner',login:'acl-partner-denied',password:candidate.password}),
  ()=>dispatch.create(request,{client_id:own.id,title:'DEMO denied dispatch',kind:'Монтаж',address:'Demo',need:'Demo'}),
  ()=>service.createObject(request,{client_id:own.id,name:'DEMO denied service',address:'Demo',kind:'Офис',notes:''}),
  ()=>service.createKnowledge(request,{title:'DEMO denied knowledge',category:'Demo',body:'Demo',published:'0'}),
  ()=>communication.create(request,{external_id:'acl-voice-denied-0001',client_id:own.id,direction:'incoming',outcome:'answered',duration:'60',transcript:'Demo'}),
  ()=>customers.create(request,candidate),
  ()=>customers.restoreMigrated(request,'1',{login:candidate.login,password:candidate.password}),
  ()=>customers.disable(request,customerId),
 ];
 for(const command of commands(revokedAdmin))await assert.rejects(command,{status:401});
 const oldAdmin=await authorize(admin);
 await db.user.update({where:{id:oldAdmin.actor.id},data:{role:'viewer'}});
 try{
  for(const command of commands(oldAdmin))await assert.rejects(command,{status:403});
 }finally{
  await db.user.update({where:{id:oldAdmin.actor.id},data:{role:'admin'}});
 }
 const customerRace=await db.$transaction(async tx=>{
  const [{pid}]=await tx.$queryRaw`SELECT pg_backend_pid() AS pid`;
  await tx.$queryRaw`SELECT user_id FROM pilot_credentials WHERE user_id=${oldAdmin.actor.id} FOR UPDATE`;
  const pending=customers.disable(oldAdmin,customerId).then(()=>200,error=>error.status);
  let waited=false;
  const deadline=Date.now()+3500;
  while(Date.now()<deadline&&!waited){
   await tx.$queryRaw`SELECT pg_stat_clear_snapshot()::text`;
   const [probe]=await tx.$queryRaw`SELECT EXISTS(SELECT FROM pg_stat_activity WHERE ${pid}=ANY(pg_blocking_pids(pid))) AS waited`;
   waited=probe.waited;
   if(!waited)await new Promise(resolve=>setTimeout(resolve,20));
  }
  await tx.pilotSession.deleteMany({where:{digest:oldAdmin.digest}});
  return {pending,waited};
 },{timeout:6000});
 const customerRaceStatus=await customerRace.pending;
 assert.equal(customerRace.waited,true,'customer mutation must wait for account authorization');
 assert([401,409].includes(customerRaceStatus),'revoked customer mutation must fail closed');
 assert.deepEqual(await sideEffects(),sideEffectBaseline);
 assert.equal(await db.customerAccount.count(),accountCount);
 assert.equal(await db.pilotAudit.count(),customerAudit);
 assert.equal((await db.customerAccount.findUniqueOrThrow({where:{id:BigInt(customerId)}})).active,1n);
}finally{
 await db.$disconnect();
}
