const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const ts=require('typescript');
const {Prisma}=require('@prisma/client');
require('reflect-metadata');

// Load the actual controller using the local TypeScript compiler. The store is
// synthetic, so these assertions prove call order/predicates, not DB isolation.
const prev=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>{
 const {outputText,diagnostics}=ts.transpileModule(fs.readFileSync(filename,'utf8'),{
  compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});
 assert.deepEqual(diagnostics,[]);module._compile(outputText,filename);
};
let MailController;
try{({MailController}=require('../apps/api/src/mail-controller.ts'));}
finally{if(prev)require.extensions['.ts']=prev;else delete require.extensions['.ts'];}

const manager={actor:{id:2n,role:'manager',name:'Synthetic user'},digest:'synthetic',headers:{}};
const admin={...manager,actor:{id:1n,role:'admin',name:'Synthetic admin'}};
const initial={revision:'0',subject:'Reply',body:'Draft not sent'};
const revised={revision:'1',subject:'Reply',body:'Corrected local draft'};
const rejects=(op,status,code)=>assert.rejects(op,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const match=(row,where)=>Object.entries(where).every(([k,v])=>v&&typeof v==='object'&&'in' in v?v.in.includes(row[k]):row[k]===v);
function fixture({actor=manager,revoked=false,downgraded=false,foreignTask=false,race=false,sqlConflict=null,existing=null}={}){
 const messages=[{id:1n,client_id:10n,owner_id:2n,mailbox_alias:'DEMO-BOX',thread_id:'DEMO-THREAD',sender_alias:'DEMO-SENDER',subject:'Synthetic inbound',body:'Synthetic text',received_at:new Date('2026-12-01T10:00:00Z'),task_id:1n},
  {id:2n,client_id:11n,owner_id:3n,mailbox_alias:'DEMO-BOX',thread_id:'DEMO-THREAD',sender_alias:'DEMO-OTHER',subject:'Foreign',body:'Foreign',received_at:new Date('2026-12-01T11:00:00Z'),task_id:2n}];
 const tasks=[{id:1n,owner_id:foreignTask?3n:2n,status:'Synthetic task state',due:'2099-12-31'},{id:2n,owner_id:3n,status:'Foreign state',due:'2099-01-01'}];
 const calls=[];let draft=existing;
 const failure=()=>{if(sqlConflict)throw new Prisma.PrismaClientKnownRequestError('Synthetic database abort',{code:sqlConflict,clientVersion:'synthetic'});};
 const tx={
  $queryRaw:async(sql,...values)=>{const s=Prisma.sql(sql,...values).sql;if(/FROM pilot_sessions .*FOR SHARE/s.test(s)){calls.push(['auth']);return revoked?[]:[{digest:values[0]}];}if(/FROM pilot_auth_factors/.test(s))return[{}];if(/FROM saures_pilot.pilot_mail_send_preparations/.test(s))return[];assert.match(s,/FROM (pilot_credentials|users) .*FOR UPDATE/s);return[];},
  pilotSession:{findUnique:async()=>({user_id:actor.actor.id,expires_at:new Date('2099-01-01')})},
  user:{findUnique:async()=>({...actor.actor,role:downgraded?'viewer':actor.actor.role,active:1n})},
  mailMessage:{findUnique:async({where})=>{calls.push(['message',where]);return messages.find(r=>match(r,where))??null;},
   findMany:async({where})=>{calls.push(['messages',where]);return messages.filter(r=>match(r,where));}},
  mailDraft:{findUnique:async({where})=>{calls.push(['draft',where]);return draft&&match(draft,where)?draft:null;},
   findUniqueOrThrow:async({where})=>{assert.ok(draft&&match(draft,where));return draft;},
   create:async({data})=>{calls.push(['create',data]);failure();draft={...data};return draft;},
   update:async({data})=>{calls.push(['unsafeUpdate',data]);failure();draft={...draft,...data};return draft;},
   updateMany:async({where,data})=>{calls.push(['cas',where,data]);failure();if(race||!draft||!match(draft,where))return{count:0};draft={...draft,...data};return{count:1};}},
  task:{findMany:async({where})=>{calls.push(['taskList',where]);return tasks.filter(t=>match(t,where));},
   findUnique:async({where})=>{calls.push(['taskUnscoped',where]);return tasks.find(t=>match(t,where))??null;},
   findFirst:async({where})=>{calls.push(['taskScoped',where]);return tasks.find(t=>match(t,where))??null;}},
  pilotAudit:{create:async({data})=>{calls.push(['audit',data]);}},
 };
 const api=new MailController({...tx,$transaction:async(fn,options)=>{assert.ok(['Serializable','RepeatableRead'].includes(options.isolationLevel));return fn(tx);}});
 return {save:(body,id='1')=>api.draft(actor,id,body),list:()=>api.list(actor),detail:(id='1')=>api.detail(actor,id),calls,row:()=>draft};
}
const stored={message_id:1n,revision:1n,subject:initial.subject,body:initial.body,actor_id:2n,updated_at:new Date('2026-12-01T12:00:00Z')};

test('draft write authorizes and scopes before body parsing; revoked or downgraded cannot save',async()=>{
 const f=fixture();
 for(const target of ['2','999'])for(const payload of [initial,null,{revision:'bad'}])await rejects(()=>f.save(payload,target),404);
 assert.ok(!f.calls.some(c=>['draft','create','unsafeUpdate','cas','audit'].includes(c[0])));
 assert.deepEqual(f.calls.map(c=>c[0]),Array.from({length:6},()=>['auth','message']).flat());
 for(const opts of [{revoked:true},{downgraded:true}]){
  const g=fixture(opts);await rejects(()=>g.save(initial),opts.revoked?401:403);assert.deepEqual(g.calls.map(c=>c[0]),['auth']);
 }
 const viewer=fixture({actor:{...manager,actor:{...manager.actor,role:'viewer'}}});
 await rejects(()=>viewer.save(initial),403);assert.equal(viewer.calls.length,0);
 await rejects(()=>f.save({...initial,send:true}),400);
 assert.ok(!f.calls.some(c=>['create','cas','audit'].includes(c[0])));
});
test('create, identical retry, stable stale conflict and CAS update with exactly two audits',async()=>{
 const f=fixture();
 const created=await f.save(initial);assert.equal(created.revision,'1');
 assert.deepEqual(await f.save(initial),created);
 await rejects(()=>f.save({...initial,body:'Stale overwrite'}),409,'MAIL_DRAFT_CONFLICT');
 const saved=await f.save(revised);assert.equal(saved.revision,'2');assert.equal(saved.body,revised.body);
 assert.deepEqual(await f.save(revised),saved);
 assert.deepEqual(f.calls.find(c=>c[0]==='cas')[1],{message_id:1n,revision:1n});
 assert.equal(f.calls.filter(c=>c[0]==='create').length,1);assert.equal(f.calls.filter(c=>c[0]==='cas').length,1);
 assert.deepEqual(f.calls.filter(c=>c[0]==='audit'),Array(2).fill(['audit',{actor_id:2n,action:'mail.draft',entity_id:1n}]));
 assert.ok(!f.calls.some(c=>c[0]==='unsafeUpdate'));
});
test('lost CAS and DB create/serialization collision return stable conflict without audit',async()=>{
 for(const opts of [{existing:stored,race:true},{existing:stored,sqlConflict:'P2034'},{sqlConflict:'P2002'}]){
  const f=fixture(opts);await rejects(()=>f.save(opts.existing?revised:initial),409,'MAIL_DRAFT_CONFLICT');
  assert.equal(f.row(),opts.existing??null);assert.ok(!f.calls.some(c=>c[0]==='audit'));
 }
});
test('related task metadata respects task scope even if historic message still points at foreign task',async()=>{
 const f=fixture({foreignTask:true});
 const rows=await f.list(),detail=await f.detail();assert.equal(rows.length,1);assert.equal(rows[0].task_id,'1');
 assert.equal(rows[0].task_status,null);assert.equal(detail.task,null);assert.equal(detail.message.task_id,'1');
 assert.deepEqual(detail.thread.map(x=>x.id),['1']);
 assert.deepEqual(f.calls.find(c=>c[0]==='taskList')[1],{id:{in:[1n]},owner_id:2n});
 assert.deepEqual(f.calls.find(c=>c[0]==='taskScoped')[1],{id:1n,owner_id:2n});
 await rejects(()=>f.detail('2'),404);
 const own=fixture();assert.equal((await own.list())[0].task_status,'Synthetic task state');assert.equal((await own.detail()).task.id,'1');
 const all=fixture({actor:admin,foreignTask:true});assert.equal((await all.detail()).task.id,'1');
});
