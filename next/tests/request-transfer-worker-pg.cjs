// Test-only adapter for the existing disposable transfer fixture, not a CRM API.
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { randomUUID } = require('node:crypto');
const http = require('node:http');
const { once } = require('node:events');
const { Prisma } = require('@prisma/client');
const { Database, requireDemo } = require('../dist/api/apps/api/src/db');
const { requestEvidence, requestTraces } = require('../dist/api/apps/api/src/request-evidence');
const { applyRequestTransfer } = require('../dist/api/apps/api/src/request-transfer');
const { previewTransfer, applyTransfer } = require('../dist/api/packages/core/synthetic-transfer');
const { InternalOutboxWorker } = require('../dist/api/apps/api/src/internal-outbox-worker');
const { coreEventTraces } = require('../dist/api/apps/api/src/core-event-evidence');

const principal = { actorId: 'hr', scope: 'synthetic-a', session: 'fixture-only' };
const plan = {
  previewId: 'c2030000-0000-4000-8000-000000000001', domain: 'tasks', from: 'source', to: 'recipient',
  items: [{ id: 'trace-task', version: 1 }],
};

function ownerAdapter(db, controls) {
  return {
    domain: 'tasks',
    transaction(work) {
      return db.$transaction(async tx => {
        let previewId;
        return work({
          async authorize(ctx, from, to) {
            if (ctx.session !== principal.session) return false;
            const authority = await tx.$queryRaw`SELECT actor FROM saures_transfer_dev.authority
              WHERE actor=${ctx.actorId} AND scope=${ctx.scope} AND active FOR SHARE`;
            const employees = await tx.$queryRaw`SELECT id FROM saures_transfer_dev.employee
              WHERE id IN (${from},${to}) AND scope=${ctx.scope} AND active ORDER BY id FOR SHARE`;
            return authority.length === 1 && employees.length === 2;
          },
          async load(scope, ids) {
            return tx.$queryRaw`SELECT id,owner_id AS "ownerId",author AS "authorId",version,closed
              FROM saures_transfer_dev.task WHERE scope=${scope} AND id IN (${Prisma.join(ids)})
              ORDER BY id FOR UPDATE`;
          },
          async savePreview(preview) {
            const p = preview.plan;
            const composition = JSON.stringify(Object.fromEntries(p.items.map(item => [item.id, item.version])));
            await tx.$executeRaw`INSERT INTO saures_transfer_dev.preview
              (id,scope,actor,from_employee,to_employee,composition)
              VALUES (${p.previewId}::uuid,${preview.scope},${preview.actorId},${p.from},${p.to},${composition}::jsonb)`;
          },
          async loadPreview(scope, actorId, id) {
            const [row] = await tx.$queryRaw`SELECT from_employee,to_employee,composition
              FROM saures_transfer_dev.preview WHERE scope=${scope} AND actor=${actorId} AND id=${id}::uuid FOR SHARE`;
            if (!row) return null;
            previewId = id;
            return { scope, actorId, plan: { previewId: id, domain: 'tasks', from: row.from_employee,
              to: row.to_employee, items: Object.entries(row.composition).map(([id, version]) => ({ id, version })) } };
          },
          async lockReceipt(scope, actorId, key) {
            // Return a supported SQL type: Prisma cannot deserialize PostgreSQL void.
            await tx.$queryRaw`SELECT 1 FROM pg_advisory_xact_lock(hashtextextended(
              jsonb_build_array('saures_transfer_dev',${scope}::text,${actorId}::text,${key}::text)::text,0))`;
            const [row] = await tx.$queryRaw`SELECT fingerprint,count FROM saures_transfer_dev.receipt
              WHERE scope=${scope} AND actor=${actorId} AND key=${key}`;
            if (!row) return null;
            if (!row.fingerprint) throw Error('Incompatible fixture receipt');
            return { fingerprint: row.fingerprint, result: { status: 'applied', count: row.count } };
          },
          async commit(records, audit, event) {
            for (const row of records) {
              assert.equal(await tx.$executeRaw`UPDATE saures_transfer_dev.task
                SET owner_id=${row.ownerId},version=${row.version}::int
                WHERE id=${row.id} AND scope=${audit.scope} AND owner_id=${audit.from}
                  AND version=${row.version - 1}::int AND NOT closed AND author=${row.authorId}`, 1);
            }
            const id = randomUUID();
            await tx.$executeRaw`INSERT INTO saures_core_dev.outbox
              (event_id,event_type,schema_version,aggregate_id,aggregate_version,correlation_id,payload,delivery)
              VALUES (${id}::uuid,${event.kind},1,${event.previewId},1,${event.correlationId}::uuid,
                ${JSON.stringify({ scope: event.scope, domain: event.domain, count: event.count })}::jsonb,'internal')`;
            await tx.$executeRaw`INSERT INTO saures_transfer_dev.audit
              (preview_id,event_id,actor,count,correlation_id)
              VALUES (${audit.previewId}::uuid,${id}::uuid,${audit.actorId},${audit.count}::int,${audit.correlationId}::uuid)`;
          },
          async saveReceipt(scope, actorId, key, receipt) {
            if (controls.failReceipt) { controls.receiptFaults++; throw Error('Fixture receipt fault'); }
            assert(previewId);
            await tx.$executeRaw`INSERT INTO saures_transfer_dev.receipt
              (scope,actor,key,preview_id,count,fingerprint)
              VALUES (${scope},${actorId},${key},${previewId}::uuid,${receipt.result.count}::int,${receipt.fingerprint})`;
          },
        });
      });
    },
  };
}

test('HTTP correlation survives PostgreSQL rollback, idempotency and Core worker', { timeout: 30000 }, async () => {
  requireDemo();
  const db = new Database();
  const controls = { failReceipt: true, receiptFaults: 0 };
  const owner = ownerAdapter(db, controls);
  let server;
  try {
    await db.$connect();
    assert.deepEqual(await db.$queryRaw`SELECT current_user::text AS actor,current_database()::text AS database,
      (SELECT value FROM saures_pilot.meta WHERE key='mode') AS mode`,
      [{ actor: 'saures_demo', database: 'saures_demo', mode: 'demo' }]);
    assert.deepEqual(await db.$queryRaw`SELECT count(*)::int AS count FROM saures_core_dev.outbox
      WHERE delivery='internal' AND state IN ('pending','retry','leased')`, [{ count: 0 }]);
    await previewTransfer(owner, principal, plan);
    const competingPlan = { ...plan, previewId: randomUUID() };
    await previewTransfer(owner, principal, competingPlan);
    server = http.createServer((request, response) => {
      request.route = { path: '/api/pilot/synthetic-transfer-fixture' };
      requestEvidence(request, response, () => {
        applyRequestTransfer(owner, principal, plan, 'trace-key').then(
          result => response.end(JSON.stringify(result)),
          () => { response.statusCode = 409; response.end('{}'); });
      });
    });
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const forged = randomUUID();
    const invoke = () => new Promise((resolve, reject) => {
      const request = http.request({ method: 'POST', host: '127.0.0.1', port: server.address().port,
        headers: { 'X-Request-Id': forged, 'X-Correlation-Id': forged } }, response => {
        let body = '';
        response.on('data', chunk => body += chunk);
        response.on('end', () => resolve({ id: response.headers['x-request-id'], status: response.statusCode, body }));
        response.on('error', reject);
      });
      request.on('error', reject);
      request.setTimeout(5000, () => request.destroy(Error('Fixture request timeout')));
      request.end();
    });
    const counts = () => db.$queryRaw`SELECT
      (SELECT count(*)::int FROM saures_transfer_dev.audit) AS audit,
      (SELECT count(*)::int FROM saures_transfer_dev.receipt) AS receipt,
      (SELECT count(*)::int FROM saures_core_dev.outbox WHERE aggregate_id=${plan.previewId}) AS event`;
    const failed = await invoke();
    assert.equal(failed.status, 409);
    assert.equal(controls.receiptFaults, 1);
    assert.deepEqual(await counts(), [{ audit: 0, receipt: 0, event: 0 }]);
    assert.deepEqual(await db.$queryRaw`SELECT owner_id,version FROM saures_transfer_dev.task WHERE id='trace-task'`,
      [{ owner_id: 'source', version: 1 }]);

    controls.failReceipt = false;
    // Concurrent HTTP attempts must serialize on the same receipt key.
    const attempts = await Promise.all([invoke(), invoke()]);
    for (const attempt of attempts) {
      assert.equal(attempt.status, 200);
      assert.deepEqual(JSON.parse(attempt.body), { status: 'applied', count: 1 });
    }
    const [winner] = await db.$queryRaw`SELECT correlation_id FROM saures_core_dev.outbox
      WHERE aggregate_id=${plan.previewId}`;
    const applied = attempts.find(attempt => attempt.id === winner.correlation_id);
    assert(applied, 'Persisted correlation must belong to a successful concurrent attempt');
    const repeated = attempts.find(attempt => attempt !== applied);
    const replay = await invoke();
    assert.equal(replay.status, 200);
    assert.deepEqual(JSON.parse(replay.body), { status: 'applied', count: 1 });
    for (const id of [failed.id, applied.id, repeated.id, replay.id]) {
      assert.match(id, /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/);
    }
    assert.equal(new Set([forged, failed.id, applied.id, repeated.id, replay.id]).size, 5);
    assert.deepEqual(await counts(), [{ audit: 1, receipt: 1, event: 1 }]);
    const [persisted] = await db.$queryRaw`SELECT o.event_id,o.correlation_id,a.correlation_id AS audit_id,o.state
      FROM saures_core_dev.outbox o JOIN saures_transfer_dev.audit a ON a.event_id=o.event_id
      WHERE o.aggregate_id=${plan.previewId}`;
    assert.equal(persisted.correlation_id, applied.id);
    assert.equal(persisted.audit_id, applied.id);
    assert.equal(persisted.state, 'pending');
    assert.deepEqual(await db.$queryRaw`SELECT owner_id,version,author FROM saures_transfer_dev.task WHERE id='trace-task'`,
      [{ owner_id: 'recipient', version: 2, author: 'original' }]);

    // A different valid preview and receipt key cannot move the same stale version.
    assert.deepEqual(await applyTransfer(owner, principal, competingPlan, 'competing-key'),
      { status: 'conflict', unresolved: ['trace-task'] });
    assert.deepEqual(await counts(), [{ audit: 1, receipt: 1, event: 1 }]);
    assert.deepEqual(await db.$queryRaw`SELECT count(*)::int AS count FROM saures_core_dev.outbox
      WHERE aggregate_id=${competingPlan.previewId}`, [{ count: 0 }]);

    // Simulate inconsistent persisted metadata; a replay must not report success.
    assert.equal(await db.$executeRaw`UPDATE saures_transfer_dev.receipt SET count=2
      WHERE scope=${principal.scope} AND actor=${principal.actorId} AND key='trace-key'`, 1);
    try {
      assert.equal((await invoke()).status, 409);
      assert.deepEqual(await counts(), [{ audit: 1, receipt: 1, event: 1 }]);
    } finally {
      assert.equal(await db.$executeRaw`UPDATE saures_transfer_dev.receipt SET count=1
        WHERE scope=${principal.scope} AND actor=${principal.actorId} AND key='trace-key'`, 1);
    }
    const restored = await invoke();
    assert.equal(restored.status, 200);
    assert.deepEqual(JSON.parse(restored.body), { status: 'applied', count: 1 });

    await db.$executeRaw`UPDATE saures_transfer_dev.authority SET active=false WHERE actor='hr'`;
    assert.equal((await invoke()).status, 409);
    assert.deepEqual(await counts(), [{ audit: 1, receipt: 1, event: 1 }]);
    const worker = new InternalOutboxWorker(db, new Map([['organization.transfer.completed', {
      id: 'fixture-transfer-projection', schemaVersion: 1,
      async apply(tx, event) {
        assert.equal(event.event_id, persisted.event_id);
        assert.equal(event.correlation_id, applied.id);
        await tx.$executeRaw`INSERT INTO saures_core_dev.synthetic_effect(event_id) VALUES (${event.event_id}::uuid)`;
      },
    }]]));
    try {
      assert.equal(await worker.runOnce(), true);
      const [done] = await db.$queryRaw`SELECT state,
        (SELECT count(*)::int FROM saures_core_dev.consumer_receipt WHERE event_id=${persisted.event_id}::uuid) AS receipt,
        (SELECT count(*)::int FROM saures_core_dev.synthetic_effect WHERE event_id=${persisted.event_id}::uuid) AS effect
        FROM saures_core_dev.outbox WHERE event_id=${persisted.event_id}::uuid`;
      assert.deepEqual(done, { state: 'done', receipt: 1, effect: 1 });
      assert.deepEqual(coreEventTraces().recent.filter(row => row.eventId === persisted.event_id), [{
        eventId: persisted.event_id, correlationId: applied.id, causationId: null,
        leaseGeneration: '1', outcome: 'committed',
      }]);
      assert.equal(await worker.runOnce(), false);
    } finally { await worker.stop(); }
    const trace = requestTraces().recent.find(row => row.requestId === applied.id);
    assert(trace && trace.database.operations > 0);
    assert(!JSON.stringify(requestTraces()).includes(forged));
  } finally {
    if (server) { server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
    await db.$disconnect();
  }
});
