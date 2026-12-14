const assert = require('node:assert/strict');
const { test } = require('node:test');
const { applyTransfer, previewTransfer } = require('../dist/core/synthetic-transfer.js');

const principal = { actorId: 'hr', scope: 'dept-a', session: 'synthetic-session' };
const plan = {
  previewId: 'preview-a', domain: 'tasks', from: 'source', to: 'recipient',
  items: [{ id: 'task-1', version: 1 }, { id: 'task-2', version: 4 }],
};

function fixture() {
  const people = new Map(['source', 'recipient'].map(id => [id, { scope: 'dept-a', active: true }]));
  let state = {
    records: plan.items.map(item => ({ ...item, ownerId: 'source', authorId: 'original', closed: false })),
    previews: new Map(), receipts: new Map(), audit: [], events: [],
  };
  let pending = Promise.resolve();
  const controls = { enabled: true, failReceipt: false };
  const key = (...parts) => JSON.stringify(parts);
  const owner = {
    domain: 'tasks',
    transaction(work) {
      const run = pending.then(async () => {
        const next = structuredClone(state);
        const result = await work({
          async authorize(ctx, from, to) {
            return controls.enabled && ctx.actorId === 'hr' && ctx.session === principal.session &&
              [from, to].every(id => people.get(id)?.active && people.get(id)?.scope === ctx.scope);
          },
          async load(scope, ids) {
            return scope === 'dept-a' ? next.records.filter(item => ids.includes(item.id)) : [];
          },
          async savePreview(preview) {
            const index = key(preview.scope, preview.actorId, preview.plan.previewId);
            if (next.previews.has(index)) throw Error('Duplicate preview');
            next.previews.set(index, preview);
          },
          async loadPreview(scope, actor, id) { return next.previews.get(key(scope, actor, id)); },
          async lockReceipt(scope, actor, id) { return next.receipts.get(key(scope, actor, id)); },
          async commit(changed, audit, event) {
            const byId = new Map(changed.map(record => [record.id, record]));
            next.records = next.records.map(record => byId.get(record.id) ?? record);
            next.audit.push(audit);
            next.events.push(event);
          },
          async saveReceipt(scope, actor, id, receipt) {
            if (controls.failReceipt) throw Error('Receipt write interrupted');
            next.receipts.set(key(scope, actor, id), receipt);
          },
        });
        state = next;
        return structuredClone(result);
      });
      pending = run.catch(() => {});
      return run;
    },
  };
  return { owner, people, controls, state: () => state };
}

test('transfer repeats retain author, audit and completion event once', async () => {
  const f = fixture();
  const preview = await previewTransfer(f.owner, principal, plan);
  assert.equal(preview.count, 2);
  const correlation = 'c3010000-0000-4000-8000-000000000001';
  const outcome = await applyTransfer(f.owner, principal, preview.plan, 'request-1', correlation);
  assert.deepEqual(outcome, { status: 'applied', count: 2 });
  assert.deepEqual(await applyTransfer(f.owner, principal, {
    ...preview.plan, items: [...preview.plan.items].reverse(),
  }, 'request-1', 'c3010000-0000-4000-8000-000000000002'), outcome);
  assert.deepEqual(f.state().records.map(item => [item.ownerId, item.authorId, item.version]), [
    ['recipient', 'original', 2], ['recipient', 'original', 5],
  ]);
  assert.equal(f.state().audit.length, 1);
  assert.equal(f.state().receipts.size, 1);
  assert.equal(f.state().audit[0].correlationId, correlation);
  assert.deepEqual(f.state().events, [{
    kind: 'organization.transfer.completed', scope: 'dept-a', domain: 'tasks', previewId: 'preview-a', count: 2,
    correlationId: correlation,
  }]);
});

test('closed historical records outside the selection retain their owner and author', async () => {
  const f = fixture();
  const historical = { id: 'closed-history', ownerId: 'source', authorId: 'historical-author', version: 9, closed: true };
  f.state().records.push(historical);
  await previewTransfer(f.owner, principal, plan);

  assert.deepEqual(await applyTransfer(f.owner, principal, plan, 'request-1'),
    { status: 'applied', count: 2 });
  assert.deepEqual(f.state().records.find(record => record.id === historical.id), historical);
});

test('tampered composition, cross-domain writes and reused keys with other previews are rejected', async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  for (const candidate of [{ ...plan, items: plan.items.slice(1) }, { ...plan, domain: 'crm' }]) {
    await assert.rejects(applyTransfer(f.owner, principal, candidate, 'request-1'), /mismatch|Invalid/);
  }
  const other = { ...plan, previewId: 'other-preview' };
  await previewTransfer(f.owner, principal, other);
  await applyTransfer(f.owner, principal, plan, 'request-1');
  await assert.rejects(applyTransfer(f.owner, principal, other, 'request-1'), /idempotency conflict/);
  assert.equal(f.state().events.length, 1);
});

test('concurrent plans on the same object conflict without modifying the rest of the losing batch', async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  const partial = { ...plan, items: plan.items.slice(0, 1), previewId: 'partial' };
  await previewTransfer(f.owner, principal, partial);
  assert.deepEqual(await Promise.all([
    applyTransfer(f.owner, principal, partial, 'first'),
    applyTransfer(f.owner, principal, plan, 'second'),
  ]), [{ status: 'applied', count: 1 }, { status: 'conflict', unresolved: ['task-1'] }]);
  assert.equal(f.state().records[1].ownerId, 'source');
  assert.equal(f.state().events.length, 1);
});

test('inactive or foreign source/recipient employees and revoked sessions do not commit', async () => {
  for (const change of [
    f => { f.people.get('recipient').active = false; },
    f => { f.people.get('recipient').scope = 'foreign'; },
    f => { f.people.get('source').active = false; },
    f => { f.people.get('source').scope = 'foreign'; },
    f => { f.controls.enabled = false; },
  ]) {
    const f = fixture();
    await previewTransfer(f.owner, principal, plan);
    change(f);
    await assert.rejects(applyTransfer(f.owner, principal, plan, 'request-1'), /unavailable/);
    assert.equal(f.state().audit.length, 0);
    assert.equal(f.state().records[0].ownerId, 'source');
  }
});

test('receipt write fault rolls back domain writes, audit and outbox', async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  f.controls.failReceipt = true;
  await assert.rejects(applyTransfer(f.owner, principal, plan, 'request-1'), /interrupted/);
  assert.equal(f.state().records[0].ownerId, 'source');
  assert.equal(f.state().audit.length, 0);
  assert.equal(f.state().events.length, 0);
  f.controls.failReceipt = false;
  assert.deepEqual(await applyTransfer(f.owner, principal, plan, 'request-1'), { status: 'applied', count: 2 });
});

test('invalid correlation fails before domain writes', async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  await assert.rejects(applyTransfer(f.owner, principal, plan, 'request-1', 'SYNTHETIC_SECRET'), /correlation ID/);
  assert.equal(f.state().events.length, 0);
  assert.equal(f.state().audit.length, 0);
  assert.equal(f.state().receipts.size, 0);
});

// Compile the actual HTTP adapter before the full NestJS build, as in the
// existing local test gate. Reuse the compiled Core sources, not a second implementation.
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const http = require('node:http');
const { EventEmitter, once } = require('node:events');
const ts = require('typescript');
const work = fs.mkdtempSync(path.join(os.tmpdir(), 'saures-request-transfer-'));
let evidence, applyRequestTransfer;
try {
  const api = path.join(work, 'apps/api/src');
  const core = path.join(work, 'packages/core');
  fs.mkdirSync(api, { recursive: true });
  fs.mkdirSync(core, { recursive: true });
  for (const name of ['organization', 'synthetic-transfer']) {
    fs.copyFileSync(path.join(__dirname, '../dist/core', name + '.js'), path.join(core, name + '.js'));
  }
  for (const name of ['request-evidence', 'request-transfer']) {
    const source = fs.readFileSync(path.join(__dirname, '../apps/api/src', name + '.ts'), 'utf8');
    const output = ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
      reportDiagnostics: true,
    });
    assert.deepEqual(output.diagnostics, []);
    fs.writeFileSync(path.join(api, name + '.js'), output.outputText);
  }
  evidence = require(path.join(api, 'request-evidence.js'));
  ({ applyRequestTransfer } = require(path.join(api, 'request-transfer.js')));
} finally {
  fs.rmSync(work, { recursive: true, force: true });
}

test('real loopback HTTP attempts link server correlation to one synthetic domain event', { timeout: 5000 }, async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  const active = [];
  const afterFinish = [];
  const server = http.createServer((request, response) => {
    request.route = { path: '/api/pilot/synthetic-transfer' };
    evidence.requestEvidence(request, response, () => {
      const id = evidence.currentRequestCorrelationId();
      active.push(id);
      response.once('finish', () => afterFinish.push(evidence.currentRequestCorrelationId()));
      evidence.traceDatabaseOperation(() => applyRequestTransfer(f.owner, principal, plan, 'http-key'))
        .then(result => response.end(JSON.stringify(result)), () => { response.statusCode = 500; response.end(); });
    });
  });
  server.listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    const forged = 'c3010000-0000-4000-8000-000000000099';
    const invoke = () => new Promise((resolve, reject) => {
      http.request({ method: 'POST', host: '127.0.0.1', port: server.address().port,
        headers: { 'X-Request-Id': forged, 'X-Correlation-Id': forged } }, response => {
        let body = '';
        response.on('data', chunk => body += chunk);
        response.on('end', () => resolve({ id: response.headers['x-request-id'], status: response.statusCode, body }));
        response.on('error', reject);
      }).on('error', reject).end();
    });
    const replies = await Promise.all([invoke(), invoke()]);
    assert(replies.every(reply => reply.status === 200 && JSON.parse(reply.body).status === 'applied'));
    assert.equal(new Set(active).size, 2);
    assert(replies.every(reply => active.includes(reply.id) && reply.id !== forged));
    assert.deepEqual(afterFinish, [undefined, undefined]);
    assert.equal(f.state().events.length, 1);
    assert.equal(f.state().receipts.size, 1);
    assert.equal(f.state().events[0].correlationId, active[0]);
    assert.equal(f.state().audit[0].correlationId, active[0]);
    const traces = evidence.requestTraces().recent;
    assert(active.every(id => traces.some(trace => trace.requestId === id && trace.database.operations === 1)));
    assert(!JSON.stringify(traces).includes(forged));
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
});

test('closed request contexts and out-of-request commands fail closed in the HTTP adapter', async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  const response = new EventEmitter();
  response.setHeader = () => {};
  evidence.requestEvidence({ method: 'POST' }, response, () => {
    assert(evidence.currentRequestCorrelationId());
    response.emit('close');
    assert.equal(evidence.currentRequestCorrelationId(), undefined);
    assert.throws(() => applyRequestTransfer(f.owner, principal, plan, 'closed'), /Active request/);
  });
  assert.throws(() => applyRequestTransfer(f.owner, principal, plan, 'outside'), /Active request/);
  assert.equal(f.state().events.length, 0);
});

test('untyped transfer identity and receipt keys fail before opening a transaction', async () => {
  const owner = { domain: 'tasks', transaction() { assert.fail('Unexpected transaction'); } };
  for (const context of [
    { ...principal, actorId: 123 },
    { ...principal, scope: ' ' },
    { ...principal, session: true },
  ]) {
    await assert.rejects(previewTransfer(owner, context, plan), /Invalid transfer plan/);
    await assert.rejects(applyTransfer(owner, context, plan, 'key'), /Invalid transfer plan/);
  }
  for (const candidate of [
    { ...plan, previewId: 123 },
    { ...plan, from: {} },
    { ...plan, to: ' ' },
    { ...plan, domain: 'orders' },
    { ...plan, items: [{ id: 123, version: 1 }] },
  ]) {
    await assert.rejects(previewTransfer(owner, principal, candidate), /Invalid transfer plan/);
    await assert.rejects(applyTransfer(owner, principal, candidate, 'key'), /Invalid transfer plan/);
  }
  for (const key of [123, true, null, ['key'], { toString() { return 'key'; } }]) {
    await assert.rejects(applyTransfer(owner, principal, plan, key), /Invalid idempotency key/);
  }
});

test('malformed or oversized selection containers fail before a transaction', async () => {
  const owner = { domain: 'tasks', transaction() { assert.fail('Unexpected transaction'); } };
  for (const candidate of [
    null, undefined, {}, { ...plan, items: null }, { ...plan, items: 'task-1' },
    { ...plan, items: { map() { assert.fail('Untrusted map invoked'); } } },
    { ...plan, items: [null] }, { ...plan, items: [1] },
    { ...plan, items: new Array(1) },
    { ...plan, items: new Array(101).fill({ id: 'task-1', version: 1 }) },
  ]) {
    await assert.rejects(previewTransfer(owner, principal, candidate), /Invalid transfer plan/);
    await assert.rejects(applyTransfer(owner, principal, candidate, 'key'), /Invalid transfer plan/);
  }
});

test('invalid domain adapter records cannot produce a preview or a commit', async () => {
  for (const corrupt of [
    rows => [...rows, { ...rows[0], id: 'foreign-task' }],
    rows => [rows[0], rows[0]],
    rows => [{ ...rows[0], closed: 'false' }, rows[1]],
    rows => [{ ...rows[0], authorId: '' }, rows[1]],
    rows => [{ ...rows[0], version: 1.5 }, rows[1]],
  ]) {
    const f = fixture();
    await previewTransfer(f.owner, principal, plan);
    const owner = { ...f.owner, transaction(work) {
      return f.owner.transaction(tx => work({ ...tx, async load(...args) {
        return corrupt(await tx.load(...args));
      } }));
    } };
    await assert.rejects(previewTransfer(owner, principal, plan), /Invalid transfer adapter records/);
    await assert.rejects(applyTransfer(owner, principal, plan, 'key'), /Invalid transfer adapter records/);
    assert.equal(f.state().audit.length, 0);
    assert.equal(f.state().events.length, 0);
    assert.equal(f.state().receipts.size, 0);
    assert(f.state().records.every(row => row.ownerId === 'source'));
  }
});

test('corrupt persisted receipt fails closed instead of reporting success', async () => {
  const f = fixture();
  await previewTransfer(f.owner, principal, plan);
  await applyTransfer(f.owner, principal, plan, 'key');
  for (const result of [null, { status: 'applied', count: 1 }, { status: 'conflict', count: 2 }]) {
    const owner = { ...f.owner, transaction(work) {
      return f.owner.transaction(tx => work({ ...tx, async lockReceipt(...args) {
        return { ...await tx.lockReceipt(...args), result };
      } }));
    } };
    await assert.rejects(applyTransfer(owner, principal, plan, 'key'), /Invalid transfer receipt/);
  }
  assert.equal(f.state().events.length, 1);
  assert.equal(f.state().audit.length, 1);
});
