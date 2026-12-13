const assert = require('node:assert/strict');
const { test } = require('node:test');
const { changeSyntheticSetting, syntheticMaintenanceAdmits } = require('../dist/core/synthetic-administration.js');

const context = { actor: { id: 1n, name: 'synthetic admin', role: 'admin' }, correlationId: 'case-1' };

function fixture(authorize = async request => request.actor) {
  const history = [{ version: 1, maintenance: false, syntheticAuditDashboard: false }];
  const audits = [];
  return {
    history, audits,
    store: { transaction: work => work({
      authorize,
      async load() { return history.at(-1); },
      async commit(expectedVersion, next, audit) {
        if (history.at(-1).version !== expectedVersion) return false;
        history.push(next);
        audits.push(audit);
        return true;
      },
    }) },
  };
}

test('only a current authorization may change an explicit synthetic setting', async () => {
  const revoked = fixture(async () => null);
  const demoted = fixture(async () => ({ ...context.actor, role: 'manager' }));
  const foreign = fixture(async () => ({ ...context.actor, id: 2n }));
  for (const test of [revoked, demoted, foreign]) {
    await assert.rejects(changeSyntheticSetting(test.store, context, 1, 'maintenance', true), /unavailable/);
    assert.equal(test.audits.length, 0);
  }
  const authorized = fixture();
  for (const key of ['externalDispatch', 'liveModelTransport', 'role', 'customField', '__proto__']) {
    await assert.rejects(changeSyntheticSetting(authorized.store, context, 1, key, true), /Invalid/);
  }
  assert.equal(authorized.history.length, 1);
});

test('concurrent changes for the same version retain history and a single audit for the winner', async () => {
  const f = fixture();
  const results = await Promise.allSettled([
    changeSyntheticSetting(f.store, context, 1, 'maintenance', true),
    changeSyntheticSetting(f.store, context, 1, 'syntheticAuditDashboard', true),
  ]);
  assert.equal(results.filter(result => result.status === 'fulfilled').length, 1);
  assert.match(results.find(result => result.status === 'rejected').reason.message, /version conflict/);
  assert.deepEqual(f.history.map(revision => revision.version), [1, 2]);
  assert.equal(f.history[0].maintenance, false);
  assert.equal(f.history[0].syntheticAuditDashboard, false);
  assert.equal(f.audits.length, 1);
  assert.deepEqual(f.audits[0], {
    action: f.history[1].maintenance ? 'maintenance' : 'syntheticAuditDashboard',
    actorId: '1', correlationId: 'case-1', fromVersion: 1, toVersion: 2, value: true,
  });
});

test('synthetic maintenance preserves inspection and blocks domain mutations', () => {
  assert.equal(syntheticMaintenanceAdmits(false, 'domain-write'), true);
  assert.equal(syntheticMaintenanceAdmits(true, 'domain-write'), false);
  assert.equal(syntheticMaintenanceAdmits(true, 'inspection'), true);
  assert.equal(syntheticMaintenanceAdmits(true, 'maintenance-control'), true);
  assert.equal(syntheticMaintenanceAdmits(false, 'unexpected'), false);
});
