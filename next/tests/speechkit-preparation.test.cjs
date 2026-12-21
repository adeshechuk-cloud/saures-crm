const {test}=require('node:test');
const assert=require('node:assert/strict');
const {readFileSync}=require('node:fs');
const {join}=require('node:path');
const {Prisma}=require('@prisma/client');
const ts=require('typescript');
require('reflect-metadata');
const {PATH_METADATA,METHOD_METADATA}=require('@nestjs/common/constants');
const {RequestMethod}=require('@nestjs/common');
// test:all-local does not build the API first. Load actual controller source.
const priorTs=require.extensions['.ts'];
require.extensions['.ts']=(module,path)=>{
 const {outputText,diagnostics}=ts.transpileModule(readFileSync(path,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});
 assert.deepEqual(diagnostics,[]);module._compile(outputText,path);
};
let CommunicationController;
try{({CommunicationController}=require('../apps/api/src/communication.ts'));}
finally{if(priorTs)require.extensions['.ts']=priorTs;else delete require.extensions['.ts'];}

const req={actor:{id:2n,role:'manager',name:'Synthetic'},digest:'synthetic',headers:{}};
const call={id:1n,owner_id:2n,client_id:10n,revision:0n,duration:25n,outcome:'answered',status:'Новый',transcript:'',transcript_source:''};
const audio={mime:'audio/wav',sha256:'a'.repeat(64),actual_sha256:'a'.repeat(64),byte_length:64n,header:Buffer.from('RIFF0000WAVE')};
const createdAt=new Date('2026-12-01T10:00:00Z');
const reject=(f,status,code,reason)=>assert.rejects(f,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code)&&(!reason||e.getResponse()?.reason===reason));

// Invoke the actual transpiled Nest controller with an instrumented mock store.
// This qualifies authorization order, DTO and raw SQL bindings; not PG semantics.
function fixture(opts={}){
 const events=[];let current=opts.call??{...call},recording='audio' in opts?opts.audio:{...audio},job=opts.job??null,review=opts.review??null;
 const actor=opts.actor??req;
 const db={
  $queryRaw:async(strings,...bindings)=>{
   const sql=Prisma.sql(strings,...bindings);const text=sql.sql,args=sql.values;
   if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(text))return[];
   if(/FROM pilot_sessions.*FOR SHARE/s.test(text)){events.push('authorize');return opts.revoked?[]:[{digest:args[0]}];}
   if(/FROM saures_pilot.calls.*FOR SHARE/s.test(text)){assert.deepEqual(args,[current.id]);events.push('lock-call');return [{id:current.id}];}
   if(/FROM saures_pilot.call_audio/.test(text)){assert.deepEqual(args,[current.id]);assert.match(text,/sha256\(content\)/);events.push(text.includes('FOR SHARE')?'lock-audio':'read-audio');return recording?[recording]:[];}
   if(/FROM saures_pilot.pilot_speechkit_jobs/.test(text)){assert.deepEqual(args,[current.id]);events.push('read-job');return job?[job]:[];}
   if(/INSERT INTO saures_pilot.pilot_speechkit_jobs/.test(text)){
    events.push('insert');assert.match(text,/ON CONFLICT \(call_id\) DO NOTHING/);
    assert.deepEqual(args,[current.id,recording.sha256,recording.mime,recording.byte_length,current.duration,current.revision,current.owner_id,current.client_id,actor.actor.id]);
    if(opts.conflict)throw new Prisma.PrismaClientKnownRequestError('Synthetic abort',{code:'P2010',clientVersion:'synthetic',meta:{code:'40001'}});
    if(opts.race||job)return[];
    return [job={call_id:current.id,audio_sha256:recording.sha256,audio_mime:recording.mime,audio_bytes:recording.byte_length,call_duration:current.duration,call_revision:current.revision,owner_id:current.owner_id,client_id:current.client_id,requested_by:actor.actor.id,status:'awaiting_provider',requested_at:createdAt}];
   }
   assert.fail('Unexpected SQL: '+text);
  },
  pilotSession:{findUnique:async()=>({user_id:actor.actor.id,expires_at:new Date('2099-01-01')})},
  user:{findUnique:async()=>({...actor.actor,role:opts.downgraded?'viewer':actor.actor.role,active:1n})},
  call:{findUnique:async({where})=>{events.push('call');return where.id===current.id?current:null;}},
  legacyCallDetail:{findUnique:async()=>({phone:'DEMO'})},
  pilotCallResult:{findUnique:async()=>review},callDraft:{findMany:async()=>[]},
  pilotAudit:{create:async({data})=>{assert.deepEqual(data,{actor_id:actor.actor.id,action:'call.recognition.prepare',entity_id:current.id});events.push('audit');if(opts.auditError)throw Error('Synthetic audit abort');}},
 };
 const controller=new CommunicationController({$transaction:async(fn,options)=>{
  events.push(options.isolationLevel);const prior=job;try{return await fn(db)}catch(e){job=prior;throw e;}
 }});
 return {events,detail:(id='1')=>controller.detail(actor,id),post:(body=undefined,id='1')=>controller.recognition(actor,id,body),
  changeCall:patch=>{current={...current,...patch};},changeAudio:patch=>{recording={...recording,...patch}},job:()=>job};
}

test('route is bound; fresh and upgrade table definitions are identical with guarded update',()=>{
 const route=CommunicationController.prototype.recognition;
 assert.equal(Reflect.getMetadata(PATH_METADATA,CommunicationController),'api/pilot/communication');
 assert.equal(Reflect.getMetadata(PATH_METADATA,route),'calls/:id/recognition');
 assert.equal(Reflect.getMetadata(METHOD_METADATA,route),RequestMethod.POST);
 const baseline=readFileSync(join(__dirname,'../migration/schema.sql'),'utf8');
 const update=readFileSync(join(__dirname,'../migration/updates/008_speechkit_preparation.sql'),'utf8');
 const table=sql=>sql.match(/CREATE TABLE saures_pilot\.pilot_speechkit_jobs \([\s\S]*?\n\);/)[0];
 assert.equal(table(baseline),table(update));assert.match(update,/current_database\(\) <> 'saures_demo'/);assert.match(update,/current_user <> 'saures_demo'/);assert.match(update,/legacy_account_id/);assert.match(table(update),/PRIMARY KEY REFERENCES saures_pilot\.calls\(id\)/);assert.match(table(update),/CHECK\(status='awaiting_provider'\)/);
});

test('read is scoped and consistent; exact duplicate creates only one durable local job/audit',async()=>{
 const f=fixture();let detail=await f.detail();assert.equal(detail.hasAudio,true);assert.equal(detail.call.phone,'DEMO');assert.deepEqual(detail.recognition,{status:'not_requested',reason:null,job:null});assert.equal(f.events[0],'RepeatableRead');
 const prepared=await f.post();assert.deepEqual(prepared,{status:'awaiting_provider',reason:null,job:{audio_sha256:audio.sha256,call_revision:'0',requested_at:createdAt.toISOString(),status:'awaiting_provider'}});
 assert.deepEqual(await f.post({}),prepared);detail=await f.detail();assert.deepEqual(detail.recognition,prepared);assert.equal(detail.call.revision,'0');assert.equal(detail.call.transcript,'');
 assert.equal(f.events.filter(e=>e==='insert').length,1);assert.equal(f.events.filter(e=>e==='audit').length,1);
 assert.ok(f.events.includes('Serializable'));assert.ok(f.events.includes('lock-call'));assert.ok(f.events.includes('lock-audio'));
 assert.equal(f.job().requested_by,2n);assert.ok(!('requested_by' in prepared.job));assert.ok(!('content' in prepared.job));
});

test('foreign/missing, viewer, revoked and downgraded cannot query recording or insert; payload cannot override',async()=>{
 for(const [opts,id,status] of [[{call:{...call,owner_id:3n}},'1',404],[{},'999',404],[{actor:{...req,actor:{...req.actor,role:'viewer'}}},'1',403],[{revoked:true},'1',401],[{downgraded:true},'1',403]]){
  const f=fixture(opts);await reject(()=>f.post({requested_by:7},id),status);assert.ok(!f.events.includes('lock-audio'));assert.ok(!f.events.includes('insert'));assert.ok(!f.events.includes('audit'));
  if(status===404||opts.actor)await reject(()=>f.detail(id),status);
 }
 const f=fixture();for(const payload of [{audio_sha256:'forged'},[],null,'bad'])await reject(()=>f.post(payload),400);assert.ok(!f.events.includes('insert'));
});

test('blocked reasons mirror actual call/audio; no writes for not eligible, tampered or completed records',async()=>{
 for(const [opts,reason] of [[{call:{...call,outcome:'missed'}},'call_not_answered'],[{call:{...call,duration:0n}},'invalid_duration'],[{review:{}},'review_completed'],[{call:{...call,transcript:'Existing'}},'transcript_exists'],[{audio:null},'recording_missing'],[{audio:{...audio,actual_sha256:'b'.repeat(64)}},'recording_integrity_failed'],[{audio:{...audio,header:Buffer.from('bad')}},'unsupported_audio']]){
  const f=fixture(opts);assert.equal((await f.detail()).recognition.reason,reason);await reject(()=>f.post(),409,'RECOGNITION_BLOCKED',reason);assert.ok(!f.events.includes('insert'));assert.ok(!f.events.includes('audit'));
 }
});

test('changed recording or changed call snapshot blocks reuse without new writes',async()=>{
 for(const [change,reason] of [[f=>f.changeCall({revision:1n}),'call_changed'],[f=>f.changeAudio({sha256:'c'.repeat(64),actual_sha256:'c'.repeat(64)}),'recording_changed']]){
  const f=fixture();await f.post();change(f);assert.equal((await f.detail()).recognition.reason,reason);await reject(()=>f.post(),409,'RECOGNITION_BLOCKED',reason);assert.equal(f.events.filter(e=>e==='insert').length,1);assert.equal(f.events.filter(e=>e==='audit').length,1);
 }
});

test('conflicting insert/serialization abort or audit failure is not acknowledged as prepared',async()=>{
 for(const opts of [{race:true},{conflict:true}]){const f=fixture(opts);await reject(()=>f.post(),409,'RECOGNITION_CONFLICT');assert.equal(f.job(),null);assert.ok(!f.events.includes('audit'));}
 const f=fixture({auditError:true});await assert.rejects(()=>f.post(),/audit abort/);assert.equal(f.job(),null);
});
