// Author controller unit tests: real parser, guard/reauthorization, and SQL
// contract with transactional doubles. Actual lock/FK semantics require PG.
const {test}=require('node:test');const assert=require('node:assert/strict');
const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let TaskAssignmentController,taskOwnerPredicate;try{({TaskAssignmentController,taskOwnerPredicate}=require('../apps/api/src/task-assignment.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const request=role=>({actor:{id:1n,role,name:'Synthetic admin'},digest:'synthetic',headers:{}}),admin=request('admin');
const KEY='11111111-1111-4111-8111-111111111111',KEY2='22222222-2222-4222-8222-222222222222';
const body=(owner='2',client='10',request_id=KEY)=>({request_id,owner_id:owner,title:'Synthetic standalone',client_id:client,due:'2027-01-09',status:'Открыта'});
const original={id:7n,title:'Legacy title',client_id:null,owner_id:3n,due:'2027-01-09',status:'Открыта',created:'2026-12-19T10:00:00.000Z',updated:'2026-12-20T10:00:00.000Z',notes:'Exact legacy notes '};
const snapshot=row=>Object.fromEntries(Object.entries(row).map(([k,v])=>[k,typeof v==='bigint'?String(v):v]));
const tables=['deal_tasks','pilot_call_results','pilot_bitrix_order_snapshots','pilot_telephony_calls','pilot_mail_messages','pilot_messenger_messages','pilot_internal_actions'];
const fail=(promise,status,code)=>assert.rejects(promise,e=>e?.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
function fixture(){
 const state={task:{...original},created:null,nextId:8n,audits:[],receipts:new Map(),receiptCollision:false,session:true,actorRole:'admin',target:true,client:true,linked:false,cas:true,auditFail:false};const calls=[];
 const tx={
  $queryRaw:async(strings,...bindings)=>{const q=Prisma.sql(strings,...bindings),s=q.sql,a=q.values;
   if(/FROM pilot_credentials .*FOR UPDATE/s.test(s)){calls.push('credential');return[]}
   if(/FROM users .*FOR UPDATE/s.test(s)){calls.push('actor-lock');return[]}
   if(/FROM pilot_sessions .*FOR SHARE/s.test(s)){calls.push('session-lock');return state.session?[{digest:a[0]}]:[]}
   if(/FROM saures_pilot.pilot_task_assignment_requests WHERE actor_id=\? AND request_id=\?/.test(s)){calls.push('receipt-read');assert.equal(a[0],1n);return state.receipts.has(a[1])?[state.receipts.get(a[1])]:[]}
   if(/FROM saures_pilot.users .*FOR SHARE/s.test(s)){calls.push('target-lock');assert.match(s,/role='manager' AND active=1/);assert.deepEqual(a,[2n]);return state.target?[{id:2n}]:[]}
   if(/FROM saures_pilot.clients .*FOR SHARE/s.test(s)){calls.push('client-lock');assert.match(s,/owner_id=\? AND merged_into IS NULL/);assert.deepEqual(a,[10n,2n]);return state.client?[{id:10n}]:[]}
   if(/FROM saures_pilot.tasks .*FOR UPDATE/s.test(s)){calls.push('task-lock');return state.task?.id===a[0]?[{id:a[0]}]:[]}
   if(/SELECT EXISTS\(SELECT 1 FROM saures_pilot.deal_tasks/.test(s)){calls.push('link-check');for(const table of tables)assert(s.includes(`FROM saures_pilot.${table} WHERE task_id=?`));assert.deepEqual(a,Array(7).fill(7n));return [{linked:state.linked}]}
   assert.fail(s);
  },
  $executeRaw:async(strings,...bindings)=>{const q=Prisma.sql(strings,...bindings),s=q.sql,a=q.values;calls.push('receipt-write');assert.match(s,/INSERT INTO saures_pilot\.pilot_task_assignment_requests\(actor_id,request_id,request_sha256,task_id,result_snapshot\)/);assert.match(s,/ON CONFLICT \(actor_id,request_id\) DO NOTHING/);assert.equal(a[0],1n);assert.match(a[2],/^[a-f0-9]{64}$/);assert.equal(a[3],state.created.id);const result_snapshot=JSON.parse(a[4]);assert.deepEqual(result_snapshot,snapshot(state.created));if(state.receiptCollision||state.receipts.has(a[1]))return 0;state.receipts.set(a[1],{request_sha256:a[2],task_id:a[3],result_snapshot});return 1},
  pilotSession:{findUnique:async()=>state.session?{user_id:1n,expires_at:new Date('2099-01-01')}:null},
  user:{findUnique:async()=>({...admin.actor,role:state.actorRole,active:1n})},
  task:{create:async({data})=>{calls.push('create');assert(!Object.hasOwn(data,'request_id'));return state.created={id:state.nextId++,...data}},findUnique:async()=>{calls.push('task-read');return state.task},findUniqueOrThrow:async()=>state.task,
   updateMany:async({where,data})=>{calls.push('cas');assert.deepEqual(where,state.task);assert.deepEqual(Object.keys(data).sort(),['owner_id','updated']);if(!state.cas)return {count:0};state.task={...state.task,...data};return {count:1}}},
  pilotAudit:{create:async({data})=>{calls.push('audit');if(state.auditFail)throw Error('Synthetic audit failure');state.audits.push(data);return data}},
 };
 const db={user:{findMany:async(args)=>{calls.push('directory');assert.deepEqual(args,{where:{role:'manager',active:1n},select:{id:true,name:true},orderBy:[{name:'asc'},{id:'asc'}]});return [{id:2n,name:'Synthetic manager'}]}},$transaction:async(fn,options)=>{
  assert.deepEqual(options,{isolationLevel:'ReadCommitted'});calls.push('tx');const saved={task:state.task,created:state.created,nextId:state.nextId,audits:[...state.audits],receipts:new Map(state.receipts)};try{return await fn(tx)}catch(e){Object.assign(state,saved);throw e}
 }};
 return {state,calls,controller:new TaskAssignmentController(db)};
}
const noWrites=f=>{assert.equal(f.state.created,null);assert.deepEqual(f.state.audits,[]);assert.equal(f.state.receipts.size,0);assert(!f.calls.includes('create'));assert(!f.calls.includes('cas'))};
test('active manager directory and assignment role gates, canonical owner filter',async()=>{
 const f=fixture();assert.deepEqual(await f.controller.assignees(admin),[{id:'2',name:'Synthetic manager'}]);assert.deepEqual(f.calls,['directory']);
 for(const role of ['manager','viewer']){await fail(f.controller.assignees(request(role)),403);await fail(f.controller.createAssigned(request(role),body()),403);await fail(f.controller.reassign(request(role),'7',{owner_id:'2',expected:snapshot(original)}),403)}
 assert.deepEqual(f.calls,['directory']);
 assert.equal(taskOwnerPredicate(undefined),undefined);assert.deepEqual(taskOwnerPredicate('2'),{owner_id:2n});
 for(const bad of [null,2,'02','0','-1','',[],{},'9223372036854775808',' 2'])assert.throws(()=>taskOwnerPredicate(bad),e=>e.getStatus?.()===400);
});
test('assigned create reauthenticates, SHARE locks manager/client and atomically audits',async()=>{
 const f=fixture();const result=await f.controller.createAssigned(admin,body());assert.equal(result.owner_id,'2');assert.equal(result.client_id,'10');assert.equal(result.title,'Synthetic standalone');assert.equal(result.updated,result.created);assert.equal(result.request_id,KEY);
 assert.deepEqual(f.calls,['tx','credential','actor-lock','session-lock','receipt-read','target-lock','client-lock','create','receipt-write','audit']);
 assert.deepEqual(f.state.audits,[{actor_id:1n,action:'task.assign.create',entity_id:8n}]);
 const noClient=fixture();assert.equal((await noClient.controller.createAssigned(admin,body('2',null))).client_id,null);assert(!noClient.calls.includes('client-lock'));
});
test('noneligible target/client and lost actor denial before writes; malformed input does not query DB',async()=>{
 for(const field of ['target','client']){const f=fixture();f.state[field]=false;await fail(f.controller.createAssigned(admin,body()),400);noWrites(f)}
 const revoked=fixture();revoked.state.session=false;await fail(revoked.controller.createAssigned(admin,body()),401);assert(!revoked.calls.includes('target-lock'));noWrites(revoked);
 const changedRole=fixture();changedRole.state.actorRole='manager';await fail(changedRole.controller.createAssigned(admin,body()),403);assert(!changedRole.calls.includes('target-lock'));noWrites(changedRole);
 const invalid=fixture();for(const payload of [body('02'),body('2','00'),{...body(),notes:'not allowed'}, {...body(),status:'unknown'}, {...body(),client_id:undefined}])await fail(invalid.controller.createAssigned(admin,payload),400);assert.deepEqual(invalid.calls,[]);
});
test('standalone Open task reassignment locks parent then checks seven references and full exact CAS',async()=>{
 const f=fixture();const result=await f.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(original)});assert.equal(result.owner_id,'2');assert.equal(result.notes,original.notes);assert.equal(result.title,original.title);assert.equal(result.client_id,null);assert.equal(result.status,original.status);
 assert.deepEqual(f.calls,['tx','credential','actor-lock','session-lock','task-lock','task-read','link-check','target-lock','cas','audit']);assert.deepEqual(f.state.audits,[{actor_id:1n,action:'task.reassign',entity_id:7n}]);
 const linkedClient=fixture();linkedClient.state.task={...original,client_id:10n};await linkedClient.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(linkedClient.state.task)});assert(linkedClient.calls.includes('client-lock'));
});
test('linked/terminal/stale/same owner/missing task denied with no mutation',async()=>{
 const linked=fixture();linked.state.linked=true;await fail(linked.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(original)}),409,'TASK_ASSIGNMENT_CONFLICT');noWrites(linked);assert(!linked.calls.includes('target-lock'));
 for(const field of ['title','due','status','created','updated','notes','owner_id','client_id','id']){const f=fixture();const before=snapshot(original);before[field]=field==='owner_id'?'8':field==='client_id'?'10':field==='id'?'9':'different';await fail(f.controller.reassign(admin,'7',{owner_id:'2',expected:before}),409,'TASK_ASSIGNMENT_CONFLICT');noWrites(f);assert(!f.calls.includes('link-check'))}
 for(const status of ['В работе','Выполнена','Отменена']){const f=fixture();f.state.task={...original,status};await fail(f.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(f.state.task)}),409,'TASK_ASSIGNMENT_CONFLICT');noWrites(f)}
 const same=fixture();await fail(same.controller.reassign(admin,'7',{owner_id:'3',expected:snapshot(original)}),409,'TASK_ASSIGNMENT_CONFLICT');noWrites(same);
 const missing=fixture();await fail(missing.controller.reassign(admin,'9',{owner_id:'2',expected:{...snapshot(original),id:'9'}}),404);noWrites(missing);
 const malformed=fixture();const expected=snapshot(original);delete expected.notes;await fail(malformed.controller.reassign(admin,'7',{owner_id:'2',expected}),400);assert.deepEqual(malformed.calls,[]);
});
test('target and client eligibility protect reassignment; CAS and audit failure roll back',async()=>{
 for(const field of ['target','client']){const f=fixture();f.state.task={...original,client_id:10n};f.state[field]=false;await fail(f.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(f.state.task)}),400);noWrites(f)}
 const stale=fixture();stale.state.cas=false;await fail(stale.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(original)}),409,'TASK_ASSIGNMENT_CONFLICT');assert.deepEqual(stale.state.task,original);assert.deepEqual(stale.state.audits,[]);
 for(const operation of ['createAssigned','reassign']){const f=fixture();f.state.auditFail=true;await assert.rejects(operation==='createAssigned'?f.controller.createAssigned(admin,body()):f.controller.reassign(admin,'7',{owner_id:'2',expected:snapshot(original)}),/Synthetic audit failure/);assert.equal(f.state.created,null);assert.deepEqual(f.state.task,original);assert.deepEqual(f.state.audits,[]);assert.equal(f.state.receipts.size,0)}
});

test('UNKNOWN manual retry returns immutable normalized creation ACK without another create or audit',async()=>{
 const f=fixture(),first=await f.controller.createAssigned(admin,body());
 assert.deepEqual(Object.keys(first).sort(),['id','title','client_id','owner_id','due','status','created','updated','notes','request_id'].sort());
 const receipt=f.state.receipts.get(KEY);const expectedHash=require('node:crypto').createHash('sha256').update(JSON.stringify(['task-assigned-v1','2','Synthetic standalone','10','2027-01-09','Открыта']),'utf8').digest('hex');assert.equal(receipt.request_sha256,expectedHash);
 // First result may be lost at the transport; the persisted task can then
 // change, but replay is a history receipt, not a new task/current state.
 f.state.target=false;f.state.client=false;f.state.created={...f.state.created,title:'Changed after creation',owner_id:3n,status:'В работе'};
 const from=f.calls.length,replayed=await f.controller.createAssigned(admin,{...body(),title:' Synthetic standalone ',due:' 2027-01-09 '});
 assert.deepEqual(replayed,first);assert.deepEqual(f.calls.slice(from),['tx','credential','actor-lock','session-lock','receipt-read']);
 assert.equal(f.state.audits.length,1);assert.equal(f.state.receipts.size,1);assert.equal(f.state.nextId,9n);
 assert.equal(f.state.receipts.get(KEY).result_snapshot.owner_id,'2');
});

test('changed normalized request under same key conflicts; new explicit key is independent',async()=>{
 const f=fixture();const first=await f.controller.createAssigned(admin,body());
 for(const change of [{title:'Other task'},{owner_id:'3'},{client_id:null},{due:'2027-01-10'},{status:'В работе'}]){
  const from=f.calls.length;await fail(f.controller.createAssigned(admin,{...body(),...change}),409,'TASK_ASSIGNMENT_KEY_CONFLICT');assert.deepEqual(f.calls.slice(from),['tx','credential','actor-lock','session-lock','receipt-read']);
 }
 assert.equal(f.state.audits.length,1);assert.equal(f.state.receipts.size,1);
 const next=await f.controller.createAssigned(admin,body('2','10',KEY2));assert.notEqual(first.id,next.id);assert.equal(next.request_id,KEY2);assert.equal(f.state.audits.length,2);assert.equal(f.state.receipts.size,2);
});

test('missing/malformed key never creates or checks targets; replay reauthenticates current admin',async()=>{
 const f=fixture();const {request_id,...legacy}=body();await fail(f.controller.createAssigned(admin,legacy),400);
 for(const key of [null,'','11111111-1111-1111-8111-111111111111','11111111-1111-4111-7111-111111111111','AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA',{},17,' '+KEY])await fail(f.controller.createAssigned(admin,{...body(),request_id:key}),400);
 assert.deepEqual(f.calls,[]);noWrites(f);
 await f.controller.createAssigned(admin,body());let from=f.calls.length;f.state.session=false;await fail(f.controller.createAssigned(admin,body()),401);assert(!f.calls.slice(from).includes('receipt-read'));
 from=f.calls.length;f.state.session=true;f.state.actorRole='manager';await fail(f.controller.createAssigned(admin,body()),403);assert(!f.calls.slice(from).includes('receipt-read'));
 assert.equal(f.state.audits.length,1);assert.equal(f.state.receipts.size,1);
});

test('damaged receipt and collision fail closed; failed audit/receipt insertion rolls back atomically',async()=>{
 const f=fixture();await f.controller.createAssigned(admin,body());const old=f.state.receipts.get(KEY);f.state.receipts.set(KEY,{...old,result_snapshot:{...old.result_snapshot,owner_id:'9'}});let from=f.calls.length;await fail(f.controller.createAssigned(admin,body()),409,'TASK_ASSIGNMENT_CONFLICT');assert.deepEqual(f.calls.slice(from),['tx','credential','actor-lock','session-lock','receipt-read']);assert.equal(f.state.audits.length,1);
 const collision=fixture();collision.state.receiptCollision=true;await fail(collision.controller.createAssigned(admin,body()),409,'TASK_ASSIGNMENT_KEY_CONFLICT');assert.equal(collision.state.created,null);assert.equal(collision.state.receipts.size,0);assert.deepEqual(collision.state.audits,[]);
 const audit=fixture();audit.state.auditFail=true;await assert.rejects(audit.controller.createAssigned(admin,body()),/Synthetic audit failure/);assert.equal(audit.state.created,null);assert.equal(audit.state.receipts.size,0);audit.state.auditFail=false;assert.equal((await audit.controller.createAssigned(admin,body())).id,'8');assert.equal(audit.state.receipts.size,1);assert.equal(audit.state.audits.length,1);
});
