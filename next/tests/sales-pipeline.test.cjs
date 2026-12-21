const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const ts = require('typescript');
require('reflect-metadata');

// Invoke the real controller without PostgreSQL or Nest startup. The fake
// store applies its where/order/page arguments; raw SQL is inspected as bound.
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
let SalesController;
try { ({ SalesController } = require('../apps/api/src/sales.ts')); }
finally {
  if (previous) require.extensions['.ts'] = previous;
  else delete require.extensions['.ts'];
}

const manager = { actor: { id: 2n, role: 'manager', name: 'Synthetic manager' } };
const viewer = { actor: { id: 2n, role: 'viewer', name: 'Synthetic viewer' } };
const admin = { actor: { id: 9n, role: 'admin', name: 'Synthetic admin' } };
const ids = rows => rows.map(row=>row.id);
const data = (id, pipeline, owner_id=2n) => ({ id: BigInt(id), pipeline, owner_id, title:`Synthetic ${id}`,status:id%2?'Новый':'Квалифицирован',stage:id%2?'Переговоры':'Подбор оборудования' });
function fixture() {
  const rows = [
    ...Array.from({length:53},(_,i)=>data(i+1,'Розница')),
    ...Array.from({length:55},(_,i)=>data(i+101,'B2B')),
    data(54,'Розница',3n),
  ];
  const calls = [];
  const model = kind => ({findMany: async query => {
    calls.push({kind,...query});
    const {where,orderBy,skip,take}=query;
    assert.deepEqual(orderBy,{id:'desc'});
    return rows.filter(r=>Object.entries(where).every(([key,value])=>r[key]===value))
      .sort((a,b)=>Number(b.id-a.id)).slice(skip,skip+take);
  }});
  const api = new SalesController({lead:model('lead'),deal:model('deal'),
    $queryRaw:async (sql,...args)=>{calls.push({sql:sql.join('?'),args});return [];}});
  return {api,calls};
}

test('pipeline filter finds older matching leads and deals before pagination and preserves ownership', async () => {
  const {api,calls} = fixture();
  for (const list of [
    (r,page,pipeline)=>api.leads(r,page,pipeline),
    (r,page,pipeline)=>api.deals(r,page,undefined,pipeline),
  ]) {
    // The unfiltered newest page contains no retail records.
    assert.deepEqual(ids(await list(manager,'1')),
      Array.from({length:50},(_,i)=>String(155-i)));
    assert.deepEqual(ids(await list(manager,'1','Розница')),
      Array.from({length:50},(_,i)=>String(53-i)));
    assert.deepEqual(ids(await list(viewer,'2','Розница')),['3','2','1']);
    assert.deepEqual(ids(await list(admin,'2','Розница')),['4','3','2','1']);
  }
  for (const offset of [0,4]) {
    assert.deepEqual(calls[offset].where,{owner_id:2n});
    assert.deepEqual(calls[offset+1].where,{owner_id:2n,pipeline:'Розница'});
    assert.equal(calls[offset+2].skip,50);
    assert.deepEqual(calls[offset+3].where,{pipeline:'Розница'});
  }
});

test('deal text/id raw search intersects pipeline outside its OR group; values are bound not interpolated', async () => {
  const {api,calls} = fixture();
  await api.deals(manager,'2','Synthetic','Дилеры');
  await api.deals(admin,'1','123');
  assert.match(calls[0].sql,/WHERE \(\? OR owner_id=\?\)\s+AND \(\? OR pipeline=\?\)\s+AND \(\? OR stage=\?\)\s+AND \(id=\? OR strpos/);
  assert.match(calls[0].sql,/ORDER BY id DESC OFFSET \? LIMIT \?/);
  assert.ok(!calls[0].sql.includes('Дилеры'));
  assert.deepEqual(calls[0].args.slice(0,7),[false,2n,false,'Дилеры',true,null,null]);
  assert.deepEqual(calls[0].args.slice(-2),[50,50]);
  assert.deepEqual(calls[1].args.slice(0,7),[true,null,true,null,true,null,123n]);
});

test('invalid or ambiguous pipeline is rejected for both lists before database access', async () => {
  const {api,calls} = fixture();
  for (const invalid of ['', 'all', 'b2b', 'Розница ', ['B2B','Розница'], null]) {
    await assert.rejects(()=>api.leads(manager,'1',invalid),e=>e.getStatus?.()===400);
    await assert.rejects(()=>api.deals(manager,'1',undefined,invalid),e=>e.getStatus?.()===400);
    await assert.rejects(()=>api.deals(manager,'1','Synthetic',invalid),e=>e.getStatus?.()===400);
  }
  assert.equal(calls.length,0);
});

test('lead status/deal stage filters intersect scope and pipeline before pagination, literal raw q is bound',async()=>{
 const {api,calls}=fixture();
 assert.deepEqual(ids(await api.leads(manager,'1','Розница','  ','Новый')),Array.from({length:27},(_,i)=>String(53-i*2)));
 assert.deepEqual(ids(await api.deals(manager,'1',undefined,'Розница','Переговоры')),Array.from({length:27},(_,i)=>String(53-i*2)));
 assert.deepEqual(calls[0].where,{owner_id:2n,pipeline:'Розница',status:'Новый'});assert.deepEqual(calls[1].where,{owner_id:2n,pipeline:'Розница',stage:'Переговоры'});
 await api.leads(manager,'2','B2B',' %_ ','Квалифицирован');await api.deals(admin,'2','123','B2B','Переговоры');
 assert.match(calls[2].sql,/WHERE \(\? OR owner_id=\?\)\s+AND \(\? OR pipeline=\?\)\s+AND \(\? OR status=\?\)\s+AND \(id=\? OR strpos/);assert.match(calls[2].sql,/ORDER BY id DESC OFFSET \? LIMIT \?/);
 assert.deepEqual(calls[2].args.slice(0,7),[false,2n,false,'B2B',false,'Квалифицирован',null]);assert.ok(calls[2].args.includes('%_'));assert.ok(!calls[2].sql.includes('%_'));assert.deepEqual(calls[2].args.slice(-2),[50,50]);
 assert.deepEqual(calls[3].args.slice(0,7),[true,null,false,'B2B',false,'Переговоры',123n]);
 const before=calls.length;for(const invalid of ['',null,['Новый'],'unknown']){await assert.rejects(()=>api.leads(manager,'1',undefined,undefined,invalid),e=>e.getStatus?.()===400);await assert.rejects(()=>api.deals(manager,'1',undefined,undefined,invalid),e=>e.getStatus?.()===400)}
 for(const invalid of ['x'.repeat(101),['search'],'\0']){await assert.rejects(()=>api.leads(manager,'1',undefined,invalid),e=>e.getStatus?.()===400);await assert.rejects(()=>api.deals(manager,'1',invalid),e=>e.getStatus?.()===400)}assert.equal(calls.length,before);
});
