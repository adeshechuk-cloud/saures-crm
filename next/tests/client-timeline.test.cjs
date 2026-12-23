const assert=require('node:assert/strict');const {test}=require('node:test');const fs=require('node:fs');const path=require('node:path');const ts=require('typescript');const {Prisma}=require('@prisma/client');require('reflect-metadata');
const prior=require.extensions['.ts'];require.extensions['.ts']=(m,p)=>{const a=ts.transpileModule(fs.readFileSync(p,'utf8'),{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});assert.deepEqual(a.diagnostics,[]);m._compile(a.outputText,p)};
let Controller;try{({ClientTimelineController:Controller}=require('../apps/api/src/client-timeline.ts'))}finally{if(prior)require.extensions['.ts']=prior;else delete require.extensions['.ts']}
const {PATH_METADATA,METHOD_METADATA}=require('@nestjs/common/constants'),{RequestMethod}=require('@nestjs/common');
const req=(role='manager',id=2n)=>({actor:{id,role,name:'Synthetic user'},digest:'synthetic-'+id,headers:{}});
const reject=(f,status,code)=>assert.rejects(f,e=>e?.getStatus?.()===status&&(!code||e.getResponse()?.code===code));
const key='11111111-2222-4333-8444-555555555555',newBody={body:'  <script>literal & text</script>\n🙂  ',request_key:key};
const at='2026-12-22T12:34:56.123456Z';
const row=(kind,id,time=at)=>({kind,id:BigInt(id),at:time,title:kind==='comment'?'Комментарий':'Synthetic message',status:'',author:kind==='comment'?'Synthetic user':null,author_id:kind==='comment'?2n:null,body:kind==='comment'?'Text':null});
function fixture(actor=req(),opts={}){
 let state={comments:[],audits:[]};const calls=[];const tx={
 client:{findFirst:async({where,select})=>{calls.push(['client',where,select]);return opts.foreign?null:{id:10n}}},
 $queryRaw:async(strings,...args)=>{const q=Prisma.sql(strings,...args),sql=q.sql,a=q.values;calls.push(['sql',sql,a]);
  if(/FROM pilot_sessions .*FOR SHARE/s.test(sql))return opts.revoked?[]:[{digest:args[0]}];
  if(/FROM (pilot_credentials|users).*FOR UPDATE/s.test(sql))return[];if(/FROM pilot_auth_factors/.test(sql))return [{}];
  if(/FROM saures_pilot.clients WHERE id=.*FOR SHARE/s.test(sql)){assert.deepEqual(a,[10n,actor.actor.role==='admin',actor.actor.id]);return opts.foreign?[]:[{id:10n}]}
  if(/WITH args AS/.test(sql))return opts.events??[row('telegram',7),row('mail',7),row('call',7)];
  if(/WHERE c.client_id=.*c.author_id=.*c.request_key=/s.test(sql)){assert.deepEqual(a.slice(0,2),[10n,actor.actor.id]);return state.comments.filter(c=>c.request_key===a[2]);}
  if(/INSERT INTO saures_pilot.pilot_client_timeline_comments/.test(sql)){
   if(opts.collision)throw new Prisma.PrismaClientKnownRequestError('collision',{code:'P2010',clientVersion:'synthetic',meta:{code:'23505'}});
   assert.match(sql,/\(client_id,author_id,body,request_key\)/);assert.doesNotMatch(sql,/INSERT INTO .*\(id,/);const c={...row('comment',state.comments.length+100),author_id:a[1],author:actor.actor.name,body:a[2],request_key:a[3]};state.comments.push(c);return[c];
  }
  assert.fail('Unexpected SQL '+sql);
 },pilotSession:{findUnique:async()=>({user_id:actor.actor.id,expires_at:new Date('2099-01-01')})},user:{findUnique:async()=>({...actor.actor,active:1n,role:opts.downgraded?'viewer':actor.actor.role})},pilotAudit:{create:async({data})=>{if(opts.auditError)throw Error('Synthetic audit abort');state.audits.push(data)}}};
 const db={$transaction:async(fn,options)=>{calls.push(['tx',options.isolationLevel]);const before=structuredClone(state);try{return await fn(tx)}catch(e){state=before;throw e}}};return {ctl:new Controller(db),calls,state:()=>state};
}

test('timeline routes registered, migration is separate fresh guarded transaction with append-only immutable records',()=>{
 assert.equal(Reflect.getMetadata(PATH_METADATA,Controller),'api/pilot/clients/:clientId/timeline');assert.equal(Reflect.getMetadata(METHOD_METADATA,Controller.prototype.list),RequestMethod.GET);assert.equal(Reflect.getMetadata(METHOD_METADATA,Controller.prototype.create),RequestMethod.POST);
 const sql=fs.readFileSync(path.resolve(__dirname,'../migration/updates/019_client_timeline_comments.sql'),'utf8');const bare=fs.readFileSync(path.resolve(__dirname,'../migration/schema.sql'),'utf8');
 assert.match(sql,/BEGIN;[\s\S]*COMMIT;\s*$/);assert.match(sql,/current_setting\('saures.local_demo_schema_token', true\)/);assert.match(sql,/key='owned-local-demo:'\|\|token/);assert.match(sql,/auth_restore_ready\(\)/);assert.match(sql,/pg_is_in_recovery\(\)/);assert.match(sql,/current_user <> 'saures_demo'/);assert.match(sql,/EXISTS \(SELECT 1 FROM saures_pilot.users\)/);assert.match(sql,/GENERATED ALWAYS AS IDENTITY/);assert.match(sql,/UNIQUE\(client_id,author_id,request_key\)/);assert.match(sql,/body text NOT NULL[\s\S]*octet_length\(body\)<=16384/);assert.match(sql,/BEFORE UPDATE OR DELETE/);assert.match(sql,/BEFORE TRUNCATE/);assert.match(sql,/REFERENCES saures_pilot.clients\(id\) ON DELETE RESTRICT/);assert.match(sql,/REFERENCES saures_pilot.users\(id\) ON DELETE RESTRICT/);assert.match(sql,/REVOKE ALL ON TABLE .* FROM PUBLIC/);assert.doesNotMatch(bare,/pilot_client_timeline_comments/);
});
test('merged timeline query scopes each provider and uses global deterministic keyset, preserving timestamp microseconds',async()=>{
 const f=fixture();const p=await f.ctl.list(req(),'10','2');assert.equal(p.rows.length,2);assert.equal(p.rows[1].at,at);assert.equal(p.rows[1].id,'7');assert.ok(p.next_cursor);assert.equal(p.rows[0].kind,'telegram');assert.ok(!('body'in p.rows[0]));
 const marker=JSON.parse(Buffer.from(p.next_cursor,'base64url').toString('utf8'));assert.deepEqual(marker,[1,'10',at,'mail','7']);const q=f.calls.find(c=>c[0]==='sql');assert.deepEqual(q[2],[10n,false,2n,null,null,null,3]);assert.equal(f.calls[0][1],'RepeatableRead');assert.deepEqual(f.calls[1],['client',{id:10n,merged_into:null,owner_id:2n},{id:true}]);
 assert.equal((q[1].match(/a\.all_staff OR .*owner_id=a\.actor_id/g)||[]).length,3);assert.match(q[1],/pg_input_is_valid\(c.occurred,'timestamptz'\)/);assert.match(q[1],/CASE WHEN c.occurred/);assert.match(q[1],/e\.occurred_at,e\.kind COLLATE "C",e\.id\)<\(a\.after_at,a\.after_kind COLLATE "C",a\.after_id/);assert.match(q[1],/ORDER BY e\.occurred_at DESC,e\.kind COLLATE "C" DESC,e\.id DESC LIMIT \?/);assert.doesNotMatch(q[1],/interactions|LIMIT 50/);
 const next=fixture(req(),{events:[row('call',7)]});const last=await next.ctl.list(req(),'10','2',p.next_cursor);assert.equal(last.next_cursor,null);assert.deepEqual(next.calls.find(c=>c[0]==='sql')[2],[10n,false,2n,at,'mail',7n,3]);
 const admin=fixture(req('admin',9n));await admin.ctl.list(req('admin',9n),'10','1');assert.deepEqual(admin.calls[1][1],{id:10n,merged_into:null});assert.equal(admin.calls.find(c=>c[0]==='sql')[2][1],true);
});
test('malformed, cross-client, forged timestamp/source/id or noncanonical cursor rejected; foreign/observer before query',async()=>{
 const f=fixture(),enc=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
 for(const c of ['',null,[],enc([1,'11',at,'call','7']),enc([2,'10',at,'call','7']),enc([1,'10','2026-02-31T12:00:00.123456Z','call','7']),enc([1,'10',at,'fake','7']),enc([1,'10',at,'call','01']),enc([1,'10',at,'call','9223372036854775808']),enc([1,'10','2026-12-22T12:34:56.123Z','call','7']),enc([1,'10',at,'call','7'])+'='])await reject(()=>f.ctl.list(req(),'10','2',c),400);
 for(const limit of ['0','51','01','1.0',[],null])await reject(()=>f.ctl.list(req(),'10',limit),400);
 for(const id of ['0','01','9223372036854775808',undefined])await reject(()=>f.ctl.list(req(),id),400);
 await reject(()=>f.ctl.list(req('viewer'),'bad','bad','bad'),403);assert.deepEqual(f.calls,[]);
 const foreign=fixture(req(),{foreign:true});await reject(()=>foreign.ctl.list(req(),'10'),404);assert.deepEqual(foreign.calls.map(c=>c[0]),['tx','client']);
});
test('append uses server actor/time/ID, trims exact request, returns same existing row on retry, audit once; divergent request 409',async()=>{
 const f=fixture();const result=await f.ctl.create(req(),'10',newBody);assert.equal(result.kind,'comment');assert.equal(result.author_id,'2');assert.equal(result.id,'100');assert.equal(result.at,at);assert.equal(result.body,newBody.body.trim());assert.deepEqual(f.state().audits,[{actor_id:2n,action:'client.timeline.comment.create',entity_id:100n}]);assert.equal(f.calls[0][1],'Serializable');
 assert.deepEqual(await f.ctl.create(req(),'10',{...newBody,body:newBody.body.trim()}),result);assert.equal(f.state().comments.length,1);assert.equal(f.state().audits.length,1);const before=structuredClone(f.state());await reject(()=>f.ctl.create(req(),'10',{...newBody,body:'Changed'}),409,'TIMELINE_COMMENT_CONFLICT');assert.deepEqual(f.state(),before);
 const body2={body:'New comment',request_key:'11111111-2222-4333-8444-555555555556'};const second=await f.ctl.create(req(),'10',body2);assert.equal(second.id,'101');assert.equal(f.state().comments.length,2);assert.equal(f.state().audits.length,2);
});
test('invalid shape/author injection blocked, observer denied, foreign or revoked actor cannot write, audit/unique failure rolls back',async()=>{
 const f=fixture();for(const p of [{...newBody,author_id:'9'},{...newBody,at},null,[],{body:'   ',request_key:key},{body:'a'.repeat(4097),request_key:key},{body:'a\0',request_key:key},{body:'\uD800',request_key:key},{...newBody,request_key:'no'},{...newBody,request_key:key.toUpperCase().replace('4','A')}])await reject(()=>f.ctl.create(req(),'10',p),400);await reject(()=>f.ctl.create(req('viewer'),'10',newBody),403);assert.deepEqual(f.calls,[]);
 for(const [opts,status] of [[{foreign:true},404],[{revoked:true},401],[{downgraded:true},403],[{collision:true},409]]){const g=fixture(req(),opts);await reject(()=>g.ctl.create(req(),'10',newBody),status);assert.deepEqual(g.state(),{comments:[],audits:[]})}
 const g=fixture(req(),{auditError:true});await assert.rejects(()=>g.ctl.create(req(),'10',newBody),/audit abort/);assert.deepEqual(g.state(),{comments:[],audits:[]});
});
