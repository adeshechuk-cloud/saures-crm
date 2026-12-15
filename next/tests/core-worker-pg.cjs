const assert = require('node:assert/strict');
const { test } = require('node:test');
const { Database, requireDemo } = require('../dist/api/apps/api/src/db');
const { coreEventTraces } = require('../dist/api/apps/api/src/core-event-evidence');
const { InternalOutboxWorker } = require('../dist/api/apps/api/src/internal-outbox-worker');

const firstEvent = '30000000-0000-4000-8000-000000000001';
const failedEvent = '30000000-0000-4000-8000-000000000002';
const externalEvent = '30000000-0000-4000-8000-000000000003';

test('live Core worker drains, rolls back failed effects and leaves external work untouched', async () => {
  requireDemo();
  const db = new Database();
  await db.$connect();
  try {
    async function enqueue(id, type, delivery) {
      await db.$executeRaw`
        INSERT INTO saures_core_dev.outbox
          (event_id,event_type,schema_version,aggregate_id,aggregate_version,correlation_id,payload,delivery)
        VALUES (${id}::uuid,${type},1,'worker-fixture',1,${id}::uuid,'{}',${delivery})`;
    }
    async function effect(tx, event) {
      await tx.$executeRaw`
        INSERT INTO saures_core_dev.synthetic_effect(event_id) VALUES (${event.event_id}::uuid)`;
    }
    await enqueue(externalEvent, 'external.test', 'external');
    await enqueue(firstEvent, 'internal.test', 'internal');
    let begin;
    let proceed;
    const began = new Promise(resolve => { begin = resolve; });
    const pause = new Promise(resolve => { proceed = resolve; });
    const worker = new InternalOutboxWorker(db, new Map([['internal.test', {
      id: 'fixture-projection', schemaVersion: 1,
      async apply(tx, event) {
        await effect(tx, event);
        event.event_id = externalEvent;
        event.correlation_id = externalEvent;
        event.lease_generation = 99n;
        begin();
        await pause;
      },
    }]]));
    const running = worker.runOnce();
    await Promise.race([began, running.then(() => assert.fail('Handler did not start'))]);
    try {
      assert.equal(await worker.runOnce(), false);
      let drained = false;
      const stopping = worker.stop().then(() => { drained = true; });
      await new Promise(resolve => setImmediate(resolve));
      assert.equal(drained, false);
      proceed();
      await stopping;
      assert.equal(await running, true);
      assert.equal(await worker.runOnce(), false);
    } finally {
      proceed();
      await running;
    }

    await enqueue(failedEvent, 'internal.fault', 'internal');
    const failing = new InternalOutboxWorker(db, new Map([['internal.fault', {
      id: 'fixture-projection', schemaVersion: 1,
      async apply(tx, event) {
        await effect(tx, event);
        event.event_id = externalEvent;
        event.correlation_id = externalEvent;
        event.lease_generation = 99n;
        throw new Error('synthetic fault');
      },
    }]]));
    assert.equal(await failing.runOnce(), true);
    await failing.stop();
    assert.deepEqual(await db.$queryRaw`
      SELECT event_id,state FROM saures_core_dev.outbox
      WHERE event_id IN (${firstEvent}::uuid,${failedEvent}::uuid,${externalEvent}::uuid)
      ORDER BY event_id`, [
      {event_id: firstEvent, state: 'done'},
      {event_id: failedEvent, state: 'retry'},
      {event_id: externalEvent, state: 'pending'},
    ]);
    assert.deepEqual(await db.$queryRaw`
      SELECT event_id FROM saures_core_dev.synthetic_effect
      WHERE event_id IN (${firstEvent}::uuid,${failedEvent}::uuid)`, [{event_id: firstEvent}]);
    assert.deepEqual(await db.$queryRaw`
      SELECT event_id FROM saures_core_dev.consumer_receipt
      WHERE event_id IN (${firstEvent}::uuid,${failedEvent}::uuid)`, [{event_id: firstEvent}]);
    // Advance only this fixture's availability, without changing production backoff.
    assert.equal(await db.$executeRaw`
      UPDATE saures_core_dev.outbox SET available_at=clock_timestamp()
      WHERE event_id=${failedEvent}::uuid AND state='retry'`, 1);
    const recovering = new InternalOutboxWorker(db, new Map([['internal.fault', {
      id: 'fixture-projection', schemaVersion: 1, apply: effect,
    }]]));
    try {
      assert.equal(await recovering.runOnce(), true);
      assert.equal(await recovering.runOnce(), false);
    } finally {
      await recovering.stop();
    }
    assert.deepEqual(await db.$queryRaw`
      SELECT state,lease_generation FROM saures_core_dev.outbox WHERE event_id=${failedEvent}::uuid`,
    [{ state: 'done', lease_generation: 2n }]);
    for (const rows of [
      await db.$queryRaw`SELECT event_id FROM saures_core_dev.synthetic_effect WHERE event_id=${failedEvent}::uuid`,
      await db.$queryRaw`SELECT event_id FROM saures_core_dev.consumer_receipt WHERE event_id=${failedEvent}::uuid`,
    ]) assert.deepEqual(rows, [{ event_id: failedEvent }]);
    assert.deepEqual(coreEventTraces().recent.map(({ eventId, correlationId, leaseGeneration, outcome }) =>
      [eventId, correlationId, leaseGeneration, outcome]), [
      [firstEvent, firstEvent, '1', 'committed'],
      [failedEvent, failedEvent, '1', 'retry-transition-committed'],
      [failedEvent, failedEvent, '2', 'committed'],
    ]);
  } finally {
    await db.$disconnect();
  }
});
