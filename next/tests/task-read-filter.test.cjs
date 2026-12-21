const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
require('reflect-metadata');

// Reuse the controller test loading approach: remove only the CLI boot in memory.
const entry = path.resolve(__dirname, '../apps/api/src/main.ts');
const previousLoader = require.extensions['.ts'];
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
let Pilot;
try { ({ Pilot } = require(entry)); }
finally {
  if (previousLoader) require.extensions['.ts'] = previousLoader;
  else delete require.extensions['.ts'];
}

const request = role => ({actor:{id:2n, role,name:'Synthetic user'}});
const matching = literal=>({OR:[{title:{contains:literal,mode:'insensitive'}},{notes:{contains:literal,mode:'insensitive'}}]});
function fixture(){
  const calls=[];
  const row={id:61n,title:'Synthetic filtered row',owner_id:2n};
  const task={
    findMany:where=>{calls.push(['list',where]);return Promise.resolve([row]);},
    count:where=>{calls.push(['count',where]);return Promise.resolve(201);},
  };
  const db={task,$transaction:(queries,options)=>{calls.push(['transaction',options]);return Promise.all(queries);}};
  return {controller:new Pilot(db),calls};
}

test('legacy list shape, filtered second page, title/notes search and owner scope',async()=>{
  const {controller,calls}=fixture();
  const rows=await controller.tasks(request('manager'),'2','  MiXeD  ','В работе');
  assert.deepEqual(rows,[{id:'61',title:'Synthetic filtered row',owner_id:'2'}]);
  assert.deepEqual(calls,[['list',{where:{AND:[{owner_id:2n},{status:'В работе'},matching('MiXeD')]},orderBy:{id:'desc'},skip:50,take:50}]]);
});

test('calendar uses identical scoped filters AND month and repeatable read count/list',async()=>{
  const {controller,calls}=fixture();
  const result=await controller.calendar(request('manager'),'2024-02','2',' note ','Открыта');
  assert.deepEqual(result,{month:'2024-02',count:201,page:2,pageSize:200,rows:[{id:'61',title:'Synthetic filtered row',owner_id:'2'}]});
  const where={AND:[{AND:[{owner_id:2n},{status:'Открыта'},matching('note')]},{due:{gte:'2024-02-01',lt:'2024-03-01'}}]};
  assert.deepEqual(calls,[['count',{where}],['list',{where,orderBy:[{due:'asc'},{id:'asc'}],skip:200,take:200}],['transaction',{isolationLevel:'RepeatableRead'}]]);
  assert.equal(calls[0][1].where,calls[1][1].where);
});

test('viewer remains owner-scoped; admin scope is unchanged; omitted/blank q is no search',async()=>{
  const {controller,calls}=fixture();
  await controller.tasks(request('viewer'),undefined,' \t ');
  await controller.tasks(request('admin'));
  await controller.calendar(request('admin'),'2026-12');
  assert.deepEqual(calls[0][1],{where:{AND:[{owner_id:2n}]},orderBy:{id:'desc'},skip:0,take:50});
  assert.deepEqual(calls[1][1].where,{AND:[{}]});
  assert.deepEqual(calls[2][1].where,{AND:[{AND:[{}]},{due:{gte:'2026-12-01',lt:'2027-01-01'}}]});
});

test('LIKE metacharacters are quoted; punctuation and supplementary Unicode preserved',async()=>{
  const {controller,calls}=fixture();
  await controller.tasks(request('manager'),undefined,' %_\\🙂 ');
  assert.deepEqual(calls[0][1].where,{AND:[{owner_id:2n},matching('\\%\\_\\\\🙂')]});
});

test('invalid q, status and month rejected before DB reads',async()=>{
  const {controller,calls}=fixture();
  const r=request('manager');
  const invalid=e=>e?.getStatus?.()===400;
  for(const q of [null,[],{},17,'a'.repeat(201),' '.repeat(2001),'a\0','\uD800']){
    await assert.rejects(controller.tasks(r,undefined,q),invalid);
    await assert.rejects(controller.calendar(r,'2027-01',undefined,q),invalid);
  }
  for(const status of [null,[],{},17,'',' Открыта ','open','Отложена']){
    await assert.rejects(controller.tasks(r,undefined,undefined,status),invalid);
    await assert.rejects(controller.calendar(r,'2027-01',undefined,undefined,status),invalid);
  }
  await assert.rejects(controller.calendar(r,'2027-13'),invalid);
  assert.deepEqual(calls,[]);
  await controller.tasks(r,undefined,'a'.repeat(200),'Выполнена');
  await controller.tasks(r,undefined,undefined,'Отменена');
  assert.equal(calls.length,2);
});

test('owner filter is an AND predicate under existing ACL for both paginated reads',async()=>{
  const {controller,calls}=fixture();
  await controller.tasks(request('admin'),'2',undefined,undefined,'9');
  assert.deepEqual(calls[0][1].where,{AND:[{},{owner_id:9n}]});
  assert.equal(calls[0][1].skip,50);
  await controller.tasks(request('manager'),undefined,undefined,undefined,'9');
  assert.deepEqual(calls[1][1].where,{AND:[{owner_id:2n},{owner_id:9n}]});
  await controller.calendar(request('viewer'),'2027-01','2',undefined,undefined,'9');
  const where={AND:[{AND:[{owner_id:2n},{owner_id:9n}]},{due:{gte:'2027-01-01',lt:'2027-02-01'}}]};
  assert.deepEqual(calls[2][1].where,where);
  assert.equal(calls[2][1].where,calls[3][1].where);
  assert.equal(calls[3][1].skip,200);
  assert.deepEqual(calls[4],['transaction',{isolationLevel:'RepeatableRead'}]);
  for(const owner of [null,[],{},17,'02','0','',' 9','9223372036854775808']){
    await assert.rejects(controller.tasks(request('admin'),undefined,undefined,undefined,owner),e=>e.getStatus?.()===400);
    await assert.rejects(controller.calendar(request('admin'),'2027-01',undefined,undefined,undefined,owner),e=>e.getStatus?.()===400);
  }
  assert.equal(calls.length,5);
});
