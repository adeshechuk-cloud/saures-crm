const assert = require('node:assert/strict');
const {test} = require('node:test');
const {
  applySyntheticRoleChange, previewSyntheticRoleChange, syntheticPermissionAllowed,
} = require('../dist/core/synthetic-rbac.js');

const admin = {id: 1n, name: 'Security operator', role: 'admin'};
const backup = {id: 2n, name: 'Reviewer', role: 'admin'};
const viewer = {id: 3n, name: 'Viewer', role: 'viewer'};
const scope = 'synthetic-sales';
const ctx = {actor: admin, correlationId: 'request-1'};

function fixture() {
  let policy = {
    version: 4,
    roles: [
      {id: 'lead', scope, permissions: ['security.roles.manage']},
      {id: 'backup', scope, permissions: ['security.roles.manage']},
      {id: 'viewer', scope, permissions: ['orders.read']},
      {id: 'foreign', scope: 'synthetic-service', permissions: ['orders.read']},
      {id: 'viewer', scope: 'synthetic-service', permissions: ['documents.read']},
      {id: 'lead', scope: 'synthetic-service', permissions: ['security.roles.manage']},
    ],
    principals: [admin, backup, viewer].map(actor => ({id: String(actor.id), role: actor.role, active: true})),
    assignments: [
      {principalId: '1', roleId: 'lead', scope}, {principalId: '2', roleId: 'backup', scope},
      {principalId: '3', roleId: 'viewer', scope},
    ],
  };
  const audit = [];
  let sessionActive = true;
  return {
    audit, current: () => policy, revoke: () => { sessionActive = false; },
    deactivateBackup() {
      policy = {...policy, version: policy.version + 1,
        principals: policy.principals.map(user => user.id === '2' ? {...user, active: false} : user)};
    },
    transaction(run) {
      return run({
        authorize: async ctx => sessionActive ? ctx.actor : null,
        load: async () => policy,
        commit: async (expected, next, record) => {
          if (policy.version !== expected) return false;
          policy = next;
          audit.push(record);
          return true;
        },
      });
    },
  };
}

function revision(roleId = 'viewer', permissions = ['orders.export', 'orders.read']) {
  return {roleId, scope, expectedVersion: 4, permissions};
}

test('scoped preview applies with exact audit and invalidates old cache', async () => {
  const store = fixture();
  const plan = await previewSyntheticRoleChange(store, ctx, revision());
  assert.deepEqual(plan.granted, ['orders.export']);
  assert.equal(plan.affectedPrincipals, 1);
  assert.equal(store.current().version, 4);
  assert.deepEqual(store.audit, []);
  const applied = await applySyntheticRoleChange(store, {...ctx, correlationId: 'request-2'},
    revision('viewer', ['orders.read', 'orders.export']), plan.previewHash);
  assert.equal(applied.newVersion, 5);
  assert.equal(applied.correlationId, 'request-2');
  assert.deepEqual(store.audit, [applied]);
  assert.equal(syntheticPermissionAllowed(store.current(), viewer, scope, 'orders.export', 5), true);
  assert.equal(syntheticPermissionAllowed(store.current(), viewer, scope, 'orders.export', 4), false);
  assert.equal(syntheticPermissionAllowed(store.current(), viewer, 'synthetic-service', 'orders.export', 5), false);
  assert.equal(syntheticPermissionAllowed(store.current(), viewer, 'synthetic-service', 'documents.read', 5), false);
  assert.equal(syntheticPermissionAllowed(store.current(), admin, scope, 'documents.read', 5), false);
});

test('self escalation, uncatalogued permissions, unauthorized actors and foreign scopes are rejected', async () => {
  const store = fixture();
  await assert.rejects(() => previewSyntheticRoleChange(store, ctx,
    revision('lead', ['security.roles.manage', 'documents.read'])), /own permissions/);
  await assert.rejects(() => previewSyntheticRoleChange(store, ctx, revision('viewer', ['orders.write'])),
    /Invalid permission set/);
  await assert.rejects(() => previewSyntheticRoleChange(store, ctx, revision('viewer', Array(1))),
    /Invalid permission set/);
  await assert.rejects(() => previewSyntheticRoleChange(store, {...ctx, actor: viewer}, revision()), /unavailable/);
  await assert.rejects(() => previewSyntheticRoleChange(store, ctx,
    {...revision('foreign'), scope: 'synthetic-service'}), /unavailable/);
  assert.deepEqual(store.audit, []);
});

test('stale preview, removal of last administrator, and revoked session are rejected', async () => {
  const store = fixture();
  const demotion = revision('lead', []);
  const preview = await previewSyntheticRoleChange(store, ctx, demotion);
  store.deactivateBackup();
  await assert.rejects(() => applySyntheticRoleChange(store, ctx, demotion, preview.previewHash), /version conflict/);
  await assert.rejects(() => previewSyntheticRoleChange(store, ctx, {...demotion, expectedVersion: 5}),
    /last active administrator/);
  store.revoke();
  await assert.rejects(() => applySyntheticRoleChange(store, ctx, demotion, preview.previewHash), /unavailable/);
  assert.deepEqual(store.audit, []);
});

test('empty correlation, duplicate grants, and inactive principals fail closed', async () => {
  const store = fixture();
  await assert.rejects(() => previewSyntheticRoleChange(store, {...ctx, correlationId: ''}, revision()),
    /unavailable/);
  await assert.rejects(() => previewSyntheticRoleChange(store, ctx,
    revision('viewer', ['orders.read', 'orders.read'])), /Invalid permission set/);
  store.deactivateBackup();
  assert.equal(syntheticPermissionAllowed(store.current(), backup, scope,
    'security.roles.manage', store.current().version), false);
  assert.deepEqual(store.audit, []);
});

test('preview is bound to actor and diff; exactly one concurrent CAS updates policy and audit', async () => {
  const store = fixture();
  const desired = revision();
  const plan = await previewSyntheticRoleChange(store, ctx, desired);
  await assert.rejects(() => applySyntheticRoleChange(store, {...ctx, actor: backup}, desired, plan.previewHash),
    /preview conflict/);
  await assert.rejects(() => applySyntheticRoleChange(store, ctx, revision('viewer', ['documents.read']), plan.previewHash),
    /preview conflict/);
  const outcomes = await Promise.allSettled([
    applySyntheticRoleChange(store, ctx, desired, plan.previewHash),
    applySyntheticRoleChange(store, ctx, desired, plan.previewHash),
  ]);
  assert.deepEqual(outcomes.map(outcome => outcome.status).sort(), ['fulfilled', 'rejected']);
  assert.equal(store.current().version, 5);
  assert.equal(store.audit.length, 1);
});

test('ambiguous roles in a scope deny permission reads and role revisions', async () => {
  const original = fixture().current();
  const policy = { ...original, roles: [
    ...original.roles, { id: 'viewer', scope, permissions: ['orders.export'] },
  ] };
  assert.equal(syntheticPermissionAllowed(policy, viewer, scope, 'orders.export', 4), false);
  assert.equal(syntheticPermissionAllowed(policy, viewer, scope, 'orders.read', 4), false);
  const store = {
    transaction: run => run({
      authorize: async () => admin,
      load: async () => policy,
      commit: async () => assert.fail('Ambiguous role policy must not be written'),
    }),
  };
  await assert.rejects(previewSyntheticRoleChange(store, ctx, revision()), /Role unavailable/);
  await assert.rejects(applySyntheticRoleChange(store, ctx, revision(), 'unused'), /Role unavailable/);
});
