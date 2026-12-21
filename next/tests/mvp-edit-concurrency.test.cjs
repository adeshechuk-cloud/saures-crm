const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const {pipelineQuery,history}=require('./pipeline-legacy-fixture.cjs');
const { Prisma } = require('@prisma/client');
require('reflect-metadata');

// Test actual decorated controller and write-actor check with a synthetic
// store. Only the test loader removes server startup; no PostgreSQL involved.
const entry=path.resolve(__dirname,'../apps/api/src/main.ts');
const previous=require.extensions['.ts'];
require.extensions['.ts']=(module,filename)=>{
  let source=fs.readFileSync(filename,'utf8');
  if(filename===entry){
    const ast=ts.createSourceFile(filename,source,ts.ScriptTarget.ES2022,true), last=ast.statements.at(-1);
    assert.ok(ts.isExpressionStatement(last));assert.match(last.getText(ast),/^main\(\)\.catch\(/);
    source=source.slice(0,last.getStart(ast))+source.slice(last.end)+'\nexport { Pilot };\n';
  }
  const {outputText,diagnostics}=ts.transpileModule(source,{compilerOptions:{target:ts.ScriptTarget.ES2022,
    module:ts.ModuleKind.CommonJS,experimentalDecorators:true,emitDecoratorMetadata:true,esModuleInterop:true},reportDiagnostics:true});
  assert.deepEqual(diagnostics,[]);module._compile(outputText,filename);
};

let Pilot,SalesController,core;
try {({Pilot}=require(entry));({SalesController}=require('../apps/api/src/sales.ts'));core=require('../packages/core/index.ts');}
finally {if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];}

const request={actor:{id:2n,role:'manager',name:'Synthetic user'},digest:'synthetic',headers:{}};
const admin={...request,actor:{...request.actor,id:9n,role:'admin'}};
const states={
 client:{name:' Client ',kind:'\u0418\u041f',city:' Demo ',status:core.clientStatus[0],owner_id:'2'},
 task:{title:' Task ',client_id:'101',due:'2099-12-31',status:core.taskStatus[0],owner_id:'2'},
 lead:{title:' Lead ',pipeline:'B2B',source:' Source ',need:' Need ',status:'\u041d\u043e\u0432\u044b\u0439',reason:'',client_id:'101',owner_id:'2'},
 deal:{title:' Deal ',pipeline:'B2B',need:' Need ',stage:core.stages[0],amount:'1000',probability:'20',next_action:'Call',next_due:'2099-12-31',reason:'',client_id:'101',owner_id:'2',lead_id:null},
};
const keys={
 client:['name','kind','city','status'],task:['title','client_id','due','status'],
 lead:['title','pipeline','source','need'],deal:['title','pipeline','need','stage','amount','probability','next_action','next_due','reason'],
};
const typed=x=>Object.fromEntries(Object.entries(x).map(([k,v])=>[k,v!==null&&(['owner_id','client_id','lead_id','amount','probability'].includes(k))?BigInt(v):v]));
const desired=(entity,x,change={})=>({...Object.fromEntries(keys[entity].map(k=>[k,x[k]])),...change});
const titleKey=entity=>entity==='client'?'name':'title';
const body=(entity,x,change={})=>({expected:x,data:desired(entity,x,change)});
const conflict=entity=>entity.toUpperCase()+'_EDIT_CONFLICT';
const reject=(op,status,code)=>assert.rejects(op,e=>e.getStatus?.()===status&&(!code||e.getResponse()?.code===code));

function fixture(entity,{initial=states[entity],actor=request,race=false,sqlConflict=false,merged=false}={}){
 let row={id:1n,...typed(initial),created:'2001-01-01',updated:'2001-01-01',...(entity==='client'?{merged_into:merged?2n:null}:{})};
 const calls=[];
 const find=where=>Object.entries(where).every(([k,v])=>row[k]===v)?row:null;
 const model={findFirst:async({where})=>{calls.push(['find',where]);return find(where);},
  updateMany:async({where,data})=>{calls.push(['update',where,data]);
   if(sqlConflict)throw new Prisma.PrismaClientKnownRequestError('Synthetic abort',{code:'P2034',clientVersion:'synthetic'});
   if(race||!find(where))return{count:0};
   row={...row,...data};return{count:1};},
  findUnique:async({where})=>find(where),findUniqueOrThrow:async({where})=>{assert.ok(find(where));return row;}};
 const tx={
  $queryRaw:async(sql,...args)=>{const result=pipelineQuery(sql,args,(e,i)=>e===entity&&i===row.id?row:null);if(result!==undefined)return result;const s=sql.join('?');if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return[{digest:args[0]}];if(/FROM pilot_auth_factors/.test(s))return[{}];assert.match(s,/FROM (pilot_credentials|users) .*FOR UPDATE/s);return[];},$executeRaw:history,
  pilotSession:{findUnique:async()=>({user_id:actor.actor.id,expires_at:new Date('2099-01-01')})},user:{findUnique:async()=>({...actor.actor,active:1n})},
  client:{findFirst:async({where})=>{calls.push(['linkedClient',where]);return{id:101n};}},clientRequisite:{findUnique:async()=>null},
  task:{findFirst:async()=>null,create:async({data})=>{calls.push(['nextTask',data]);return{id:12n};}},
  dealTask:{findMany:async()=>[],create:async({data})=>{calls.push(['linkTask',data]);}},
  pilotAudit:{create:async({data})=>{calls.push(['audit',data]);}},
  [entity]:model,
 };
 const db={$transaction:async(fn)=>fn(tx)},api=['lead','deal'].includes(entity)?new SalesController(db):new Pilot(db);
 const method='edit'+entity[0].toUpperCase()+entity.slice(1);
 return {edit:(payload,id='1')=>api[method](actor,id,payload),calls,row:()=>row};
}
for(const entity of Object.keys(states)){
 test(entity+' exact snapshot CAS, stale edits blocked before write/side effects, fresh edit succeeds',async()=>{
  const initial=states[entity],field=titleKey(entity),f=fixture(entity);
  await f.edit(body(entity,initial,{[field]:'Saved'}));
  const firstWrites=f.calls.filter(c=>c[0]==='update');
  assert.equal(firstWrites.length,1);assert.deepEqual(firstWrites[0][1],{id:1n,...typed(initial),...(entity==='client'?{merged_into:null}:{})});
  const auditCount=f.calls.filter(c=>c[0]==='audit').length,nextCount=f.calls.filter(c=>c[0]==='nextTask').length;
  await reject(()=>f.edit(body(entity,initial,{[field]:'Stale overwrite'})),409,conflict(entity));
  assert.equal(f.row()[field],'Saved');assert.equal(f.calls.filter(c=>c[0]==='update').length,1);
  assert.equal(f.calls.filter(c=>c[0]==='audit').length,auditCount);assert.equal(f.calls.filter(c=>c[0]==='nextTask').length,nextCount);
  // desired validators trim all editable values in the first save; use returned database row as the new expected.
  const refreshed=Object.fromEntries(Object.keys(initial).map(k=>[k,typeof f.row()[k]==='bigint'?String(f.row()[k]):f.row()[k]]));
  assert.equal((await f.edit(body(entity,refreshed,{[field]:'Fresh'})))[field],'Fresh');
 });
 test(entity+' legacy 428, malformed 400, foreign/missing 404, predicate/transaction loss stable 409',async()=>{
  const initial=states[entity],field=titleKey(entity),f=fixture(entity);
  await reject(()=>f.edit(desired(entity,initial)),428);
  for(const invalid of ['x\u0000','x\uD800'])await reject(()=>f.edit(body(entity,{...initial,[field]:invalid})),400);
  const {owner_id:unused,...incomplete}=initial;
  await reject(()=>f.edit(body(entity,incomplete)),400);
  await reject(()=>f.edit({expected:initial,data:{...desired(entity,initial),owner_id:'9'}}),400);
  await reject(()=>f.edit(desired(entity,initial),'999'),404);
  const foreign=fixture(entity,{initial:{...initial,owner_id:'3'}});
  await reject(()=>foreign.edit(desired(entity,initial)),404);
  assert.ok(!f.calls.some(c=>['update','audit','nextTask','linkTask'].includes(c[0])));
  for(const opts of [{race:true},{sqlConflict:true}]){
   const loss=fixture(entity,opts);await reject(()=>loss.edit(body(entity,initial)),409,conflict(entity));
   assert.ok(!loss.calls.some(c=>['audit','nextTask','linkTask'].includes(c[0])));
  }
 });
}
test('closed lead/deal distinguish stale lifecycle from current domain conflict; changed association cannot be overwritten by admin',async()=>{
 for(const entity of ['lead','deal']){
  const initial=states[entity],stateKey=entity==='lead'?'status':'stage';
  const closed={...initial,[stateKey]:entity==='lead'?'\u041e\u0442\u043a\u043b\u043e\u043d\u0451\u043d':core.stages[5]};
  const f=fixture(entity,{initial:closed});
  await reject(()=>f.edit(body(entity,initial)),409,conflict(entity));
  await assert.rejects(()=>f.edit(body(entity,closed)),e=>e.getStatus()===409&&e.getResponse()?.code!==conflict(entity));
  assert.ok(!f.calls.some(c=>c[0]==='update'||c[0]==='audit'||c[0]==='nextTask'));
 }
 for(const entity of Object.keys(states)){
  const initial=states[entity];
  const f=fixture(entity,{initial:{...initial,owner_id:'7'},actor:admin});
  await reject(()=>f.edit(body(entity,initial)),409,conflict(entity));
 }
});
