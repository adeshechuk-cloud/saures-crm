// Synthetic PostgreSQL and genuine pilot API. The export grant is scoped to this
// test process; the HTTP API remains disabled with the default configuration.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {AuthGuard} from '../dist/api/apps/api/src/auth.js';
import {lockCredentialAccounts} from '../dist/api/apps/api/src/auth-challenges.js';
import {Database} from '../dist/api/apps/api/src/db.js';
import {OrderExportController} from '../dist/api/apps/api/src/order-export.js';

const base='http://127.0.0.1:8790/api/pilot/';
async function call(path, token, expected=200, body){
 const headers=token?{Authorization:'Bearer '+token}:{};
 if(body!==undefined)headers['Content-Type']='application/json';
 const response=await fetch(base+path,{
  method:body===undefined?'GET':'POST',headers,body:JSON.stringify(body),signal:AbortSignal.timeout(10000),
 });
 assert.equal(response.status,expected,path);
 return response.json();
}
const log=async role=>(await call('auth/login',null,200,{
 login:role,password:process.env['PILOT_'+role.toUpperCase()+'_PASSWORD'],
})).token;
const admin=await log('admin'),manager=await log('manager'),viewer=await log('viewer');
const ownClient=await call('clients',manager,201,{
 name:'DEMO ORDER ACL CLIENT',kind:'ИП',city:'Москва',status:'Активный',
});
const newProduct=await call('products',admin,201,{
 sku:'DEMO-ORDER-ACL',name:'Демо проверка доступа заказа',category:'Тест',
 retail:'17321',dealer:'16663',stock:'2',active:'1',
});
const orderInput={
 client_id:ownClient.id,request_id:'demo-order-acl-probe',delivery_fee:'0',
 items:[{product_id:newProduct.id,quantity:'1'}],
};
const before=await call('summary',manager),dashBefore=await call('dashboard',manager);
const privateOrder=await call('orders',admin,201,orderInput);
const ownOrder=await call('orders',manager,201,{...orderInput,request_id:'demo-order-acl-mine',delivery_fee:'15'});
for(const token of [manager,viewer]){
 const hidden=await call('orders/'+privateOrder.id,token,404);
 assert.deepEqual(hidden,await call('orders/9999999999',token,404));
 for(const term of [privateOrder.id,'1-'+orderInput.request_id]){
  assert.deepEqual(await call('orders?q='+encodeURIComponent(term),token),[]);
 }
 assert(!(await call('orders?source=manual-pilot',token)).some(row=>row.id===privateOrder.id));
}
assert.deepEqual((await call('orders?q='+ownOrder.id,manager)).map(row=>row.id),[ownOrder.id]);
assert.equal((await call('orders/'+ownOrder.id,manager)).items.length,1);
assert((await call('clients/'+ownClient.id+'/360',admin)).orders.some(row=>row.id===privateOrder.id));
assert.deepEqual((await call('clients/'+ownClient.id+'/360',manager)).orders.map(row=>row.id),[ownOrder.id]);
const after=await call('summary',manager),dashAfter=await call('dashboard',manager);
assert.equal(BigInt(after.orders)-BigInt(before.orders),1n);
assert.equal(BigInt(after.orderTotal)-BigInt(before.orderTotal),BigInt(ownOrder.total));
assert.equal(dashAfter.orders-dashBefore.orders,1);
assert.equal(BigInt(dashAfter.orderTotal)-BigInt(dashBefore.orderTotal),BigInt(ownOrder.total));
for(const token of [manager,viewer]){
 await call('analytics/summary',token,403);
 await call('analytics/segments',token,403);
 await call('exports/orders?format=xlsx',token,403);
}
await call('exports/orders',null,401);
await call('exports/orders',admin,403);

const db=new Database();
await db.onModuleInit();
let viewerOrder;
const exportFixtures=[];
let exportDirectory;
const secret='DEMO HIDDEN DELIVERY FIELD';
try{
 const guard=new AuthGuard(db);
 const controller=new OrderExportController(db);
 const authorize=async token=>{
  const request={headers:{authorization:'Bearer '+token}};
  assert.equal(await guard.canActivate({switchToHttp:()=>({getRequest:()=>request})}),true);
  return request;
 };
 const explicit=await authorize(admin);
 const restricted=await authorize(manager);
 viewerOrder=await db.order.create({data:{
  client_id:BigInt(ownClient.id),owner_id:3n,source:'manual-pilot',external_id:'hidden-viewer-probe',
  status:'Новый',payment:'Не оплачен',shipping:'Не отправлен',delivery_fee:0n,total:333n,
  created:new Date().toISOString(),address:secret,notes:secret,delivery_method:secret,
 }});
 const viewerDetail=await call('orders/'+viewerOrder.id,viewer);
 for(const field of ['address','notes','delivery_method','updated'])assert(!(field in viewerDetail.order));
 assert(!('history' in viewerDetail));
 assert.equal(viewerDetail.order.client_id,null);
 assert.equal((await call('orders?q='+viewerOrder.id,viewer))[0].client_id,null);
 assert(!JSON.stringify(viewerDetail).includes(secret));
 assert.deepEqual(await call('orders?q=hidden-viewer-probe',viewer),[]);
 assert.equal((await call('orders/'+viewerOrder.id,admin)).order.address,secret);

 process.env.SAURES_SYNTHETIC_EXPORT_USER_ID=String(restricted.actor.id);
 await assert.rejects(()=>controller.orders(restricted,{format:'xlsx'}),{status:403});
 process.env.SAURES_SYNTHETIC_EXPORT_USER_ID=String(explicit.actor.id);
 await assert.rejects(()=>controller.orders(restricted,{format:'csv'}),{status:403});
 await assert.rejects(()=>controller.orders(explicit,{format:'csv',owner_id:'2'}),{status:400});

 const cases=JSON.parse(await readFile(new URL('./fixtures_order_export.json',import.meta.url),'utf8'));
 for(const [index,fixture] of cases.entries()){
  const {id,created,total}=await db.order.create({data:{
   ...(index===0?{id:9007199254740993n}:{}),
   client_id:BigInt(ownClient.id),owner_id:explicit.actor.id,source:'fixture-order-export',
   external_id:'order-export-fixture-'+index,status:fixture.status,payment:secret,shipping:secret,
   delivery_fee:17n,total:9007199254740993n,created:'2026-12-12',address:secret,notes:secret,
  },select:{id:true,created:true,total:true}});
  exportFixtures.push({...fixture,id:String(id),created,total:String(total)});
 }
 const countBefore=await db.pilotAudit.count();
 async function bytes(format){
  const file=await controller.orders(explicit,{format});
  assert.equal(file.getHeaders().disposition,'attachment; filename="orders.'+format+'"');
  const chunks=[];
  for await(const chunk of file.getStream())chunks.push(chunk);
  const data=Buffer.concat(chunks);
  assert.equal(file.getHeaders().length,data.length);
  return data;
 }
 exportDirectory=await mkdtemp(join(tmpdir(),'saures-order-export-'));
 for(const format of ['csv','xlsx']){
  await writeFile(join(exportDirectory,'orders.'+format),await bytes(format),{mode:0o600});
 }
 await writeFile(join(exportDirectory,'expected.json'),JSON.stringify({
  visible_id:privateOrder.id,hidden_ids:[ownOrder.id,String(viewerOrder.id)],hidden_value:secret,
  fixtures:exportFixtures,
 }),{mode:0o600});
 const parser=fileURLToPath(new URL('./verify_order_export.py',import.meta.url));
 execFileSync(process.env.PYTHON || (process.platform==='win32'?'python':'python3'),[parser,exportDirectory],{
  stdio:'inherit',timeout:15000,
 });
 assert.equal(await db.pilotAudit.count(),countBefore+2);

 const racing=await authorize(await log('admin'));
 const auditBefore=await db.pilotAudit.count();
 const {pending,waited}=await db.$transaction(async tx=>{
  const [{pid}]=await tx.$queryRaw`SELECT pg_backend_pid() AS pid`;
  await lockCredentialAccounts(tx,[racing.actor.id]);
  const pending=controller.orders(racing,{format:'xlsx'}).then(()=>200,error=>error.status);
  let waited=false;
  const deadline=Date.now()+3500;
  while(Date.now()<deadline&&!waited){
   await tx.$queryRaw`SELECT pg_stat_clear_snapshot()::text`;
   const [probe]=await tx.$queryRaw`SELECT EXISTS(SELECT FROM pg_stat_activity
    WHERE ${pid}=ANY(pg_blocking_pids(pid))) AS waited`;
   waited=probe.waited;
   if(!waited)await new Promise(resolve=>setTimeout(resolve,20));
  }
  await tx.pilotSession.deleteMany({where:{digest:racing.digest}});
  return {pending,waited};
 },{timeout:6000});
 assert.equal(waited,true,'export must wait for account authorization');
 assert.equal(await pending,401,'revocation while waiting must prevent release of export bytes');
 assert.equal(await db.pilotAudit.count(),auditBefore);
 await db.user.update({where:{id:explicit.actor.id},data:{role:'viewer'}});
 try{
  await assert.rejects(()=>controller.orders(explicit,{format:'csv'}),{status:403});
 }finally{
  await db.user.update({where:{id:explicit.actor.id},data:{role:'admin'}});
 }
 assert.equal(await db.pilotAudit.count(),auditBefore);
}finally{
 delete process.env.SAURES_SYNTHETIC_EXPORT_USER_ID;
 if(exportDirectory)await rm(exportDirectory,{recursive:true,force:true});
 if(exportFixtures.length)await db.order.deleteMany({where:{id:{in:exportFixtures.map(row=>BigInt(row.id))}}});
 if(viewerOrder)await db.order.delete({where:{id:viewerOrder.id}});
 await db.$disconnect();
}
console.log('Order list, IDOR, nested projections, aggregates, CSV/XLSX and concurrent export revocation passed');
