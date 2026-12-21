// Author fixture tests: actual bridge/projection functions + in-memory transaction double.
// They do not prove real PostgreSQL locking, FK/unique constraints or session authorization.
const {test,after}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),ts=require('typescript');
const next=path.resolve(__dirname,'..');
const tempParent=fs.realpathSync(os.tmpdir());
const root=fs.mkdtempSync(path.join(tempParent,'saures-provider-bridge-'));
const api=path.join(root,'apps/api/src');
fs.mkdirSync(api,{recursive:true});fs.mkdirSync(path.join(root,'packages'),{recursive:true});
fs.cpSync(path.join(next,'dist/core'),path.join(root,'packages/core'),{recursive:true});
for(const file of ['provider-inbound-bridge','messenger','telephony']){
 const source=fs.readFileSync(path.join(next,'apps/api/src',file+'.ts'),'utf8');
 fs.writeFileSync(path.join(api,file+'.js'),ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS}}).outputText);
}
fs.writeFileSync(path.join(api,'db.js'),'exports.requireDemo=()=>{};');
fs.writeFileSync(path.join(api,'domain-authority.js'),'exports.verifyWriteActor=async(t,r)=>{if(!t.authorized||r.digest!=="synthetic-session")throw Error("SESSION_REVOKED")};');
const prisma=path.join(root,'node_modules/@prisma/client');fs.mkdirSync(prisma,{recursive:true});
fs.writeFileSync(path.join(prisma,'index.js'),'exports.Prisma={TransactionIsolationLevel:{Serializable:"Serializable"}};');
after(()=>{const resolved=fs.realpathSync(root),relative=path.relative(tempParent,resolved);assert(relative.startsWith('saures-provider-bridge-')&&!relative.includes(path.sep));fs.rmSync(resolved,{recursive:true,force:true})});
const {applySyntheticProviderInbound:apply}=require(path.join(api,'provider-inbound-bridge.js'));
const {normalizeProviderInbound:normalize}=require(path.join(root,'packages/core/provider-inbound.js'));

function repo(rows){
 const matches=(r,w)=>Object.entries(w).every(([k,v])=>v&&typeof v==='object'&&'in' in v?v.in.includes(r[k]):r[k]===v);
 return {
  async findFirst({where}){return rows.find(r=>matches(r,where))??null},
  async findUnique({where}){return rows.find(r=>matches(r,where))??null},
  async create({data}){const row={id:BigInt(rows.length+1),...data};rows.push(row);return row}
 };
}
function db(){
 const state={mode:'demo',dbName:'saures_demo',dbUser:'saures_demo',authorized:true,failReceipt:false,entities:[],receipts:[],audit:[],messages:[],links:[],calls:[],tasks:[],
  users:[{id:1n,active:1n,role:'manager'},{id:2n,active:1n,role:'manager'}],clients:[{id:10n,merged_into:null,owner_id:1n},{id:20n,merged_into:null,owner_id:2n}],
  messengerMappings:[],telephonyMappings:[]};
 const database={get state(){return state},async $transaction(fn,options){
  assert.equal(options.isolationLevel,'Serializable');
  const draft=structuredClone(state);
  const t={authorized:draft.authorized,meta:{findUnique:async()=>({value:draft.mode})},user:repo(draft.users),client:repo(draft.clients),
   messengerMapping:repo(draft.messengerMappings),telephonyMapping:repo(draft.telephonyMappings),messengerMessage:repo(draft.messages),telephonyCall:repo(draft.links),
   call:repo(draft.calls),task:repo(draft.tasks),pilotAudit:repo(draft.audit),
   async $queryRaw(parts,eventKey,provider,accountId,entityKey,repeatedEvent){
    const query=parts.join(' ');
    if(query.includes('current_database()')){
     assert(query.includes("current_database()='saures_demo'")&&query.includes("current_user='saures_demo'")&&query.includes("saures_pilot.meta WHERE key='mode')='demo'"));
     return [{demo:draft.dbName==='saures_demo'&&draft.dbUser==='saures_demo'&&draft.mode==='demo'}];
    }
    assert(query.includes('pilot_provider_inbound_entities'));assert.equal(eventKey,repeatedEvent);
    const found=draft.receipts.find(v=>v.provider===provider&&v.account_id===accountId&&v.event_key===eventKey);
    return draft.entities.filter(a=>a.provider===provider&&a.account_id===accountId&&(a.entity_key===entityKey||a.entity_key===found?.entity_key))
     .map(a=>({...a,matched_event_key:found?.entity_key===a.entity_key?found.event_key:null}));
   },
   async $executeRaw(parts,...v){
    const query=parts.join(' ');
    if(query.includes('INSERT INTO saures_pilot.pilot_provider_inbound_entities')){
     const [provider,account_id,entity_key,payload_hash,binding_hash,external_id,owner_id,client_id,messenger_message_id,call_id]=v;
     assert(!draft.entities.some(a=>a.provider===provider&&a.account_id===account_id&&a.entity_key===entity_key));
     draft.entities.push({provider,account_id,entity_key,payload_hash,binding_hash,external_id,owner_id,client_id,messenger_message_id,call_id});return 1;
    }
    assert(query.includes('INSERT INTO saures_pilot.pilot_provider_inbound_receipts'));
    if(draft.failReceipt)throw Error('FAULT_AFTER_PROJECTION');
    const [provider,account_id,event_key,entity_key,received_by]=v;
    assert(draft.entities.some(a=>a.provider===provider&&a.account_id===account_id&&a.entity_key===entity_key));
    assert(!draft.receipts.some(a=>a.provider===provider&&a.account_id===account_id&&a.event_key===event_key));
    draft.receipts.push({provider,account_id,event_key,entity_key,received_by});return 1;
   }
  };
  const out=await fn(t);Object.assign(state,draft);return out;
 }};
 return database;
}
const secret='synthetic-secret-012345';
const req={actor:{id:1n,role:'manager'},digest:'synthetic-session'};
const stamp='2026-12-21T08:00:00.000Z';
const tg={provider:'telegram',accountId:'DEMO-TG',secret,dialogs:[{chatId:'-1001',senderId:'123'}]};
const max={provider:'max',accountId:'DEMO-MAX',secret,dialogs:[{chatId:'9223372036854775807',senderId:'123'}]};
const wc={provider:'westcall',accountId:'DEMO-PBX',secret,parties:[{user:'demo-operator',phone:'demo-number'}]};
const tm={update_id:111,message:{message_id:12,chat:{id:-1001},from:{id:123,is_bot:false},text:'synthetic hello'}};
const mm={update_type:'message_created',message:{recipient:{chat_id:'9223372036854775807'},sender:{user_id:123,is_bot:false},body:{mid:'mid-test-1',text:'synthetic hello',attachments:[]}}};
const wh={crm_token:secret,callid:'test-call-id',user:'demo-operator',phone:'demo-number',type:'fixture-direction',status:'Missed',start:stamp,duration:'0',link:'https://example.invalid/fixture'};
function fixture(scope,body,alias='DEMO-FIXTURE1'){
 const input={provider:scope.provider,accountId:scope.accountId,headerSecret:scope.secret,bodyJson:JSON.stringify(body),...(scope.provider==='westcall'?{operation:'history'}:{})};
 // Test-only fixture provisioning before import: all bodies/identities defined locally.
 const event=normalize(scope,input);
 const f={mode:'synthetic-fixture',accountId:scope.accountId,provider:scope.provider,externalId:alias,eventKey:event.eventKey,entityKey:event.entityKey,payloadHash:event.payloadHash,
  ...(event.kind==='text_message'?{accountAlias:scope.accountId,chatAlias:'DEMO-CHAT',chatId:event.chatId,senderId:event.senderId,messageId:event.messageId,receivedAt:stamp}:
  {callId:event.callId,status:event.status,user:body.user,phone:body.phone,rawType:body.type,employeeAlias:'DEMO-EMP',clientAlias:'DEMO-CLIENT',direction:'incoming',occurred:stamp,duration:Number(body.duration)})};
 return {scope,input,f};
}
function invoke(d,x,r=req){return apply(d,r,x.scope,x.input,x.f)}
function messengerMap(d,scope,owner=1n,client=10n){
 d.state.messengerMappings.push({channel:scope.provider,entity:'account',account_alias:scope.accountId,chat_alias:'',entity_id:owner},
  {channel:scope.provider,entity:'chat',account_alias:scope.accountId,chat_alias:'DEMO-CHAT',entity_id:client});
}
function callMap(d){d.state.telephonyMappings.push({entity:'employee',alias:'DEMO-EMP',entity_id:1n},{entity:'client',alias:'DEMO-CLIENT',entity_id:10n})}
test('Telegram message + task + entity + receipt atomically; same event and second update replay',async()=>{
 const d=db();messengerMap(d,tg);
 const first=fixture(tg,tm);const result=await invoke(d,first);
 assert.equal(result.decision,'created');assert.equal(result.mode,'simulation');assert.equal(result.network,false);assert.equal(result.messageId,'1');
 assert.equal((await invoke(d,first)).decision,'duplicate');
 const replay=fixture(tg,{...tm,update_id:112});assert.equal((await invoke(d,replay)).decision,'duplicate');
 assert.equal(d.state.messages.length,1);assert.equal(d.state.tasks.length,1);assert.equal(d.state.entities.length,1);assert.equal(d.state.receipts.length,2);assert.equal(d.state.audit.length,2);
 assert.equal(d.state.messages[0].owner_id,1n);assert.equal(d.state.messages[0].client_id,10n);
 assert(!JSON.stringify(d.state.entities,(_,v)=>typeof v==='bigint'?String(v):v).includes(secret));
});
test('event or entity collision and changed fixture binding never reproject',async()=>{
 const d=db();messengerMap(d,tg);const first=fixture(tg,tm);await invoke(d,first);
 await assert.rejects(invoke(d,fixture(tg,{...tm,message:{...tm.message,text:'changed'}})),/PROVIDER_EVENT_CONFLICT/);
 await assert.rejects(invoke(d,fixture(tg,{...tm,update_id:112,message:{...tm.message,text:'changed'}})),/PROVIDER_EVENT_CONFLICT/);
 await assert.rejects(invoke(d,fixture(tg,{...tm,message:{...tm.message,message_id:13}},'DEMO-NEW')),/PROVIDER_EVENT_CONFLICT/);
 await assert.rejects(invoke(d,{...first,f:{...first.f,receivedAt:'2026-12-22T08:00:00.000Z'}}),/PROVIDER_EVENT_CONFLICT/);
 assert.equal(d.state.messages.length,1);assert.equal(d.state.receipts.length,1);
});
test('authorization, fixture/account, secret and mapping fail closed without side effects',async()=>{
 const d=db();const x=fixture(tg,tm);
 await assert.rejects(invoke(d,x),/MAPPING_REQUIRED/);messengerMap(d,tg);
 await assert.rejects(invoke(d,x,{...req,actor:{id:2n,role:'manager'}}),/PROVIDER_SCOPE_FORBIDDEN/);
 await assert.rejects(invoke(d,x,{...req,actor:{id:1n,role:'viewer'}}),/PROVIDER_SCOPE_FORBIDDEN/);
 d.state.authorized=false;await assert.rejects(invoke(d,x),/SESSION_REVOKED/);d.state.authorized=true;
 d.state.mode='production';await assert.rejects(invoke(d,x),/SYNTHETIC_DATABASE_REQUIRED/);d.state.mode='demo';
 await assert.rejects(invoke(d,{...x,input:{...x.input,headerSecret:'incorrect-secret-0000'}}),/AUTH_INVALID/);
 await assert.rejects(invoke(d,{...x,f:{...x.f,mode:'not-fixture'}}),/SYNTHETIC_FIXTURE_REQUIRED/);
 await assert.rejects(invoke(d,{...x,f:{...x.f,payloadHash:'0'.repeat(64)}}),/PROVIDER_FIXTURE_CONFLICT/);
 await assert.rejects(invoke(d,{...x,f:{...x.f,accountAlias:'DEMO-OTHER'}}),/PROVIDER_FIXTURE_CONFLICT/);
 const nonDemo=fixture({...tg,accountId:'LIVE-BOT'},tm);await assert.rejects(invoke(d,nonDemo),/SYNTHETIC_FIXTURE_REQUIRED/);
 d.state.clients[0].owner_id=2n;await assert.rejects(invoke(d,x),/MAPPING_TARGET_UNAVAILABLE/);
 assert.equal(d.state.entities.length,0);assert.equal(d.state.messages.length,0);assert.equal(d.state.receipts.length,0);
});
test('MAX text accepts explicit confirmed fixture and independently scoped accounts',async()=>{
 const d=db();messengerMap(d,max);const other={...max,accountId:'DEMO-MAX2'};messengerMap(d,other);
 const a=await invoke(d,fixture(max,mm));const b=await invoke(d,fixture(other,mm));
 assert.equal(a.decision,'created');assert.equal(b.decision,'created');assert.notEqual(a.entityKey,b.entityKey);
 assert.equal(d.state.messages.length,2);assert.equal(d.state.entities.length,2);assert.equal(d.state.receipts.length,2);
});
test('WestCall only explicit matching fixture; missed callback, no recording link/receipt duplication',async()=>{
 const d=db();callMap(d);const x=fixture(wc,wh);
 await assert.rejects(invoke(d,{...x,f:{...x.f,occurred:'2026-12-22T08:00:00.000Z'}}),/PROVIDER_FIXTURE_CONFLICT/);
 await assert.rejects(invoke(d,{...x,f:{...x.f,duration:1}}),/PROVIDER_FIXTURE_CONFLICT/);
 await assert.rejects(invoke(d,{...x,f:{...x.f,rawType:'different'}}),/PROVIDER_FIXTURE_CONFLICT/);
 assert.equal((await invoke(d,x)).decision,'created');assert.equal((await invoke(d,x)).decision,'duplicate');
 assert.equal(d.state.calls.length,1);assert.equal(d.state.tasks.length,1);assert.equal(d.state.links[0].recording_ref,null);assert.equal(d.state.entities.length,1);assert.equal(d.state.receipts.length,1);
 assert.equal(d.state.calls[0].outcome,'missed');assert.equal(d.state.calls[0].duration,0n);
});
test('projection and receipt share rollback; preexisting external ID is never adopted',async()=>{
 const d=db();messengerMap(d,tg);const x=fixture(tg,tm);
 d.state.failReceipt=true;await assert.rejects(invoke(d,x),/FAULT_AFTER_PROJECTION/);
 for(const k of ['messages','tasks','entities','receipts','audit'])assert.equal(d.state[k].length,0);
 d.state.failReceipt=false;
 d.state.messages.push({id:1n,channel:'telegram',account_alias:'DEMO-TG',chat_alias:'DEMO-CHAT',external_id:x.f.externalId,payload_hash:x.f.payloadHash,task_id:1n});
 await assert.rejects(invoke(d,x),/PROVIDER_PROJECTION_CONFLICT/);
 assert.equal(d.state.messages.length,1);assert.equal(d.state.receipts.length,0);
});
test('replay checks current mapping and actual projection before accepting receipt',async()=>{
 const d=db();messengerMap(d,tg);const x=fixture(tg,tm);await invoke(d,x);
 d.state.messages[0].body='unsanctioned change';await assert.rejects(invoke(d,x),/PROVIDER_PROJECTION_CONFLICT/);
 d.state.messages[0].body='synthetic hello';d.state.messengerMappings.find(m=>m.entity==='chat').entity_id=20n;
 await assert.rejects(invoke(d,x),/MAPPING_TARGET_UNAVAILABLE/);
 assert.equal(d.state.messages.length,1);assert.equal(d.state.receipts.length,1);assert.equal(d.state.audit.length,1);
});

test('actual injected database and SQL role must both be synthetic even when meta says demo',async()=>{
 const d=db();messengerMap(d,tg);const x=fixture(tg,tm);
 d.state.dbName='other_database';await assert.rejects(invoke(d,x),/SYNTHETIC_DATABASE_REQUIRED/);
 d.state.dbName='saures_demo';d.state.dbUser='other_user';await assert.rejects(invoke(d,x),/SYNTHETIC_DATABASE_REQUIRED/);
 for(const key of ['messages','tasks','entities','receipts','audit','calls'])assert.equal(d.state[key].length,0);
 d.state.dbUser='saures_demo';assert.equal((await invoke(d,x)).decision,'created');
});
