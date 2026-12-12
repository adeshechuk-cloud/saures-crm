const assert = require('node:assert/strict');
const { test } = require('node:test');
const { HealthService } = require('../dist/api/apps/api/src/health');

test('database failures and foreign markers leave liveness intact and readiness generic', async () => {
  for (const findUnique of [
    async () => { throw new Error('confidential database configuration'); },
    async () => ({ value: 'production' }),
    async () => null,
  ]) {
    const service = new HealthService({ meta: { findUnique } }, {draining:false});
    assert.deepEqual(service.live(), { ok: true });
    await assert.rejects(service.ready(), error => {
      assert.equal(error.getStatus(), 503);
      assert.equal(error.message, 'База данных недоступна');
      return true;
    });
  }
});

test('Core schema incompatibility fails readiness without leaking diagnostics', async () => {
  const db = { meta: { findUnique: async () => ({ value: 'demo' }) } };
  const outbox = { draining: false, verifyReady: async () => { throw new Error('core schema mismatch'); } };
  const service = new HealthService(db, outbox);
  await assert.rejects(service.ready(), error => {
    assert.equal(error.getStatus(), 503);
    assert.equal(error.message, 'База данных недоступна');
    return true;
  });
  outbox.verifyReady = async () => undefined;
  assert.deepEqual(await service.ready(), { ok: true });
});
