const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const ts = require('typescript');
const {pipelineQuery,history,stage}=require('./pipeline-legacy-fixture.cjs');
require('reflect-metadata');

// Invoke the real controller and write-actor check with a synthetic store;
// no server, PostgreSQL, or actual account credentials are used.
const previous = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => {
  const { outputText, diagnostics } = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
      experimentalDecorators: true, emitDecoratorMetadata: true, esModuleInterop: true },
    reportDiagnostics: true,
  });
  assert.deepEqual(diagnostics, []);
  module._compile(outputText, filename);
};
let SalesController, leadInput, leadEditInput;
try {
  ({ SalesController } = require('../apps/api/src/sales.ts'));
  ({ leadInput,leadEditInput } = require('../packages/core/index.ts'));
} finally {
  if (previous) require.extensions['.ts'] = previous;
  else delete require.extensions['.ts'];
}

const req = (id, role) => ({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:`synthetic-${id}`,headers:{}});
const manager = req(2,'manager'), viewer=req(2,'viewer'), admin=req(9,'admin');
const edited = {title:' Corrected lead ',pipeline:'ЖКХ',source:' Updated source ',need:' corrected need '};
const valid = {title:'Corrected lead',pipeline:'ЖКХ',source:'Updated source',need:'corrected need'};
const row = (id,status,owner_id=2n)=>({id:BigInt(id),client_id:101n,owner_id,title:'Original lead',
  pipeline:'B2B',source:'Synthetic',need:'Original need',status,reason:'Original reason',created:'2001-01-01',updated:'2001-01-01'});

function fixture(request=manager,{race=false,revoked=false,downgraded=false}={}) {
  const rows = new Map([row(1,'Новый'),row(2,'Квалифицирован'),row(3,'Конвертирован'),row(4,'Отклонён'),row(5,'Новый',3n)].map(r=>[r.id,r]));
  const calls = [];
  const snapshot=r=>r?{title:r.title,pipeline:r.pipeline,source:r.source,need:r.need,status:r.status,reason:r.reason,client_id:String(r.client_id),owner_id:String(r.owner_id)}:{};
  function find(where) {
    const r=rows.get(where.id);
    return r && Object.entries(where).every(([k,v])=>r[k]===v)?r:null;
  }
  const tx = {
    $queryRaw:async(sql,...args)=>{
      const result=pipelineQuery(sql,args,(_e,i)=>rows.get(i));if(result!==undefined)return result;const value=args[0];
      const statement=sql.join('?');
      if(/FROM pilot_sessions .*FOR SHARE/s.test(statement)) return revoked?[]:[{digest:value}];
      if(/FROM pilot_auth_factors/.test(statement)) return [{}]; // synthetic admin-factor existence
      assert.match(statement,/FROM (pilot_credentials|users) .*FOR UPDATE/s);
      return [];
    },$executeRaw:history,
    pilotSession:{findUnique:async()=>({user_id:request.actor.id,expires_at:new Date('2099-01-01')})},
    user:{findUnique:async()=>({...request.actor,role:downgraded?'viewer':request.actor.role,active:1n})},
    lead:{
      findFirst:async({where})=>{calls.push(['find',where]);return find(where);},
      updateMany:async({where,data})=>{
        calls.push(['update',where,data]);
        // A concurrent state change is represented by a failed conditional write.
        const old=find(where);
        if(race||!old)return{count:0};
        rows.set(old.id,{...old,...data});return{count:1};
      },
      findUniqueOrThrow:async({where})=>{assert.ok(rows.has(where.id));return rows.get(where.id);},
    },
    pilotAudit:{create:async({data})=>{calls.push(['audit',data]);}},
  };
  const api = new SalesController({$transaction:async(operation,options)=>{
    assert.equal(options.isolationLevel,'Serializable');return operation(tx);
  }});
  return {edit:(id,body=edited)=>api.editLead(request,id,{expected:snapshot(rows.get(/^\d+$/.test(id)?BigInt(id):0n)),data:body}),calls,rows};
}
const rejects = (op,code)=>assert.rejects(op,e=>e.getStatus?.()===code);

test('lead edit corrects existing fields of both open statuses, preserves relation/state/history and audits once',async()=>{
  const {edit,calls,rows}=fixture();
  for(const id of ['1','2']) {
    const before=rows.get(BigInt(id));
    const result=await edit(id);
    assert.deepEqual({...result,updated:before.updated},{...before,...valid,id,client_id:'101',owner_id:'2',pipeline_stage_id:String(stage('lead',valid.pipeline,before.status).id)});
    assert.notEqual(result.updated,before.updated);
    const update=calls.find(c=>c[0]==='update'&&c[1].id===BigInt(id));
    assert.deepEqual(update[1],{id:BigInt(id),owner_id:2n,client_id:101n,title:before.title,pipeline:before.pipeline,source:before.source,need:before.need,status:before.status,reason:before.reason});
    assert.deepEqual({...update[2],updated:'now'},{...valid,updated:'now'});
  }
  assert.deepEqual(calls.filter(c=>c[0]==='audit'),[
    ['audit',{actor_id:2n,action:'lead.update',entity_id:1n}],['audit',{actor_id:2n,action:'lead.update',entity_id:2n}],
  ]);
});

test('hidden/missing lead is uniformly 404 before payload validation, closed immutable, viewer denied and admin scoped access retained',async()=>{
  const f=fixture();
  const errors=[];
  for(const id of ['5','999'])for(const body of [edited,{client_id:'999'}]){
    await assert.rejects(()=>f.edit(id,body),e=>{errors.push(e.getResponse());return e.getStatus()===404;});
  }
  assert.ok(errors.every(e=>JSON.stringify(e)===JSON.stringify(errors[0])));
  await rejects(()=>f.edit('3'),409);await rejects(()=>f.edit('4'),409);
  assert.ok(f.calls.every(c=>c[0]==='find'));
  const v=fixture(viewer);await rejects(()=>v.edit('1'),403);assert.equal(v.calls.length,0);
  const a=fixture(admin);assert.equal((await a.edit('5')).owner_id,'3');
  assert.deepEqual(a.calls.find(c=>c[0]==='update')[1],{id:5n,owner_id:3n,client_id:101n,title:'Original lead',pipeline:'B2B',source:'Synthetic',need:'Original need',reason:'Original reason',status:'Новый'});
  assert.deepEqual(a.calls.find(c=>c[0]==='audit')[1],{actor_id:9n,action:'lead.update',entity_id:5n});
});

test('invalid input or attempted client/owner/state/history rewrite never changes lead',async()=>{
  const {edit,calls,rows}=fixture();
  const before=rows.get(1n);
  const invalid=[null,[],{}, {...edited,title:''},{...edited,title:'x'.repeat(251)},
    {...edited,pipeline:'Other'}, {...edited,source:''},{...edited,source:'x'.repeat(101)},
    {...edited,need:'x'.repeat(5001)}, {...edited,need:null}];
  for(const key of ['client_id','owner_id','status','reason','created','updated','id'])invalid.push({...edited,[key]:'bad'});
  for(const body of invalid)await rejects(()=>edit('1',body),400);
  assert.deepEqual(rows.get(1n),before);
  assert.ok(calls.every(c=>c[0]==='find'));
  await rejects(()=>edit('not-an-id'),400);
  assert.equal((await edit('1',{...edited,need:''})).need,'');
});

test('write actor recheck and conditional update fail closed before audit when session/status changes',async()=>{
  for(const options of [{revoked:true},{downgraded:true}]) {
    const f=fixture(manager,options); await rejects(()=>f.edit('1'),options.revoked?401:403);
    assert.equal(f.calls.length,0);
  }
  const f=fixture(manager,{race:true});await rejects(()=>f.edit('1'),409);
  assert.equal(f.calls.filter(c=>c[0]==='update').length,1);
  assert.equal(f.calls.filter(c=>c[0]==='audit').length,0);
});

test('create and edit share exactly the same existing lead field validation',()=>{
  assert.deepEqual(leadEditInput(edited),valid);
  assert.deepEqual(leadInput({...edited,client_id:'101'}),{client_id:101n,...valid});
  assert.throws(()=>leadEditInput({...edited,client_id:'101'}));
});
