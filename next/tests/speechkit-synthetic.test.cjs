const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {createHash}=require('node:crypto');
const {Prisma}=require('@prisma/client');
const ts=require('typescript');
require('reflect-metadata');
const priorTs=require.extensions['.ts'];
require.extensions['.ts']=(module,path)=>{
 const {outputText,diagnostics}=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});
 assert.deepEqual(diagnostics,[]);module._compile(outputText,path);
};
let submitSyntheticSpeechkit,pollSyntheticSpeechkit,collectSyntheticSpeechkit,getSyntheticSpeechkitUnknownReview,closeSyntheticSpeechkitUnknownReview;
try{({submitSyntheticSpeechkit,pollSyntheticSpeechkit,collectSyntheticSpeechkit,getSyntheticSpeechkitUnknownReview,closeSyntheticSpeechkitUnknownReview}=require('../apps/api/src/speechkit-synthetic.ts'));}
finally{if(priorTs)require.extensions['.ts']=priorTs;else delete require.extensions['.ts'];}
const req={actor:{id:2n,role:'manager',name:'Synthetic'},digest:'synthetic',headers:{}};
const content=Buffer.from('RIFF0000WAVEdata');
const sha=createHash('sha256').update(content).digest('hex');
const baseCall={id:1n,owner_id:2n,client_id:10n,revision:0n,duration:25n,outcome:'answered',status:'Новый',transcript:'',transcript_source:''};
const baseAudio={mime:'audio/wav',sha256:sha,actual_sha256:sha,byte_length:BigInt(content.length),header:content.subarray(0,12)};
const baseJob={call_id:1n,audio_sha256:sha,audio_mime:baseAudio.mime,audio_bytes:baseAudio.byte_length,call_duration:25n,call_revision:0n,owner_id:2n,client_id:10n,requested_by:2n,requested_at:new Date('2026-12-01T10:00:00Z'),status:'awaiting_provider'};
const operation=(id='DEMO-one',done=false)=>({httpStatus:200,bodyJson:JSON.stringify({id,done,...(done?{response:{}}:{})})});
const stream=text=>[Buffer.from(JSON.stringify({result:{final:{finalIndex:0,alternatives:[{text}]}}}))];
const requiredEnv={SAURES_PILOT_DEMO:'1',SAURES_SYNTHETIC_SPEECHKIT_TEST:'1',SAURES_SYNTHETIC_AUTH:'0',DATABASE_URL:'postgresql://saures_demo:synthetic@127.0.0.1:55432/saures_demo?schema=saures_pilot'};
async function withEnv(f){const prev=Object.fromEntries(Object.keys(requiredEnv).map(k=>[k,process.env[k]]));Object.assign(process.env,requiredEnv);try{return await f();}finally{for(const [k,v] of Object.entries(prev)){if(v===undefined)delete process.env[k];else process.env[k]=v;}}}
function fixture(opts={}){
 let call={...baseCall,...opts.call},audio=opts.audio===null?null:{...baseAudio,...opts.audio},job=opts.job===null?null:{...baseJob,...opts.job},run=null,receipt=null,unknownReview=null,inTx=false,revoked=false;
 const audits=[],events=[],calls={submit:0,poll:0,result:0};const r=opts.request??req;
 const mock={
  $queryRaw:async(strings,...bindings)=>{
   assert.ok(inTx);const q=Prisma.sql(strings,...bindings),text=q.sql,args=q.values;
   if(text.includes('current_database()'))return [{demo:!opts.nonDemo}];
   if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(text))return[];
   if(/FROM pilot_sessions.*FOR SHARE/s.test(text))return revoked||opts.revoked?[]:[{digest:args[0]}];
   if(/FROM saures_pilot.calls.*FOR UPDATE/s.test(text)){assert.deepEqual(args,[call.id,call.owner_id]);return [{id:call.id}];}
   if(/FROM saures_pilot.call_audio/.test(text)){assert.deepEqual(args,[call.id]);assert.match(text,/FOR SHARE/);return audio?[audio]:[];}
   if(/FROM saures_pilot.pilot_speechkit_jobs/.test(text))return job?[job]:[];
   if(/FROM saures_pilot.users.*FOR SHARE/s.test(text))return opts.inactiveOwner?[]:[{id:call.owner_id}];
   if(/FROM saures_pilot.clients.*FOR SHARE/s.test(text))return opts.mergedClient?[]:[{id:call.client_id}];
   if(/SELECT .*FROM saures_pilot.pilot_speechkit_unknown_reviews/s.test(text))return unknownReview?[{...unknownReview}]:[];
   if(/INSERT INTO saures_pilot.pilot_speechkit_unknown_reviews/.test(text)){
    assert.match(text,/ON CONFLICT\(call_id\) DO NOTHING/);assert.equal(args[0],call.id);assert.equal(args[2],call.revision);assert.equal(args[3],r.actor.id);
    if(unknownReview)return[];unknownReview={run_id:args[1],call_revision:args[2],actor_id:args[3],reason:args[4],reviewed_at:new Date('2026-12-20T00:00:00Z')};return [{...unknownReview}];
   }
   if(/SELECT .*FROM saures_pilot.pilot_speechkit_runs/s.test(text)){assert.match(text,/FOR UPDATE/);return run?[{...run}]:[];}
   if(/INSERT INTO saures_pilot.pilot_speechkit_runs/.test(text)){
    assert.match(text,/ON CONFLICT\(call_id\) DO NOTHING/);assert.match(text,/'synthetic-fixture','unknown'/);
    if(run)return[];run={call_id:args[0],claim_token:args[1],claimed_by:args[2],mode:'synthetic-fixture',status:'unknown',operation_id:null};return [{...run}];
   }
   if(/UPDATE saures_pilot.pilot_speechkit_runs/.test(text)){
    if(text.includes('result_text=')){
     assert.equal(args[3],call.id);assert.equal(args[4],run.claim_token);assert.equal(args[5],run.operation_id);assert.equal(run.status,'ready');
     receipt={text:args[1],hash:args[2]};run={...run,status:args[0]};
    }else{
     assert.equal(args[2],call.id);assert.equal(args[3],run.claim_token);assert.equal(args[4],run.status);assert.equal(args[5],run.operation_id);
     run={...run,status:args[0],operation_id:args[1]};
    }return [{...run}];
   }
   assert.fail('Unexpected SQL '+text);
  },
  pilotSession:{findUnique:async()=>({user_id:r.actor.id,expires_at:new Date('2099-01-01')})},
  user:{findUnique:async()=>({...r.actor,active:1n,role:opts.downgraded?'viewer':r.actor.role})},
  call:{findUnique:async()=>call,updateMany:async({where,data})=>{
   for(const [key,value] of Object.entries(where))assert.equal(call[key],value);
   if(opts.casMiss)return{count:0};call={...call,...data,revision:call.revision+1n};return{count:1};
  }},
  callAudio:{findUnique:async()=>({mime:audio.mime,sha256:audio.sha256,content:opts.content??content})},
  pilotCallResult:{findUnique:async()=>opts.review??null},
  pilotAudit:{create:async({data})=>{assert.equal(data.actor_id,r.actor.id);audits.push(data);if(opts.auditError===data.action)throw Error('Audit rollback');}},
 };
 const db={$transaction:async(fn,options)=>{
  assert.equal(options.isolationLevel,'Serializable');assert.equal(inTx,false);inTx=true;
  const old={call:{...call},run:run&&{...run},receipt,unknownReview,auditN:audits.length};
  try{const x=await fn(mock);events.push('commit:'+run?.status);return x;}
  catch(e){call=old.call;run=old.run;receipt=old.receipt;unknownReview=old.unknownReview;audits.length=old.auditN;events.push('rollback');throw e;}
  finally{inTx=false;}
 }};
 const port={kind:'synthetic-fixture',submit:async(meta)=>{
  calls.submit++;assert.equal(inTx,false);assert.equal(run.status,'unknown');assert.ok(events.includes('commit:unknown'));
  assert.deepEqual(meta,{callId:'1',sha256:sha,mime:'audio/wav',bytes:content.length,durationSeconds:25});assert.ok(Object.isFrozen(meta));
  return opts.submit?opts.submit():operation();
 },poll:async(op)=>{calls.poll++;assert.equal(inTx,false);assert.equal(op,run.operation_id);return opts.poll?opts.poll():operation(op,true);},result:async(op)=>{calls.result++;assert.equal(inTx,false);assert.equal(op,run.operation_id);return opts.result?opts.result():stream('Synthetic transcript');}};
 return {calls,events,audits,port,get run(){return run;},get call(){return call;},get receipt(){return receipt;},get unknownReview(){return unknownReview;},updateCall:patch=>{call={...call,...patch};},revoke:()=>{revoked=true;},
  unknownReviewView:()=>getSyntheticSpeechkitUnknownReview(db,r,1n),closeUnknown:input=>closeSyntheticSpeechkitUnknownReview(db,r,1n,input),submit:()=>submitSyntheticSpeechkit(db,r,1n,port),poll:()=>pollSyntheticSpeechkit(db,r,1n,port),collect:()=>collectSyntheticSpeechkit(db,r,1n,port)};
}

test('synthetic lifecycle commits unknown before metadata-only submit, poll-only ID, CAS result and audit',()=>withEnv(async()=>{
 const f=fixture();assert.equal((await f.submit()).status,'pending');assert.equal((await f.submit()).status,'pending');assert.equal(f.calls.submit,1);
 assert.equal((await f.poll()).status,'ready');assert.equal((await f.poll()).status,'ready');assert.equal(f.calls.poll,1);
 assert.equal((await f.collect()).status,'stored');assert.equal(f.call.transcript,'Synthetic transcript');assert.equal(f.call.transcript_source,'speechkit-demo');assert.equal(f.call.revision,1n);
 assert.deepEqual(f.receipt,{text:f.call.transcript,hash:createHash('sha256').update(f.call.transcript).digest('hex')});assert.equal(f.calls.result,1);
 assert.deepEqual(f.audits.map(x=>x.action),['call.recognition.synthetic.claim','call.recognition.synthetic.pending','call.recognition.synthetic.ready','call.recognition.synthetic.stored']);
 await assert.rejects(f.submit);await assert.rejects(f.collect);assert.equal(f.calls.submit,1);assert.equal(f.calls.result,1);
}));

test('lost submit acknowledgement and non-DEMO/invalid operation cannot resubmit or poll',()=>withEnv(async()=>{
 for(const opts of [{submit:()=>{throw Error('timeout');}},{submit:()=>operation('outside-synthetic')},{submit:()=>({httpStatus:200,bodyJson:'{"id":"DEMO-one","done":true,"response":1.5}'})}]){
  const f=fixture(opts);assert.equal((await f.submit()).status,'unknown');assert.equal(f.run.operation_id,null);await f.submit();await f.poll();await f.collect();assert.deepEqual(f.calls,{submit:1,poll:0,result:0});assert.equal(f.call.transcript,'');
 }
}));

test('lost/mismatched poll response preserves known operation and allows explicit poll only',()=>withEnv(async()=>{
 let n=0;const f=fixture({poll:()=>{if(n++===0)throw Error('timeout');if(n===2)return operation('DEMO-wrong',true);return operation('DEMO-one',true);}});
 await f.submit();assert.equal((await f.poll()).status,'unknown');assert.equal(f.run.operation_id,'DEMO-one');await f.submit();assert.equal(f.calls.submit,1);
 assert.equal((await f.poll()).status,'unknown');assert.equal((await f.poll()).status,'ready');assert.equal((await f.collect()).status,'stored');
}));

test('wrong scope/actor/DB, reviewed or stale snapshot, tampered audio and disabled gate reject before port',()=>withEnv(async()=>{
 for(const opts of [{request:{...req,actor:{...req.actor,role:'viewer'}}},{call:{owner_id:4n}},{job:{requested_by:4n}},{nonDemo:true},{revoked:true},{downgraded:true},{review:{}},{call:{client_id:11n}},{call:{transcript:'Manual'}},{audio:{actual_sha256:'a'.repeat(64)}},{content:Buffer.from('changed')},{inactiveOwner:true},{mergedClient:true}]){
  const f=fixture(opts);await assert.rejects(f.submit);assert.equal(f.calls.submit,0);assert.equal(f.run,null);
 }
 const f=fixture();delete process.env.SAURES_SYNTHETIC_SPEECHKIT_TEST;await assert.rejects(f.submit);assert.equal(f.calls.submit,0);
}));

test('result cannot overwrite manually changed call, actor revoked after claim, and malformed stream remains rejected',()=>withEnv(async()=>{
 const stale=fixture({result:()=>{stale.updateCall({transcript:'Manual',transcript_source:'manual',revision:1n});return stream('Wrong');}});
 await stale.submit();await stale.poll();await assert.rejects(stale.collect);assert.equal(stale.call.transcript,'Manual');assert.equal(stale.run.status,'ready');assert.equal(stale.receipt,null);
 const revoked=fixture({submit:()=>{revoked.revoke();return operation();}});await assert.rejects(revoked.submit);assert.equal(revoked.run.status,'unknown');await assert.rejects(revoked.submit);assert.equal(revoked.calls.submit,1);
 const bad=fixture({result:()=>[Buffer.from('{"result":{"partial":{}}}')]});await bad.submit();await bad.poll();assert.equal((await bad.collect()).status,'rejected');assert.equal(bad.call.transcript,'');await bad.collect();assert.equal(bad.calls.result,1);
}));

test('claim audit rollback prevents submit, result audit rollback prevents partial receipt/transcript',()=>withEnv(async()=>{
 const claim=fixture({auditError:'call.recognition.synthetic.claim'});await assert.rejects(claim.submit);assert.equal(claim.run,null);assert.equal(claim.calls.submit,0);
 const result=fixture({auditError:'call.recognition.synthetic.stored'});await result.submit();await result.poll();await assert.rejects(result.collect);assert.equal(result.call.transcript,'');assert.equal(result.run.status,'ready');assert.equal(result.receipt,null);
 const cas=fixture({casMiss:true});await cas.submit();await cas.poll();await assert.rejects(cas.collect);assert.equal(cas.run.status,'ready');assert.equal(cas.receipt,null);
}));

const closure=(view,reason='duplicate_risk')=>({decision:'close_without_resend',reason,run_id:view.run_id,call_revision:view.call_revision});
test('manual unknown review is scoped opaque, idempotent and terminal with UNKNOWN outcome',()=>withEnv(async()=>{
 const f=fixture({submit:()=>{throw Error('timeout');}});
 assert.deepEqual(await f.unknownReviewView(),{state:'not_available'});
 await f.submit();const v=await f.unknownReviewView();assert.equal(v.state,'unknown');assert.equal(v.outcome,'UNKNOWN');assert.equal(v.has_known_operation,false);assert.equal(v.call_revision,'0');assert.match(v.run_id,/^[0-9a-f]{64}$/);assert.notEqual(v.run_id,f.run.claim_token);assert.ok(!JSON.stringify(v).includes(f.run.claim_token));
 await assert.rejects(f.closeUnknown({...closure(v),call_revision:'1'}));await assert.rejects(f.closeUnknown({...closure(v),run_id:'0'.repeat(64)}));await assert.rejects(f.closeUnknown({...closure(v),operation_id:'DEMO-wrong'}));
 const closed=await f.closeUnknown(closure(v));assert.equal(closed.state,'closed');assert.equal(closed.decision,'close_without_resend');assert.equal(closed.outcome,'UNKNOWN');assert.deepEqual(await f.closeUnknown(closure(v)),closed);assert.deepEqual(await f.unknownReviewView(),closed);await assert.rejects(f.closeUnknown(closure(v,'unverified_outcome')));
 assert.equal(f.unknownReview.actor_id,2n);assert.equal(f.unknownReview.call_revision,0n);assert.equal(f.run.status,'unknown');assert.equal(f.run.operation_id,null);assert.equal(f.call.transcript,'');assert.equal(f.audits.filter(x=>x.action==='call.recognition.synthetic.unknown.close_without_resend').length,1);
 for(const a of [f.submit,f.poll,f.collect])assert.equal((await a()).closed,true);assert.deepEqual(f.calls,{submit:1,poll:0,result:0});
}));
test('known operation in UNKNOWN can poll unless closed; closure during poll fences result',()=>withEnv(async()=>{
 let n=0;const f=fixture({poll:async()=>{if(n++===0)throw Error('timeout');const view=await f.unknownReviewView();assert.equal(view.has_known_operation,true);assert.ok(!JSON.stringify(view).includes('DEMO-one'));await f.closeUnknown(closure(view,'operator_closed'));return operation('DEMO-one',true);}});
 await f.submit();assert.deepEqual(await f.unknownReviewView(),{state:'not_available'});await f.poll();const v=await f.unknownReviewView();assert.equal(v.has_known_operation,true);assert.equal((await f.poll()).closed,true);assert.equal(f.run.status,'unknown');assert.equal(f.run.operation_id,'DEMO-one');await f.poll();await f.collect();assert.deepEqual(f.calls,{submit:1,poll:2,result:0});assert.equal(f.call.transcript,'');
}));
test('closure while submit acknowledgement is in flight prevents update; stale approval cannot close a different revision',()=>withEnv(async()=>{
 const f=fixture({submit:async()=>{const v=await f.unknownReviewView();await f.closeUnknown(closure(v));return operation('DEMO-one',true);}});
 assert.equal((await f.submit()).closed,true);assert.equal(f.run.operation_id,null);await f.submit();await f.poll();assert.deepEqual(f.calls,{submit:1,poll:0,result:0});
 const g=fixture({submit:()=>{throw Error('timeout');}});await g.submit();const v=await g.unknownReviewView();g.updateCall({revision:1n});await assert.rejects(g.closeUnknown(closure(v)));assert.equal(g.unknownReview,null);const revised=await g.unknownReviewView();assert.equal(revised.call_revision,'1');await g.closeUnknown(closure(revised));assert.equal(g.unknownReview.call_revision,1n);
 g.updateCall({revision:2n});assert.equal((await g.unknownReviewView()).call_revision,'1');assert.equal((await g.closeUnknown(closure(revised))).call_revision,'1');await assert.rejects(g.closeUnknown({...closure(revised),call_revision:'2'}));assert.equal(g.unknownReview.call_revision,1n);
 g.updateCall({owner_id:5n});await assert.rejects(g.unknownReviewView);await assert.rejects(g.closeUnknown(closure(revised)));
}));
test('unknown close requires current staff/session, demo and atomic audit',()=>withEnv(async()=>{
 for(const opts of [{request:{...req,actor:{...req.actor,role:'viewer'}}},{nonDemo:true},{downgraded:true},{revoked:true},{call:{owner_id:4n}}]){const f=fixture(opts);await assert.rejects(f.unknownReviewView);}
 const f=fixture({submit:()=>{throw Error('timeout');},auditError:'call.recognition.synthetic.unknown.close_without_resend'});await f.submit();const v=await f.unknownReviewView();await assert.rejects(f.closeUnknown(closure(v)));assert.equal(f.unknownReview,null);assert.equal((await f.unknownReviewView()).state,'unknown');f.revoke();await assert.rejects(f.closeUnknown(closure(v)));
}));