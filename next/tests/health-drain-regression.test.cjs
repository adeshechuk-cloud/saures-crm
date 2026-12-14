const assert = require('node:assert/strict');
const { test } = require('node:test');
const { HealthService } = require('../dist/api/apps/api/src/health');

test('readiness rejects draining before querying the database', async () => {
  let databaseCalls = 0;
  let outboxCalls = 0;
  const service = new HealthService(
    { meta: { findUnique: async () => { databaseCalls++; return { value: 'demo' }; } } },
    { draining: true, verifyReady: async () => { outboxCalls++; } },
  );

  assert.deepEqual(service.live(), { ok: true });
  await assert.rejects(service.ready(), error => {
    assert.equal(error.getStatus(), 503);
    assert.equal(error.message, 'Приложение завершает работу');
    return true;
  });
  assert.equal(databaseCalls, 0);
  assert.equal(outboxCalls, 0);
});

test('readiness rechecks draining after asynchronous outbox verification', async () => {
  let finishVerification;
  const verification = new Promise(resolve => { finishVerification = resolve; });
  const outbox = { draining: false, verifyReady: async () => verification };
  const service = new HealthService(
    { meta: { findUnique: async () => ({ value: 'demo' }) } }, outbox,
  );

  const readiness = service.ready();
  await new Promise(resolve => setImmediate(resolve));
  outbox.draining = true;
  finishVerification();

  await assert.rejects(readiness, error => {
    assert.equal(error.getStatus(), 503);
    assert.equal(error.message, 'База данных недоступна');
    return true;
  });
});
