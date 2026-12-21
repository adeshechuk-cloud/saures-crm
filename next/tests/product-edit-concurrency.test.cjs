const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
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
let Pilot;
try {({Pilot}=require(entry));} finally {if(previous)require.extensions['.ts']=previous;else delete require.extensions['.ts'];}

const request=(id,role)=>({actor:{id:BigInt(id),role,name:'Synthetic user'},digest:`synthetic-${id}`,headers:{}});
const admin=request(9,'admin');
const initial={sku:'SYNTHETIC',name:'Synthetic item',category:'Demo',retail:'10000',dealer:'9000',stock:'8',active:'1'};
const typed=x=>({...x,retail:BigInt(x.retail),dealer:BigInt(x.dealer),stock:BigInt(x.stock),active:BigInt(x.active)});
const changed={...initial,retail:'20000'};
const body=(expected=initial,data=changed)=>({expected,data});
const rejects=(op,code,reason)=>assert.rejects(op,e=>e.getStatus?.()===code&&(!reason||e.getResponse()?.code===reason));

function fixture({actor=admin,stored=initial,race=false,sqlConflict=false,duplicate=false,revoked=false,archived=false}={}){
  let row={id:1n,...typed(stored),description:'Preserve',created:'2001-01-01',updated:'2001-01-01'};
  const calls=[];
  const tx={
    $queryRaw:async(sql,value)=>{const s=sql.join('?');
      if(/FROM pilot_sessions .*FOR SHARE/s.test(s))return revoked?[]:[{digest:value}];
      if(/FROM pilot_auth_factors/.test(s))return[{}];
      if(/FROM saures_pilot.pilot_catalog_product_promotion_archives/.test(s))return archived?[{promotion_id:1n}]:[];
      assert.match(s,/FROM (pilot_credentials|users) .*FOR UPDATE/s);return[];},
    pilotSession:{findUnique:async()=>({user_id:actor.actor.id,expires_at:new Date('2099-01-01')})},
    user:{findUnique:async()=>({...actor.actor,active:1n})},
    product:{findUnique:async({where})=>{calls.push(['find',where]);return row.id===where.id?row:null;},
      updateMany:async({where,data})=>{
        calls.push(['update',where,data]);
        if(sqlConflict||duplicate)throw new Prisma.PrismaClientKnownRequestError('Synthetic database conflict',
          {code:sqlConflict?'P2034':'P2002',clientVersion:'synthetic'});
        if(race||Object.entries(where).some(([key,val])=>row[key]!==val))return{count:0};
        row={...row,...data};return{count:1};
      },create:async({data})=>{calls.push(['create',data]);return {id:2n,...data};}},
    pilotAudit:{create:async({data})=>{calls.push(['audit',data]);}},
  };
  const api=new Pilot({$transaction:async(operation,options)=>{calls.push(['tx',options]);return operation(tx);}});
  return {edit:(payload,id='1')=>api.editProduct(actor,id,payload),create:payload=>api.createProduct(actor,payload),
    calls,row:()=>row};
}
test('archived synthetic promotion cannot be reactivated or edited through generic product patch',async()=>{
  const stored={...initial,active:'0'},f=fixture({stored,archived:true});
  await rejects(()=>f.edit(body(stored,{...stored,active:'1'})),409,'CATALOG_PRODUCT_ARCHIVE_CONFLICT');
  await rejects(()=>f.edit(body(stored,{...stored,retail:'4'})),409,'CATALOG_PRODUCT_ARCHIVE_CONFLICT');
  assert.equal(f.row().active,0n);
  assert.equal(f.calls.some(c=>['update','audit'].includes(c[0])),false);
  const legacy=fixture({stored});
  assert.equal((await legacy.edit(body(stored,{...stored,active:'1'}))).active,'1');
});

test('one saved snapshot prevents another stale full-row price/stock edit even when timestamp is unchanged',async()=>{
  const f=fixture();
  const first=await f.edit(body());
  assert.equal(first.retail,'20000');assert.equal(first.updated,'2001-01-01');
  await rejects(()=>f.edit(body(initial,{...initial,stock:'99'})),409,'PRODUCT_EDIT_CONFLICT');
  assert.equal(f.row().retail,20000n);assert.equal(f.row().stock,8n);
  assert.deepEqual(f.calls.filter(c=>c[0]==='audit'),[['audit',{actor_id:9n,action:'product.update',entity_id:1n}]]);
  const writes=f.calls.filter(c=>c[0]==='update');
  assert.deepEqual(writes[0][1],{id:1n,...typed(initial)});
  assert.deepEqual(writes[0][2],typed(changed));
  assert.ok(f.calls.filter(c=>c[0]==='tx').every(c=>c[1]===undefined)); // existing READ COMMITTED/default transaction
  assert.equal((await f.edit(body(changed,{...changed,stock:'99'}))).stock,'99');
  assert.equal(f.row().retail,20000n);assert.equal(f.row().description,'Preserve');
});

test('expected text is exact, not trimmed; desired fields use normal validation and immutable data remains',async()=>{
  const stored={...initial,name:' Synthetic item ',category:' Demo '};
  const f=fixture({stored});
  await rejects(()=>f.edit(body(initial,changed)),409,'PRODUCT_EDIT_CONFLICT');
  const result=await f.edit(body(stored,{...changed,name:' Updated item '}));
  assert.equal(result.name,'Updated item');assert.equal(result.description,'Preserve');
  assert.equal(result.created,'2001-01-01');
});

test('expected text admits exact valid Unicode but rejects NUL and unpaired surrogates before update',async()=>{
  const stored={...initial,sku:' SKU \u{1F680} ',name:' \u0422\u043E\u0432\u0430\u0440 \u{1F600} ',category:'\tDemo\t'};
  const f=fixture({stored});
  for(const field of ['sku','name','category']){
    for(const invalid of ['a\0b','\uD800x','x\uDC00','\uDC00\uD800']){
      await rejects(()=>f.edit(body({...stored,[field]:invalid},changed)),400);
    }
  }
  assert.equal(f.calls.some(c=>c[0]==='update'||c[0]==='audit'),false);
  assert.equal((await f.edit(body(stored,changed))).retail,'20000');
  assert.deepEqual(f.calls.find(c=>c[0]==='update')[1],{id:1n,...typed(stored)});
});

test('missing snapshot, malformed snapshot/data, unknown product and non-admin writes do not mutate',async()=>{
  const f=fixture();
  await rejects(()=>f.edit(initial),428);
  await rejects(()=>f.edit({data:changed}),428);
  const bad=[null,[],{expected:initial},body({...initial,stock:8},changed),body({...initial,active:'2'},changed),
    body({...initial,name:null},changed),body({...initial,id:'1'},changed),body(initial,{...changed,id:'1'}),
    body(initial,{...changed,retail:'-1'}),body(initial,{...changed,sku:''})];
  for(const payload of bad)await rejects(()=>f.edit(payload),400);
  await rejects(()=>f.edit(body(),'999'),404);
  for(const role of ['manager','viewer']){
    const blocked=fixture({actor:request(2,role)});await rejects(()=>blocked.edit(body()),403);assert.equal(blocked.calls.length,0);
  }
  const revoked=fixture({revoked:true});await rejects(()=>revoked.edit(body()),401);
  assert.equal(revoked.calls.some(c=>c[0]==='find'||c[0]==='update'||c[0]==='audit'),false);
  assert.equal(f.calls.some(c=>c[0]==='update'||c[0]==='audit'),false);
});

test('conditional-update loss and serialization abort have stable conflict code without audit; unique SKU conflict remains distinct',async()=>{
  for(const opts of [{race:true},{sqlConflict:true}]){
    const f=fixture(opts);await rejects(()=>f.edit(body()),409,'PRODUCT_EDIT_CONFLICT');
    assert.equal(f.calls.some(c=>c[0]==='audit'),false);assert.equal(f.row().retail,10000n);
  }
  const duplicate=fixture({duplicate:true});
  await assert.rejects(()=>duplicate.edit(body()),e=>e.getStatus()===409&&e.getResponse()?.code!=='PRODUCT_EDIT_CONFLICT');
  assert.equal(duplicate.calls.some(c=>c[0]==='audit'),false);
});

test('product creation keeps the existing flat payload and required dealer field',async()=>{
  const f=fixture(), created=await f.create(initial);
  assert.equal(created.id,'2');assert.equal(created.dealer,'9000');
  await rejects(()=>f.create(body()),400);
  const {dealer:unused,...withoutDealer}=initial;await rejects(()=>f.create(withoutDealer),400);
});
