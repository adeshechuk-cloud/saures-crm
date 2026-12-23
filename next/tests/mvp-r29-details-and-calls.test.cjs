const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
require('reflect-metadata');
const entry = path.resolve(__dirname, '../apps/api/src/main.ts');
const prior = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => {
 let source = fs.readFileSync(filename, 'utf8');
 if (filename === entry) {
  const ast = ts.createSourceFile(filename, source, ts.ScriptTarget.ES2022, true);
  const last = ast.statements.at(-1);
  assert.ok(ts.isExpressionStatement(last));
  assert.match(last.getText(ast), /^main\(\)\.catch\(/);
  source = source.slice(0, last.getStart(ast)) + source.slice(last.end) + '\nexport { Pilot };\n';
 }
 const {outputText, diagnostics} = ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});
 assert.deepEqual(diagnostics,[]); module._compile(outputText,filename);
};
let Pilot,CommunicationController,DashboardController;
try { ({Pilot}=require(entry)); ({CommunicationController}=require('../apps/api/src/communication.ts')); ({DashboardController}=require('../apps/api/src/dashboard.ts')); }
finally { if(prior) require.extensions['.ts']=prior; else delete require.extensions['.ts']; }
const actor=(role='manager',id=2n)=>({actor:{id,role,name:'Synthetic user'},digest:'synthetic',headers:{}});
const reject=(f,status)=>assert.rejects(f,e=>e?.getStatus?.()===status);

test('direct product and scoped task detail without list paging; missing/invalid IDs rejected',async()=>{
 const queries=[];
 const api=new Pilot({product:{findUnique:async({where})=>{queries.push(where);return where.id===101n?{id:101n,sku:'TEST-101',stock:2n}:null;}},task:{findFirst:async({where})=>{queries.push(where);return where.id===102n&&(where.owner_id===undefined||where.owner_id===3n)?{id:102n,owner_id:3n}:null;}}});
 assert.deepEqual(await api.product('101'),{id:'101',sku:'TEST-101',stock:'2'});
 await reject(()=>api.product('999'),404);await reject(()=>api.product('0'),400);
 await reject(()=>api.task(actor(),'102'),404);await reject(()=>api.task(actor('viewer'),'102'),404);
 assert.deepEqual(await api.task(actor('viewer',3n),'102'),{id:'102',owner_id:'3'});
 assert.deepEqual(await api.task(actor('admin',1n),'102'),{id:'102',owner_id:'3'});
 await reject(()=>api.task(actor('admin',1n),'999'),404);await reject(()=>api.task(actor(),'12e3'),400);
 assert.deepEqual(queries,[{id:101n},{id:999n},{id:102n,owner_id:2n},{id:102n,owner_id:2n},{id:102n,owner_id:3n},{id:102n},{id:999n}]);
});
test('catalog and client text searches treat SQL LIKE metacharacters literally',async()=>{
 const calls=[];
 const api=new Pilot({client:{findMany:async x=>{calls.push(x);return[]}},product:{findMany:async x=>{calls.push(x);return[]}}});
 await api.clients(actor(),'2','  %_\\  ','companies');await api.products('2',' %_\\ ','1');
 for (const q of calls){assert.equal(q.skip,50);assert.equal(q.take,50);for(const field of q.where.OR)assert.equal(Object.values(field)[0].contains,'\\%\\_\\\\')}
 assert.equal(calls[0].where.owner_id,2n);assert.deepEqual(calls[0].where.kind,{in:['Организация','ИП']});assert.equal(calls[1].where.active,1n);
});
function callFixture(r=actor(),clientId=10n){
 const events=[];
 const clients=[{id:10n,owner_id:2n,merged_into:null},{id:11n,owner_id:3n,merged_into:null},{id:12n,owner_id:2n,merged_into:10n}];
 const call={id:5n,owner_id:r.actor.id,client_id:clientId,provider:'manual-pilot',status:'Новый',revision:0n,outcome:'answered',transcript:'Synthetic call'};
 const tx={$queryRaw:async(strings,...args)=>{const sql=String.raw({raw:strings},...args);if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(sql))return[];if(/FROM pilot_sessions.*FOR SHARE/s.test(sql))return[{digest:r.digest}];assert.fail('Unexpected SQL '+sql);},
 pilotSession:{findUnique:async()=>({user_id:r.actor.id,expires_at:new Date('2099-01-01')})},user:{findUnique:async()=>({...r.actor,active:1n})},
 client:{findFirst:async({where})=>{events.push(['client',where]);return clients.find(c=>Object.entries(where).every(([k,v])=>c[k]===v))??null;}},
 call:{findUnique:async()=>call,findFirst:async()=>null,create:async({data})=>{events.push(['created',data]);return {...data,id:6n};},update:async({data})=>{events.push(['updated',data]);return {...call,...data};}},
 serviceTicket:{findFirst:async()=>null},pilotAudit:{create:async({data})=>{events.push(['audit',data]);}},pilotCallResult:{findUnique:async()=>null,create:async({data})=>{events.push(['result',data]);return data;}},
 };
 return {ctl:new CommunicationController({$transaction:async(fn,options)=>{assert.equal(options.isolationLevel,'Serializable');return fn(tx)}}),events};
}
const payload=cid=>({external_id:'synthetic-call-123',client_id:cid,direction:'incoming',outcome:'answered',duration:'60',transcript:'Synthetic call'});
test('manual call creation cannot associate an inaccessible, merged or unknown client',async()=>{
 for(const id of ['11','12','999']){const f=callFixture();await reject(()=>f.ctl.create(actor(),payload(id)),400);assert.deepEqual(f.events,[['client',{id:BigInt(id),merged_into:null,owner_id:2n}]])}
 const f=callFixture();const c=await f.ctl.create(actor(),payload('10'));assert.equal(c.client_id,'10');assert.equal(c.owner_id,'2');assert.ok(f.events.some(([n])=>n==='audit'));
 const admin=actor('admin',1n),a=callFixture(admin);assert.equal((await a.ctl.create(admin,payload('11'))).client_id,'11');assert.deepEqual(a.events[0],['client',{id:11n,merged_into:null}]);
 const noClient=callFixture();assert.equal((await noClient.ctl.create(actor(),payload(null))).client_id,null);
});
test('client reassociation and call-result application also enforce manager scope before mutation',async()=>{
 for(const id of ['11','12','999']){const f=callFixture();await reject(()=>f.ctl.client(actor(),'5',{revision:'0',client_id:id}),400);assert.deepEqual(f.events,[['client',{id:BigInt(id),merged_into:null,owner_id:2n}]])}
 const foreign=callFixture(actor(),11n);
 await reject(()=>foreign.ctl.apply(actor(),'5',{revision:'0',kind:'Комментарий',title:'Synthetic',comment:'Synthetic',next_action:'',next_due:'',message:'',subject:''}),400);
 assert.deepEqual(foreign.events,[['client',{id:11n,merged_into:null,owner_id:2n}]]);
 const own=callFixture();const row=await own.ctl.client(actor(),'5',{revision:'0',client_id:'10'});assert.equal(row.client_id,'10');assert.ok(own.events.some(([n])=>n==='audit'));
});

test('dashboard counts all scoped records and company subset in consistent read transaction',async()=>{
 for(const r of [actor('admin',1n),actor('manager'),actor('viewer',3n)]){
  const events=[];
  const none={findMany:async()=>[],count:async()=>0};
  const tx={lead:none,deal:{aggregate:async()=>({_count:0,_sum:{amount:null}}),groupBy:async()=>[]},order:{aggregate:async()=>({_count:0,_sum:{total:null}})},task:none,call:none,mailMessage:none,messengerMessage:none,serviceTicket:none,cloudTelemetry:none,$queryRaw:async()=>[],client:{count:async({where})=>{events.push(where);return where.kind?3:7;},findMany:async()=>[]},product:{count:async()=>5}};
  const d=new DashboardController({$transaction:async(fn,options)=>{assert.equal(options.isolationLevel,'RepeatableRead');return fn(tx)}});
  const result=await d.summary(r,'30','B2B');
  assert.deepEqual([result.clients,result.companies,result.products],[7,3,5]);
  const scope=r.actor.role==='admin'?{}:{owner_id:r.actor.id};
  assert.deepEqual(events,[{merged_into:null,...scope},{merged_into:null,...scope,kind:{in:['Организация','ИП']}}]);
 }
});
