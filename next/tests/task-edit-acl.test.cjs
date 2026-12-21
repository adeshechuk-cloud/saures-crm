const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
require('reflect-metadata');

// Test the actual decorated controller without starting Nest or PostgreSQL.
// Leave the application's CLI startup unchanged; remove only the final boot
// statement in this in-process loader, and export the controller for testing.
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

const request = { actor: { id: 2n, name: 'Synthetic manager', role: 'manager' },
  digest: 'synthetic', headers: {} };
const body = client_id => ({ client_id, title: 'Synthetic task', due: '2099-12-31', status: 'В работе' });

function fixture() {
  // The assigned employee need not own the linked client. Preserve authorized
  // task edits, but never probe arbitrary proposed links.
  const tasks = new Map([
    [10n, { id: 10n, owner_id: 2n, client_id: 99n }],
    [11n, { id: 11n, owner_id: 3n, client_id: 100n }],
    [12n, { id: 12n, owner_id: 2n, client_id: 101n }],
    [13n, { id: 13n, owner_id: 2n, client_id: null }],
  ]);
  for(const [id,row] of tasks)tasks.set(id,{...row,...body(row.client_id===null?null:String(row.client_id)),client_id:row.client_id});
  const clients = new Set([99n, 100n]); // 101 is merged/unavailable, 102 does not exist
  const calls = [];
  const scopedTask = where => {
    const row = tasks.get(where.id);
    return row && (where.owner_id === undefined || row.owner_id === where.owner_id) ? row : null;
  };
  const tx = {
    $queryRaw: async (sql, v) => {
      const statement = sql.join('?');
      if (/FROM pilot_sessions .*FOR SHARE/s.test(statement)) return [{ digest: v }];
      assert.match(statement, /FROM (pilot_credentials|users) .*FOR UPDATE/s);
      return [];
    },
    pilotSession: { findUnique: async () => ({ user_id: 2n, expires_at: new Date('2099-01-01') }) },
    user: { findUnique: async () => ({ ...request.actor, active: 1n }) },
    task: {
      findFirst: async ({ where }) => { calls.push(['task', where]); return scopedTask(where); },
      updateMany: async ({ where, data }) => {
        calls.push(['update', where]);
        const row = scopedTask(where);
        if (!row || !Object.entries(where).every(([k,v])=>row[k]===v)) return { count: 0 };
        tasks.set(row.id, { ...row, ...data });
        return { count: 1 };
      },
      findUnique: async ({ where }) => tasks.get(where.id),
    },
    client: { findFirst: async ({ where }) => {
      calls.push(['client', where]);
      assert.equal(where.merged_into, null);
      return clients.has(where.id) ? { id: where.id } : null;
    } },
    pilotAudit: { create: async ({ data }) => { calls.push(['audit', data]); } },
  };
  const controller = new Pilot({ $transaction: operation => operation(tx) });
  return { edit: (id, value) => {const old=tasks.get(BigInt(id));return controller.editTask(request,id,{expected:old?{...body(old.client_id===null?null:String(old.client_id)),owner_id:String(old.owner_id)}:{},data:body(value)});}, calls };
}

async function rejection(operation) {
  try { await operation; }
  catch (error) { assert.equal(typeof error.getStatus, 'function'); return error.getResponse(); }
  assert.fail('Expected HTTP error');
}

test('foreign and nonexistent task edits never probe client existence, even for malformed links', async () => {
  const { edit, calls } = fixture();
  const results = [];
  for (const task of ['11', '999']) {
    for (const client of ['100', '102', 'not-an-id', null]) results.push(await rejection(edit(task, client)));
  }
  assert.deepEqual(results.map(r => r.statusCode), Array(8).fill(404));
  assert.ok(results.every(r => JSON.stringify(r) === JSON.stringify(results[0])));
  assert.deepEqual(calls.map(c => c[0]), Array(8).fill('task'));
  assert.ok(calls.every(c => c[1].owner_id === 2n));
});

test('immutable task link denies relinking regardless of proposed client existence', async () => {
  const { edit, calls } = fixture();
  const results = [];
  for (const client of ['100', '102', null]) results.push(await rejection(edit('10', client)));
  assert.deepEqual(results.map(r => r.statusCode), [409, 409, 409]);
  assert.ok(results.every(r => JSON.stringify(r) === JSON.stringify(results[0])));
  assert.deepEqual(calls.map(c => c[0]), ['task', 'task', 'task']);
});

test('authorized unchanged link can update; unavailable existing link still denies and null link can update', async () => {
  const { edit, calls } = fixture();
  assert.equal((await edit('10', '99')).client_id, '99');
  assert.deepEqual(calls.map(c => c[0]).sort(), ['audit', 'client', 'task', 'update']);
  assert.deepEqual(calls.find(c => c[0] === 'audit')[1], { actor_id: 2n, action: 'task.update', entity_id: 10n });
  calls.length = 0;
  assert.equal((await rejection(edit('12', '101'))).statusCode, 400);
  assert.ok(calls.every(c => c[0] === 'client' || c[0] === 'task'));
  calls.length = 0;
  assert.equal((await edit('13', null)).client_id, null);
  assert.deepEqual(calls.map(c => c[0]), ['task', 'update', 'audit']);
});
