const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const {pipelineQuery,stage}=require('./pipeline-legacy-fixture.cjs');
require('reflect-metadata');

// Invoke the actual decorated controllers, with a synthetic store and no
// server startup / database connection. Preserve the production boot code.
const entry = path.resolve(__dirname, '../apps/api/src/main.ts');
const previous = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => {
  let source = fs.readFileSync(filename, 'utf8');
  if (filename === entry) {
    const ast = ts.createSourceFile(filename, source, ts.ScriptTarget.ES2022, true);
    const last = ast.statements.at(-1);
    assert.ok(ts.isExpressionStatement(last));
    assert.match(last.getText(ast), /^main\(\)\.catch\(/);
    source = source.slice(0, last.getStart(ast)) + source.slice(last.end) + '\nexport { Pilot };\n';
  }
  const { outputText, diagnostics } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
      experimentalDecorators: true, emitDecoratorMetadata: true, esModuleInterop: true },
    reportDiagnostics: true,
  });
  assert.deepEqual(diagnostics, []);
  module._compile(outputText, filename);
};
let Pilot, SalesController;
try {
  ({ Pilot } = require(entry));
  ({ SalesController } = require('../apps/api/src/sales.ts'));
} finally {
  if (previous) require.extensions['.ts'] = previous;
  else delete require.extensions['.ts'];
}

const manager = { actor: { id: 2n, name: 'Synthetic manager', role: 'manager' } };
const viewer = { actor: { id: 2n, name: 'Synthetic viewer', role: 'viewer' } };
const admin = { actor: { id: 9n, name: 'Synthetic admin', role: 'admin' } };
const companies = ['Организация', 'ИП'];
const client = (id, kind, owner_id=2n, merged_into=null) => ({ id: BigInt(id), kind, owner_id, merged_into,
  name: `Synthetic ${id}`, city: 'Synthetic city', status: 'Активный' });
const ids = rows => rows.map(row => row.id);
const status = (operation, expected) => assert.rejects(operation, error => error.getStatus?.() === expected);

function fixture() {
  const rows = [
    ...Array.from({ length: 55 }, (_, i) => client(i+1, 'Физлицо')),
    ...Array.from({ length: 53 }, (_, i) => client(i+101, companies[i%2])),
    client(200, 'Организация', 3n), client(201, 'ИП', 2n, 101n),
  ];
  const queries = [];
  const db = { client: { findMany: async query => {
    queries.push(query);
    const { where, skip, take, orderBy } = query;
    assert.deepEqual(orderBy, { id: 'asc' });
    const matchesText = (r, filter) => Object.entries(filter).every(([key, f]) =>
      typeof f === 'object' ? r[key].toLowerCase().includes(f.contains.toLowerCase()) : r[key] === f);
    return rows.filter(r => r.merged_into===where.merged_into &&
      (where.owner_id===undefined || r.owner_id===where.owner_id) &&
      (!where.kind || where.kind.in.includes(r.kind)) &&
      (!where.OR || where.OR.some(f => matchesText(r,f))))
      .sort((a,b) => Number(a.id-b.id)).slice(skip,skip+take);
  } }, $queryRaw: async (segments, ...args) => { queries.push({sql: segments.join('?'),args}); return []; } };
  return { api: new Pilot(db), queries };
}

test('company scope is applied before pagination, preserves ownership and merged exclusions', async () => {
  const { api, queries } = fixture();
  assert.deepEqual(ids(await api.clients(manager, '1', undefined, 'companies')),
    Array.from({length:50},(_,i)=>String(i+101)));
  assert.deepEqual(ids(await api.clients(viewer, '2', undefined, 'companies')), ['151','152','153']);
  assert.deepEqual(ids(await api.clients(admin, '2', undefined, 'companies')), ['151','152','153','200']);
  assert.deepEqual(ids(await api.clients(manager, '1')), Array.from({length:50},(_,i)=>String(i+1)));
  assert.deepEqual(queries[0].where,{merged_into:null,owner_id:2n,kind:{in:companies}});
  assert.equal(queries[1].skip,50);
  assert.equal(queries[3].where.kind,undefined);
});

test('company scope intersects existing text/id search; invalid scopes are rejected before database use', async () => {
  const { api, queries } = fixture();
  assert.deepEqual(ids(await api.clients(manager,'1','Физлицо','companies')), []);
  assert.deepEqual(ids(await api.clients(manager,'1','101','companies')), ['101']);
  assert.deepEqual(ids(await api.clients(manager,'1','200','companies')), []);
  const count = queries.length;
  for (const bad of ['', 'all', 'Companies', ['companies','companies'], null]) {
    await status(() => api.clients(manager,'1',undefined,bad),400);
  }
  assert.equal(queries.length,count);
});

test('raw staff phone/INN search has company filter outside OR, before OFFSET/LIMIT; viewer remains text-only', async () => {
  const { api, queries } = fixture();
  const number = '79991234567';
  await api.clients(manager, '2', number, 'companies');
  await api.clients(admin, '1', number);
  await api.clients(viewer,'1',number,'companies');
  assert.match(queries[0].sql,/WHERE c\.merged_into IS NULL AND \(\? OR c\.owner_id=\?\)\s+AND \(\? OR c\.kind IN \('Организация','ИП'\)\)\s+AND \(c\.id=\?/);
  assert.match(queries[0].sql,/ORDER BY c\.id OFFSET \? LIMIT \?/);
  assert.deepEqual(queries[0].args.slice(0,3),[false,2n,false]);
  assert.deepEqual(queries[0].args.slice(-2),[50,50]);
  assert.deepEqual(queries[1].args.slice(0,3),[true,null,true]);
  assert.equal(queries[2].sql,undefined);
  assert.deepEqual(queries[2].where.kind,{in:companies});
});

test('lead detail returns a full row by id independent of list pagination; assignment ACL remains', async () => {
  const owned = { id: 501n, client_id: 101n, owner_id: 2n, title:'Synthetic lead', pipeline:'Synthetic',
    source:'Synthetic', need:'Need', status:'Новый', reason:'', created:'', updated:'' };
  const foreign = { ...owned,id:502n,owner_id:3n };
  const queries=[],links=[];
  const tx={$queryRaw:async(sql,...args)=>pipelineQuery(sql,args,(_e,i)=>[owned,foreign].find(l=>l.id===i)), lead: { findFirst: async ({where}) => {
    queries.push(where);
    return [owned,foreign].find(l=>l.id===where.id && (where.owner_id===undefined || l.owner_id===where.owner_id)) ?? null;
  } },deal:{findFirst:async({where,select})=>{links.push(where);assert.deepEqual(select,{id:true});const candidates=[{id:7n,lead_id:501n,client_id:101n,owner_id:2n},{id:8n,lead_id:502n,client_id:101n,owner_id:2n},{id:9n,lead_id:502n,client_id:999n,owner_id:3n}];return candidates.find(d=>Object.entries(where).every(([k,v])=>d[k]===v))??null;}}};
  const sales = new SalesController({$transaction:async(fn,options)=>{assert.equal(options.isolationLevel,'RepeatableRead');return fn(tx)}});
  assert.deepEqual(await sales.leadDetail(manager,'501'),{...owned,id:'501',client_id:'101',owner_id:'2',pipeline_stage_id:String(stage('lead',owned.pipeline,owned.status).id),converted_deal_id:'7'});
  assert.equal((await sales.leadDetail(viewer,'501')).id,'501');
  await status(()=>sales.leadDetail(manager,'502'),404);
  await status(()=>sales.leadDetail(viewer,'999'),404);
  assert.equal((await sales.leadDetail(admin,'502')).converted_deal_id,null);
  await status(()=>sales.leadDetail(admin,'invalid'),400);
  assert.deepEqual(queries,[{id:501n,owner_id:2n},{id:501n,owner_id:2n},{id:502n,owner_id:2n},
    {id:999n,owner_id:2n},{id:502n}]);
  assert.deepEqual(links,[{lead_id:501n,client_id:101n,owner_id:2n},{lead_id:501n,client_id:101n,owner_id:2n},{lead_id:502n,client_id:101n,owner_id:3n}]);
});
