// Author unit tests with real service/controller/auth functions and SQL/transaction double.
// No real PostgreSQL or provider I/O in this suite.
const {test}=require('node:test');const assert=require('node:assert/strict');const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let api,MessengerController;try{api=require('../apps/api/src/messenger-send-state.ts');({MessengerController}=require('../apps/api/src/messenger-controller.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const owner={actor:{id:2n,role:'manager',name:'Synthetic manager'},digest:'m',headers:{}},foreign={actor:{id:3n,role:'manager',name:'Synthetic foreign'},digest:'f',headers:{}},viewer={actor:{id:4n,role:'viewer',name:'Synthetic viewer'},digest:'v',headers:{}};
process.env.SAURES_PILOT_DEMO='1';process.env.DATABASE_URL='postgresql://saures_demo:synthetic-unused@127.0.0.1:55432/saures_demo?schema=saures_pilot';process.env.SAURES_SYNTHETIC_BOT_TEST='1';
const stamp=new Date('2026-12-21T08:00:00.000Z');
const reject=(f,status,code)=>assert.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const match=(row,where)=>Object.entries(where).every(([k,v])=>v&&typeof v==='object'&&'in' in v?v.in.includes(row[k]):row[k]===v);
function fixture(channel='telegram'){
 const message={id:1n,channel,account_alias:'DEMO-ACCOUNT',chat_alias:'DEMO-CHAT',client_id:10n,owner_id:2n,task_id:1n,body:'Synthetic inbound',received_at:stamp};
 const users=[owner.actor,foreign.actor,viewer.actor].map(a=>({...a,active:1n}));const sessions={m:2n,f:3n,v:4n};
 let state={identity:true,session:true,binding:true,draft:{message_id:1n,revision:1n,body:'Synthetic reply',actor_id:2n,updated_at:stamp},send:null,review:null,audits:[]};let failAudit=null;
 const t={
  $queryRaw:async(strings,...bindings)=>{const q=Prisma.sql(strings,...bindings),s=q.sql,a=q.values;
   if(/SELECT current_database\(\)/.test(s)){assert(s.includes("current_user='saures_demo'")&&s.includes('inet_server_port()=55432')&&s.includes('saures_pilot.meta'));return [{demo:state.identity}]}
   if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s))return[];
   if(/FROM pilot_sessions.*FOR SHARE/s.test(s))return state.session?[{digest:a[0]}]:[];
   if(/FROM saures_pilot.pilot_messenger_messages.*FOR UPDATE/s.test(s)){assert.deepEqual(a,[1n,2n,10n,channel,'DEMO-ACCOUNT','DEMO-CHAT']);return [{id:1n}]}
   if(/FROM saures_pilot.pilot_messenger_mappings.*FOR SHARE/s.test(s))return state.binding?[{id:1n}]:[];
   if(/FROM saures_pilot.(users|clients).*FOR SHARE/s.test(s))return state.binding?[{id:1n}]:[];
   if(/FROM saures_pilot.pilot_messenger_drafts/.test(s))return state.draft?[state.draft]:[];
   if(/FROM saures_pilot.pilot_messenger_send_preparations/.test(s))return state.send?[state.send]:[];
   if(/FROM saures_pilot.pilot_messenger_unknown_reviews/.test(s))return state.review?[state.review]:[];
   if(/INSERT INTO saures_pilot.pilot_messenger_send_preparations/.test(s)){
    if(state.send)return[];const [message_id,draft_revision,channel,owner_id,client_id,account_alias,chat_alias,body,snapshot_sha256,request_id,prepared_by]=a;
    return [state.send={message_id,draft_revision,channel,owner_id,client_id,account_alias,chat_alias,body,snapshot_sha256,request_id,prepared_by,prepared_at:stamp,status:'awaiting_provider',claim_token:null,fixture_id:null,fixture_sha256:null,claimed_by:null,expired:null}];
   }
   if(/INSERT INTO saures_pilot.pilot_messenger_unknown_reviews/.test(s)){
    assert.equal(state.send.status,'unknown');if(state.review)return[];const [message_id,request_id,reason,reviewed_by]=a;
    return [state.review={message_id,request_id,reason,reviewed_by,decision:'closed_without_resend',reviewed_at:stamp}];
   }
   if(/UPDATE saures_pilot.pilot_messenger_send_preparations SET status='unknown'/.test(s)){const x=state.send;if(!x||!x.expired||x.status!=='claimed'||x.message_id!==a[0])return[];x.status='unknown';return[x]}
   if(/UPDATE saures_pilot.pilot_messenger_send_preparations SET status=CASE/.test(s)){const x=state.send;if(!x||x.status!=='claimed'||x.message_id!==a[1]||x.claim_token!==a[2]||x.fixture_sha256!==a[3]||x.request_id!==a[4])return[];x.status=x.expired?'unknown':a[0];return[x]}
   assert.fail('Unexpected SQL '+s);
  },
  $executeRaw:async(strings,...bindings)=>{const q=Prisma.sql(strings,...bindings),s=q.sql,a=q.values;
   if(/UPDATE saures_pilot.pilot_messenger_send_preparations SET status='claimed'/.test(s)){const [token,fixture,proof,actor,i,req,snap]=a,x=state.send;if(!x||x.status!=='awaiting_provider'||x.message_id!==i||x.request_id!==req||x.snapshot_sha256!==snap)return 0;Object.assign(x,{status:'claimed',claim_token:token,fixture_id:fixture,fixture_sha256:proof,claimed_by:actor,expired:false});return 1}
   assert.fail('Unexpected SQL '+s);
  },
  pilotSession:{findUnique:async({where})=>state.session?({user_id:sessions[where.digest],expires_at:new Date('2099-01-01')}):null},
  user:{findUnique:async({where})=>users.find(x=>match(x,where))??null},
  messengerMessage:{findUnique:async({where})=>match(message,where)?message:null,findMany:async()=>[message]},
  messengerDraft:{findUnique:async()=>state.draft,findUniqueOrThrow:async()=>state.draft,updateMany:async({where,data})=>{if(!state.draft||state.draft.revision!==where.revision)return{count:0};Object.assign(state.draft,data);return{count:1}},create:async({data})=>state.draft={...data}},
  task:{findFirst:async()=>({id:1n,status:'Open',due:stamp.toISOString().slice(0,10)})},pilotAudit:{create:async({data})=>{if(failAudit===data.action)throw Error('audit rollback');state.audits.push(data)}}
 };
 const db={$transaction:async(fn,options)=>{assert.ok(['Serializable','RepeatableRead'].includes(options.isolationLevel));const before=structuredClone(state);try{return await fn(t)}catch(e){state=before;throw e}}};
 return {db,state:()=>state,controller:new MessengerController(db),failAudit:action=>{failAudit=action}};
}
const prep=f=>f.controller.sendPreparation(owner,'1',{draft_revision:'1'});
const fixtureId='DEMO-FIXTURE-1';
const claim=(f,request_id)=>api.claimSyntheticBotSend(f.db,owner,1n,{request_id,fixture_id:fixtureId});
const outcome=(f,c,value)=>api.recordSyntheticBotOutcome(f.db,owner,1n,{request_id:c.metadata.request_id,claim_token:c.claim_token,fixture_sha256:c.metadata.fixture_sha256,outcome:value});
const close=(f,request_id,reason='duplicate_risk')=>f.controller.closeUnknown(owner,'1',{request_id,reason});
const port=(attempt)=>({kind:'synthetic-fixture',fixture_id:fixtureId,attempt});
test('Bot prepare GET/detail, scoped request, exact idempotency, immutable snapshot and draft stale',async()=>{
 const f=fixture();assert.equal((await f.controller.detail(owner,'1')).sendPreparation,null);assert.equal(await f.controller.readPreparation(owner,'1'),null);
 await reject(()=>f.controller.sendPreparation(foreign,'1',{draft_revision:'1'}),404);await reject(()=>f.controller.sendPreparation(viewer,'1',{draft_revision:'1'}),403);
 await reject(()=>f.controller.sendPreparation(owner,'1',{draft_revision:'1',recipient:'other'}),400);
 const p=await prep(f);assert.match(p.request_id,/^DEMO-BOT-[a-f0-9]{64}$/);assert.equal(p.status,'awaiting_provider');assert.equal(p.review,null);
 assert.equal(p.draft_current,true);assert.equal(p.network,false);assert.equal(p.simulation,true);assert(!('body'in p)&&!('claim_token'in p));
 assert.deepEqual(await prep(f),p);assert.deepEqual(await f.controller.readPreparation(owner,'1'),p);assert.deepEqual((await f.controller.detail(owner,'1')).sendPreparation,p);
 assert.equal(f.state().audits.length,1);const saved=await f.controller.draft(owner,'1',{revision:'1',body:'New synthetic draft'});assert.equal(saved.revision,'2');
 assert.equal((await f.controller.readPreparation(owner,'1')).draft_current,false);await reject(()=>f.controller.sendPreparation(owner,'1',{draft_revision:'2'}),409);await reject(()=>claim(f,p.request_id),409);
 assert.equal(f.state().send.body,'Synthetic reply');assert.equal(f.state().send.draft_revision,1n);
});
test('one shot fixture accepted, metadata-only, repeat never calls port or returns token',async()=>{
 for(const channel of ['telegram','max']){
  const f=fixture(channel),p=await prep(f);let attempts=0;
  const runner=port(async meta=>{attempts++;assert.deepEqual(Object.keys(meta).sort(),['channel','fixture_id','fixture_sha256','request_id','snapshot_sha256'].sort());assert.equal(meta.channel,channel);return 'simulated_accepted'});
  const first=await api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner);assert.equal(first.status,'simulated_accepted');assert.equal(first.network,false);assert.equal(first.review,null);
  const second=await api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner);assert.equal(second.allowSyntheticAttempt,false);assert(!('claim_token'in second));assert.equal(attempts,1);
  await reject(()=>close(f,p.request_id),409);assert.equal(f.state().audits.filter(x=>x.action==='messenger.send.claim').length,1);
 }
});
test('fixture throw and one-second timeout are UNKNOWN; late accepted ignored and second attempt fenced',async()=>{
 for(const kind of ['throw','timeout']){
  const f=fixture(),p=await prep(f);let attempts=0,late;
  const runner=port(async()=>{attempts++;if(kind==='throw')throw Error('fixture error');return new Promise(resolve=>{late=resolve})});
  const result=await api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner);assert.equal(result.status,'unknown');
  if(late)late('simulated_accepted');await Promise.resolve();assert.equal(f.state().send.status,'unknown');
  assert.equal((await api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner)).allowSyntheticAttempt,false);assert.equal(attempts,1);
 }
});
test('expired claim read is effective UNKNOWN, manual close durable, stale draft allowed; same reason replay and changed reason conflict',async()=>{
 const f=fixture(),p=await prep(f),c=await claim(f,p.request_id);assert.equal(c.allowSyntheticAttempt,true);
 await reject(()=>close(f,p.request_id),409);f.state().send.expired=true;
 const read=await f.controller.readPreparation(owner,'1');assert.equal(read.status,'unknown');assert.equal(f.state().send.status,'claimed');
 f.state().draft.revision=2n;f.state().draft.body='New synthetic';
 await reject(()=>f.controller.closeUnknown(foreign,'1',{request_id:p.request_id,reason:'duplicate_risk'}),404);
 const closed=await close(f,p.request_id);assert.equal(closed.status,'unknown');assert.equal(closed.draft_current,false);
 assert.equal(closed.review.decision,'closed_without_resend');assert.equal(closed.review.reason,'duplicate_risk');assert.equal(f.state().review.reviewed_by,2n);
 assert.deepEqual(await close(f,p.request_id),closed);await reject(()=>close(f,p.request_id,'operator_closed'),409);
 assert.equal((await outcome(f,c,'simulated_accepted')).status,'unknown');assert.equal((await claim(f,p.request_id)).allowSyntheticAttempt,false);
 assert.equal(f.state().audits.filter(x=>x.action==='messenger.send.unknown.close_without_resend').length,1);
});
test('fixture guard, actual DB/session, owner/mapping and snapshot drift fail before fixture call',async()=>{
 const f=fixture(),p=await prep(f);let calls=0;const runner=port(async()=>{calls++;return 'simulated_accepted'});
 process.env.SAURES_SYNTHETIC_BOT_TEST='0';try{await reject(()=>api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner),403)}finally{process.env.SAURES_SYNTHETIC_BOT_TEST='1'}
 for(const prop of ['identity','session','binding']){f.state()[prop]=false;await assert.rejects(()=>api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner));f.state()[prop]=true}
 f.state().draft.body='tampered same revision';await reject(()=>api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,runner),409);
 assert.equal(calls,0);assert.equal(f.state().send.status,'awaiting_provider');
});
test('review and claim atomic with audit; rollback never starts port, expired review retry reconciles without resend',async()=>{
 const f=fixture(),p=await prep(f);let calls=0;f.failAudit('messenger.send.claim');
 await assert.rejects(()=>api.runSyntheticBotFixture(f.db,owner,1n,p.request_id,port(async()=>{calls++;return 'simulated_accepted'})),/audit rollback/);
 assert.equal(calls,0);assert.equal(f.state().send.status,'awaiting_provider');f.failAudit(null);
 const c=await claim(f,p.request_id);assert.equal(c.allowSyntheticAttempt,true);f.state().send.expired=true;f.failAudit('messenger.send.unknown.close_without_resend');
 await assert.rejects(()=>close(f,p.request_id),/audit rollback/);assert.equal(f.state().review,null);assert.equal(f.state().send.status,'claimed');
 f.failAudit(null);assert.equal((await close(f,p.request_id)).review.decision,'closed_without_resend');assert.equal((await claim(f,p.request_id)).allowSyntheticAttempt,false);
});
test('draft write reauthorization and CAS conflict; no mutation on lost session',async()=>{
 const f=fixture();await reject(()=>f.controller.draft(owner,'1',{revision:'0',body:'Changed'}),409);
 f.state().session=false;await reject(()=>f.controller.draft(owner,'1',{revision:'1',body:'Changed'}),401);assert.equal(f.state().draft.revision,1n);
});
