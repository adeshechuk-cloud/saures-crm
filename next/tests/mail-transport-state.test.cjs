const {test}=require('node:test');const assert=require('node:assert/strict');const {createHash}=require('node:crypto');const fs=require('node:fs');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const x=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(x.diagnostics,[]);m._compile(x.outputText,p)};
let api,MailController;try{api=require('../apps/api/src/mail-transport-state.ts');({MailController}=require('../apps/api/src/mail-controller.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const admin={actor:{id:1n,role:'admin',name:'Synthetic admin'},digest:'a',headers:{}},manager={actor:{id:2n,role:'manager',name:'Synthetic manager'},digest:'m',headers:{}},foreign={actor:{id:3n,role:'manager',name:'Synthetic foreign'},digest:'f',headers:{}},viewer={actor:{id:4n,role:'viewer',name:'Synthetic viewer'},digest:'v',headers:{}};
process.env.SAURES_PILOT_DEMO='1';process.env.DATABASE_URL='postgresql://saures_demo:synthetic-unused@127.0.0.1:55432/saures_demo?schema=saures_pilot';
const hash=v=>createHash('sha256').update(JSON.stringify(v)).digest('hex');const wire='b'.repeat(64);const stamp=new Date('2026-12-01T10:00:00.000Z');
const reject=(f,status,code)=>assert.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const match=(row,where)=>Object.entries(where).every(([k,v])=>v&&typeof v==='object'&&'in' in v?v.in.includes(row[k]):row[k]===v);
function fixture({identity=true,mode='demo'}={}){
 const users=[admin.actor,manager.actor,foreign.actor,viewer.actor].map(a=>({...a,active:1n}));const sessions={a:1n,m:2n,f:3n,v:4n};
 const mappings=[{entity:'mailbox',alias:'DEMO-BOX',entity_id:2n},{entity:'sender',alias:'DEMO-SENDER',entity_id:10n}],clients=[{id:10n,merged_into:null}];
 let state={cursor:null,receipts:[],messages:[],tasks:[],audits:[],draft:null,send:null,review:null};let failAudit=null;
 const t={
  $queryRaw:async(strings,...bindings)=>{const q=Prisma.sql(strings,...bindings),s=q.sql,a=q.values;
   if(/SELECT current_database\(\)/.test(s))return [{ok:identity}];
   if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(s))return[];
   if(/FROM pilot_sessions.*FOR SHARE/s.test(s))return [{digest:a[0]}];
   if(/FROM saures_pilot.pilot_mail_imap_cursors/.test(s))return state.cursor?[state.cursor]:[];
   if(/INSERT INTO saures_pilot.pilot_mail_imap_cursors/.test(s)){if(state.cursor)return[];return [state.cursor={mailbox_alias:a[0],owner_id:a[1],uidvalidity:a[2],last_uid:0n,revision:0n,previous_last_uid:null,batch_sha256:null}]}
   if(/FROM saures_pilot.pilot_mail_imap_receipts/.test(s))return state.receipts.filter(r=>r.mailbox_alias===a[0]&&r.uidvalidity===a[1]&&r.uid===a[2]);
   if(/FROM saures_pilot.pilot_mail_drafts/.test(s))return state.draft?[state.draft]:[];
   if(/FROM saures_pilot.pilot_mail_send_preparations/.test(s))return state.send?[state.send]:[];
   if(/FROM saures_pilot.pilot_mail_unknown_reviews/.test(s))return state.review?[state.review]:[];
   if(/INSERT INTO saures_pilot.pilot_mail_unknown_reviews/.test(s)){if(state.review)return[];const [message_id,actor_id,reason]=a;return [state.review={message_id,actor_id,reason,reviewed_at:stamp}]}
   if(/INSERT INTO saures_pilot.pilot_mail_send_preparations/.test(s)){
    if(state.send)return[];const [message_id,draft_revision,owner_id,client_id,mailbox_alias,sender_alias,subject,body,snapshot_sha256,request_id]=a;
    return [state.send={message_id,draft_revision,owner_id,client_id,mailbox_alias,sender_alias,subject,body,snapshot_sha256,request_id,prepared_at:stamp,status:'awaiting_provider',claim_token:null,wire_sha256:null,expired:null}];
   }
   if(/UPDATE saures_pilot.pilot_mail_send_preparations SET status='unknown'/.test(s)){const x=state.send;if(!x||!x.expired||x.status!=='claimed'||x.message_id!==a[0]||x.claim_token!==a[1]||x.wire_sha256!==a[2])return[];x.status='unknown';return[x]}
   if(/UPDATE saures_pilot.pilot_mail_send_preparations SET status=CASE/.test(s)){const x=state.send;if(!x||x.status!=='claimed'||x.message_id!==a[1]||x.claim_token!==a[2]||x.wire_sha256!==a[3]||x.request_id!==a[4])return[];x.status=x.expired?'unknown':a[0];return[x]}
   assert.fail('Unexpected SQL '+s);
  },
  $executeRaw:async(strings,...bindings)=>{const q=Prisma.sql(strings,...bindings),s=q.sql,a=q.values;
   if(/INSERT INTO saures_pilot.pilot_mail_imap_receipts/.test(s)){const [mailbox_alias,uidvalidity,uid,disposition,raw_sha256,payload_sha256,message_id]=a;if(state.receipts.some(x=>x.uid===uid))return 0;state.receipts.push({mailbox_alias,uidvalidity,uid,disposition,raw_sha256,payload_sha256,message_id});return 1}
   if(/UPDATE saures_pilot.pilot_mail_imap_cursors/.test(s)){const [last,previousSet,batchSha,mailbox,epoch,previous,revision,owner]=a,c=state.cursor;assert.equal(previousSet,previous);assert.match(batchSha,/^[0-9a-f]{64}$/);if(!c||c.mailbox_alias!==mailbox||c.uidvalidity!==epoch||c.last_uid!==previous||c.revision!==revision||c.owner_id!==owner)return 0;state.cursor={...c,last_uid:last,revision:revision+1n,previous_last_uid:previousSet,batch_sha256:batchSha};return 1}
   if(/UPDATE saures_pilot.pilot_mail_send_preparations SET status='claimed'/.test(s)){const [token,sha,i,req,snap]=a,x=state.send;if(!x||x.status!=='awaiting_provider'||x.message_id!==i||x.request_id!==req||x.snapshot_sha256!==snap)return 0;Object.assign(x,{status:'claimed',claim_token:token,wire_sha256:sha,expired:false});return 1}
   assert.fail('Unexpected SQL '+s);
  },
  pilotSession:{findUnique:async({where})=>({user_id:sessions[where.digest],expires_at:new Date('2099-01-01')})},
  meta:{findUnique:async()=>({value:mode})},
  user:{findUnique:async({where})=>users.find(x=>match(x,where))??null,findFirst:async({where})=>users.find(x=>match(x,where))??null},
  mailMapping:{findFirst:async({where})=>mappings.find(x=>match(x,where))??null},client:{findFirst:async({where})=>clients.find(x=>match(x,where))??null},
  mailMessage:{findFirst:async({where})=>state.messages.find(x=>match(x,where))??null,findUnique:async({where})=>state.messages.find(x=>match(x,where))??null,findMany:async({where})=>state.messages.filter(x=>match(x,where)),create:async({data})=>{const x={...data,id:BigInt(state.messages.length+1)};state.messages.push(x);return x}},
  task:{create:async({data})=>{const x={...data,id:BigInt(state.tasks.length+1)};state.tasks.push(x);return x},findFirst:async({where})=>state.tasks.find(x=>match(x,where))??null},
  pilotAudit:{create:async({data})=>{if(failAudit===data.action)throw Error('synthetic audit rollback');state.audits.push(data)}},mailDraft:{findUnique:async()=>state.draft},
 };
 const db={$transaction:async(fn,options)=>{assert.ok(['Serializable','RepeatableRead'].includes(options.isolationLevel));const before=structuredClone(state);try{return await fn(t)}catch(e){state=before;throw e}}};
 return {db,state:()=>state,controller:new MailController(db),draft:(rev=1n)=>{state.draft={revision:rev,message_id:1n,subject:'Synthetic reply',body:'Synthetic body',actor_id:2n,updated_at:stamp}},expire:()=>{state.send.expired=true},failAudit:(action)=>{failAudit=action},restore:(data)=>{state=structuredClone(data)}};
}
const init={mailbox_alias:'DEMO-BOX',uidvalidity:123};
function message(uid,sender_alias='DEMO-SENDER'){return {uid,external_key:hash(['imap-uid-v1','DEMO-BOX',123,uid]),raw_sha256:'a'.repeat(64),sender_alias,thread_id:'DEMO-THREAD',received_at:stamp.toISOString(),subject:'Fixture',body:'Synthetic'};}
const first={...init,expected_last_uid:0,expected_revision:'0',scanned_through:2,holes:[1],messages:[message(2)]};
async function seed(f){await api.initializeImapCursor(f.db,admin,init);await api.commitImapBatch(f.db,manager,first);f.draft()}

test('IMAP explicit epoch, complete range with holes, exact replay and mapping failure roll back all projections/cursor',async()=>{
 const f=fixture();await reject(()=>api.initializeImapCursor(f.db,manager,init),403);await api.initializeImapCursor(f.db,admin,init);await api.initializeImapCursor(f.db,admin,init);
 await reject(()=>api.initializeImapCursor(f.db,admin,{...init,uidvalidity:124}),409,'MAIL_CURSOR_RESET_REQUIRED');await reject(()=>api.commitImapBatch(f.db,foreign,first),404);
 await reject(()=>api.commitImapBatch(f.db,manager,{...first,holes:[]}),400);assert.equal(f.state().cursor.last_uid,0n);
 const r=await api.commitImapBatch(f.db,manager,first);assert.equal(r.last_uid,2n);assert.equal(r.revision,1n);assert.equal(r.holes,1);assert.equal(r.projected,1);assert.equal(r.network,false);
 assert.equal((await api.commitImapBatch(f.db,manager,first)).decision,'duplicate');assert.equal(f.state().messages.length,1);assert.equal(f.state().tasks.length,1);assert.equal(f.state().receipts.length,2);assert.equal(f.state().audits.length,2);
 const persisted={...f.state().cursor};assert.equal(persisted.previous_last_uid,0n);assert.match(persisted.batch_sha256,/^[0-9a-f]{64}$/);
 await reject(()=>api.commitImapBatch(f.db,manager,{...first,expected_last_uid:1,holes:[]}),409,'MAIL_CURSOR_CONFLICT');
 await reject(()=>api.commitImapBatch(f.db,manager,{...first,holes:[2],messages:[message(1)]}),409,'MAIL_RECEIPT_CONFLICT');
 await reject(()=>api.commitImapBatch(f.db,manager,{...first,messages:[{...message(2),raw_sha256:'c'.repeat(64)}]}),409,'MAIL_RECEIPT_CONFLICT');
 assert.deepEqual(f.state().cursor,persisted);assert.equal(f.state().audits.length,2);assert.equal(f.state().messages.length,1);
 await reject(()=>api.commitImapBatch(f.db,manager,{...first,uidvalidity:124}),409,'MAIL_CURSOR_RESET_REQUIRED');
 const badBatch={...init,expected_last_uid:2,expected_revision:'1',scanned_through:4,holes:[],messages:[message(3),message(4,'DEMO-MISSING')]};
 await reject(()=>api.commitImapBatch(f.db,manager,badBatch),409,'MAIL_MAPPING_CONFLICT');assert.equal(f.state().cursor.last_uid,2n);assert.equal(f.state().receipts.length,2);assert.equal(f.state().messages.length,1);assert.equal(f.state().tasks.length,1);
});

test('synthetic runtime, actual DB identity and demo metadata are all required before any mail write',async()=>{
 const f=fixture();try{process.env.SAURES_PILOT_DEMO='0';await assert.rejects(()=>api.initializeImapCursor(f.db,admin,init),/synthetic demo only/);assert.equal(f.state().cursor,null)}finally{process.env.SAURES_PILOT_DEMO='1'}
 for(const opts of [{identity:false},{mode:'other'}]){const db=fixture(opts);await reject(()=>api.initializeImapCursor(db.db,admin,init),403);assert.equal(db.state().cursor,null);assert.equal(db.state().audits.length,0)}
});

test('outbound preparation controller: current stored revision, exact idempotency, scoped metadata and stale draft blocked',async()=>{
 const f=fixture();await seed(f);assert.equal((await f.controller.detail(manager,'1')).sendPreparation,null);
 await reject(()=>f.controller.sendPreparation(foreign,'1',{revision:'1'}),404);await reject(()=>f.controller.sendPreparation(viewer,'1',{revision:'1'}),403);await reject(()=>f.controller.sendPreparation(manager,'1',{revision:'1',recipient:'wrong'}),400);
 const p=await f.controller.sendPreparation(manager,'1',{revision:'1'});assert.equal(p.status,'awaiting_provider');assert.equal(p.network,false);assert.equal(p.draft_current,true);assert.match(p.request_id,/^DEMO-SMTP-[0-9a-f]{64}$/);assert.ok(!('claim_token'in p));assert.deepEqual(await f.controller.sendPreparation(manager,'1',{revision:'1'}),p);
 assert.deepEqual((await f.controller.detail(manager,'1')).sendPreparation,p);assert.equal(f.state().audits.filter(x=>x.action==='mail.send.prepare').length,1);
 f.draft(2n);assert.equal((await f.controller.detail(manager,'1')).sendPreparation.draft_current,false);await reject(()=>f.controller.sendPreparation(manager,'1',{revision:'2'}),409,'MAIL_SEND_PREPARATION_CONFLICT');await reject(()=>api.claimSyntheticSend(f.db,manager,1n,{request_id:p.request_id,wire_sha256:wire}),409,'MAIL_SEND_PREPARATION_CONFLICT');
});

test('one-shot fenced claim/outcome, replay and expired ambiguity never reacquire or claim delivery',async()=>{
 for(const expired of [false,true]){
  const f=fixture();await seed(f);const p=await api.prepareSend(f.db,manager,1n,{revision:'1'}),request={request_id:p.request_id,wire_sha256:wire};const c=await api.claimSyntheticSend(f.db,manager,1n,request);assert.equal(c.allowSyntheticAttempt,true);assert.match(c.claim_token,/^[0-9a-f]{64}$/);
  if(expired)f.expire();const replay=await api.claimSyntheticSend(f.db,manager,1n,request);assert.equal(replay.allowSyntheticAttempt,false);assert.ok(!('claim_token'in replay));
  await reject(()=>api.claimSyntheticSend(f.db,manager,1n,{...request,wire_sha256:'c'.repeat(64)}),409,'MAIL_SEND_PREPARATION_CONFLICT');
  const outcome={...request,claim_token:c.claim_token,outcome:'simulated_accepted'};await reject(()=>api.recordSyntheticSendOutcome(f.db,manager,1n,{...outcome,claim_token:'0'.repeat(64)}),409,'MAIL_SEND_PREPARATION_CONFLICT');
  const result=await api.recordSyntheticSendOutcome(f.db,manager,1n,outcome);assert.equal(result.status,expired?'unknown':'simulated_accepted');assert.equal(result.network,false);assert.deepEqual(await api.recordSyntheticSendOutcome(f.db,manager,1n,outcome),result);
  assert.equal((await api.claimSyntheticSend(f.db,manager,1n,request)).allowSyntheticAttempt,false);assert.equal(f.state().audits.filter(x=>x.action==='mail.send.claim').length,1);
 }
});

test('synthetic SMTP worker uses immutable snapshot and committed claim, exact single fixture call, ambiguity fails closed',async()=>{
 for(const [fixtureResult,expected] of [['simulated_accepted','simulated_accepted'],['simulated_rejected','simulated_rejected'],[{status:'sent'},'unknown'],[Error('fixture port failure'),'unknown']]){
  const f=fixture();await seed(f);const prep=await api.prepareSend(f.db,manager,1n,{revision:'1'});let calls=0;
  const run=await api.runSyntheticSmtp(f.db,manager,1n,plan=>{
   calls++;assert.equal(f.state().send.status,'claimed');assert.equal(f.state().send.wire_sha256,plan.wire_sha256);assert.ok(Object.isFrozen(plan));assert.equal(plan.request_id,prep.request_id);assert.equal(plan.subject,'Synthetic reply');assert.equal(plan.body,'Synthetic body');assert.equal(plan.network,false);assert.equal(plan.simulation,true);assert.ok(!('claim_token'in plan));
   if(fixtureResult instanceof Error)throw fixtureResult;return fixtureResult;
  });assert.equal(run.status,expected);assert.equal(run.network,false);assert.equal(run.attempted,true);assert.equal(calls,1);
  const restored=fixture();restored.restore(f.state());const again=await api.runSyntheticSmtp(restored.db,manager,1n,()=>{calls++;return 'simulated_accepted'});assert.equal(again.status,expected);assert.equal(again.attempted,false);assert.equal(calls,1);
 }
 const f=fixture();await seed(f);await api.prepareSend(f.db,manager,1n,{revision:'1'});f.state().send.subject='Changed stored content';await reject(()=>api.runSyntheticSmtp(f.db,manager,1n,()=>assert.fail('never invoke corrupt snapshot')),409,'MAIL_SEND_PREPARATION_CONFLICT');
});

test('worker interruption and restore keep durable fence; expiry becomes UNKNOWN; never report failed outcome persistence as success',async()=>{
 const f=fixture();await seed(f);await api.prepareSend(f.db,manager,1n,{revision:'1'});f.failAudit('mail.send.simulated_accepted');let calls=0;
 await assert.rejects(()=>api.runSyntheticSmtp(f.db,manager,1n,()=>{calls++;return 'simulated_accepted'}),/synthetic audit rollback/);assert.equal(calls,1);assert.equal(f.state().send.status,'claimed');
 const restored=fixture();restored.restore(f.state());const port=()=>{calls++;return 'simulated_accepted'};assert.equal((await api.runSyntheticSmtp(restored.db,manager,1n,port)).status,'claimed');restored.expire();assert.equal((await api.runSyntheticSmtp(restored.db,manager,1n,port)).status,'unknown');assert.equal(calls,1);assert.equal(restored.state().audits.filter(x=>x.action==='mail.send.unknown').length,1);
 const timed=fixture();await seed(timed);await api.prepareSend(timed.db,manager,1n,{revision:'1'});assert.equal((await api.runSyntheticSmtp(timed.db,manager,1n,()=>new Promise(()=>{}))).status,'unknown');
});

test('scoped UNKNOWN-only manual closure is immutable and audited once, allows stale draft, rejects changed reason and late success',async()=>{
 const f=fixture();await seed(f);const p=await api.prepareSend(f.db,manager,1n,{revision:'1'}),req={request_id:p.request_id,reason:'duplicate_risk'};
 await reject(()=>f.controller.closeUnknown(manager,'1',req),409,'MAIL_SEND_PREPARATION_CONFLICT');await reject(()=>f.controller.closeUnknown(foreign,'1',req),404);await reject(()=>f.controller.closeUnknown(viewer,'1',req),403);await reject(()=>f.controller.closeUnknown(manager,'1',{...req,reason:'free form'}),400);
 const claim=await api.claimSyntheticSend(f.db,manager,1n,{request_id:p.request_id,wire_sha256:wire});await reject(()=>f.controller.closeUnknown(manager,'1',req),409);f.expire();f.draft(2n);
 f.failAudit('mail.send.close_unknown');await assert.rejects(()=>f.controller.closeUnknown(manager,'1',req),/synthetic audit rollback/);assert.equal(f.state().send.status,'claimed');assert.equal(f.state().review,null);f.failAudit(null);
 const closed=await f.controller.closeUnknown(manager,'1',req);assert.equal(closed.status,'unknown');assert.equal(closed.draft_current,false);assert.deepEqual(closed.review,{decision:'closed_without_resend',reason:'duplicate_risk',reviewed_at:stamp.toISOString()});assert.equal(f.state().review.actor_id,2n);
 assert.deepEqual(await f.controller.closeUnknown(manager,'1',req),closed);assert.deepEqual((await f.controller.detail(manager,'1')).sendPreparation,closed);
 await reject(()=>f.controller.closeUnknown(manager,'1',{...req,reason:'operator_closed'}),409);await reject(()=>f.controller.closeUnknown(manager,'1',{...req,request_id:'DEMO-SMTP-'+'0'.repeat(64)}),409);
 assert.equal((await api.recordSyntheticSendOutcome(f.db,manager,1n,{request_id:p.request_id,wire_sha256:wire,claim_token:claim.claim_token,outcome:'simulated_accepted'})).status,'unknown');
 assert.equal((await api.runSyntheticSmtp(f.db,manager,1n,()=>assert.fail('never retry closed intent'))).status,'unknown');assert.equal(f.state().audits.filter(x=>x.action==='mail.send.close_unknown').length,1);
});
