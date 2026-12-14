const assert = require('node:assert/strict');
const { test } = require('node:test');
const { registerSyntheticIncident, readSyntheticIncident, changeSyntheticIncident } = require('../dist/core/synthetic-incident-store.js');

const context = { actorId: 'operator', scope: 'security-a', session: 'synthetic-session', correlationId: 'c4010000-0000-4000-8000-000000000001' };
const initial = 'a'.repeat(64), outcome = 'b'.repeat(64);
const command = { id: 'incident-1', severity: 'high', systems: ['auth', 'db'], eventSha256: initial };
const triage = { expectedVersion: 1, state: 'TRIAGED', responsePlan: 'private response plan' };

function fixture() {
  let state = { records: new Map(), audits: [], notices: [] };
  let pending = Promise.resolve();
  const controls = {
    access: { actorId: context.actorId, scope: context.scope, mayRead: true, mayRespond: true, mayContain: true },
    hashes: new Set([initial, outcome]), failNotice: false, rejectCas: false,
  };
  const key = (scope, id) => JSON.stringify([scope, id]);
  const store = { transaction(work) {
    const run = pending.then(async () => {
      const next = structuredClone(state);
      function persist(row, audit, notice) {
        next.records.set(key(row.scope, row.id), structuredClone(row));
        next.audits.push(structuredClone(audit));
        if (controls.failNotice) throw Error('Notice write fault');
        next.notices.push(structuredClone(notice));
        return true;
      }
      const result = await work({
        async authorize(ctx) { return ctx.session === context.session ? controls.access : null; },
        async mayReadEvidence(ctx, hash) { return ctx.scope === context.scope && controls.hashes.has(hash); },
        async load(scope, id) { return next.records.get(key(scope, id)) ?? null; },
        async insert(row, audit, notice) {
          return !next.records.has(key(row.scope, row.id)) && persist(row, audit, notice);
        },
        async replace(expected, row, audit, notice) {
          return !controls.rejectCas && next.records.get(key(row.scope, row.id))?.version === expected && persist(row, audit, notice);
        },
      });
      state = next;
      return structuredClone(result);
    });
    pending = run.catch(() => {});
    return run;
  } };
  return { store, controls, state: () => state };
}

test('register, transition and review persist revision, audit and only redacted notices', async () => {
  const f = fixture();
  assert.deepEqual(await registerSyntheticIncident(f.store, context, command), { incidentId: command.id, state: 'OPEN', version: 1 });
  await assert.rejects(registerSyntheticIncident(f.store, context, command), /registration conflict/);
  await changeSyntheticIncident(f.store, context, command.id, triage);
  await changeSyntheticIncident(f.store, context, command.id, { expectedVersion: 2, state: 'CONTAINED' });
  await changeSyntheticIncident(f.store, context, command.id, {
    expectedVersion: 3, state: 'RESOLVED', resolution: 'private result', evidenceSha256: outcome,
  });
  await changeSyntheticIncident(f.store, context, command.id, { expectedVersion: 4, state: 'REVIEWED' });
  const row = await readSyntheticIncident(f.store, context, command.id);
  assert.equal(row.state, 'REVIEWED');
  assert.equal(row.version, 5);
  assert.deepEqual(row.evidence, [initial, outcome]);
  assert.equal(row.resolution, 'private result');
  assert.deepEqual(f.state().audits.map(a => [a.fromVersion, a.toVersion]), [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5]]);
  assert.deepEqual(f.state().audits.map(a => [a.fromState, a.toState]), [
    [null, 'OPEN'], ['OPEN', 'TRIAGED'], ['TRIAGED', 'CONTAINED'], ['CONTAINED', 'RESOLVED'], ['RESOLVED', 'REVIEWED'],
  ]);
  assert(f.state().audits.every(a => a.correlationId === context.correlationId && a.actorId === context.actorId));
  assert.deepEqual(f.state().notices, ['OPEN', 'TRIAGED', 'CONTAINED', 'RESOLVED', 'REVIEWED'].map(state => ({ incidentId: command.id, state })));
  assert(!JSON.stringify(f.state().notices).includes('private'));
  assert(!JSON.stringify(f.state().audits).includes(initial));
});

test('scope, current session, strict grants and evidence ACL gate registration, reads and writes', async () => {
  const f = fixture();
  f.controls.hashes.delete(initial);
  await assert.rejects(registerSyntheticIncident(f.store, context, command), /evidence access denied/);
  f.controls.hashes.add(initial);
  await registerSyntheticIncident(f.store, context, command);
  const authorized = { ...f.controls.access };
  for (const bad of [null, { ...authorized, actorId: 'other' }, { ...authorized, scope: 'other' }, { ...authorized, mayRead: 'true' }]) {
    f.controls.access = bad;
    await assert.rejects(readSyntheticIncident(f.store, context, command.id), /access denied/);
    await assert.rejects(changeSyntheticIncident(f.store, context, command.id, triage), /access denied/);
  }
  f.controls.access = { ...authorized, mayRespond: 'true' };
  await assert.rejects(changeSyntheticIncident(f.store, context, command.id, triage), /access denied/);
  f.controls.access = authorized;
  await assert.rejects(readSyntheticIncident(f.store, { ...context, scope: 'foreign' }, command.id), /access denied/);
  await assert.rejects(readSyntheticIncident(f.store, { ...context, session: 'revoked' }, command.id), /access denied/);
  f.controls.hashes.delete(initial);
  assert.deepEqual((await readSyntheticIncident(f.store, context, command.id)).evidence, []);
  f.controls.hashes.delete(outcome);
  await assert.rejects(changeSyntheticIncident(f.store, context, command.id, { ...triage, evidenceSha256: outcome }), /evidence access denied/);
  await changeSyntheticIncident(f.store, context, command.id, triage);
  f.controls.access = { ...authorized, mayContain: 1 };
  await assert.rejects(changeSyntheticIncident(f.store, context, command.id, { expectedVersion: 2, state: 'CONTAINED' }), /access denied/);
  assert.equal(f.state().audits.length, 2);
});

test('competing revisions and faulted notification writes do not leave partial changes', async () => {
  const f = fixture();
  f.controls.failNotice = true;
  await assert.rejects(registerSyntheticIncident(f.store, context, command), /Notice write fault/);
  assert.equal(f.state().records.size, 0);
  assert.equal(f.state().audits.length, 0);
  f.controls.failNotice = false;
  await registerSyntheticIncident(f.store, context, command);
  const results = await Promise.allSettled([
    changeSyntheticIncident(f.store, context, command.id, triage),
    changeSyntheticIncident(f.store, context, command.id, { ...triage, responsePlan: 'another plan' }),
  ]);
  assert.equal(results.filter(r => r.status === 'fulfilled').length, 1);
  assert.match(results.find(r => r.status === 'rejected').reason.message, /version conflict/);
  const next = { expectedVersion: 2, state: 'CONTAINED' };
  f.controls.rejectCas = true;
  await assert.rejects(changeSyntheticIncident(f.store, context, command.id, next), /version conflict/);
  f.controls.rejectCas = false;
  f.controls.failNotice = true;
  await assert.rejects(changeSyntheticIncident(f.store, context, command.id, next), /Notice write fault/);
  assert.equal((await readSyntheticIncident(f.store, context, command.id)).version, 2);
  assert.equal(f.state().audits.length, 2);
  assert.equal(f.state().notices.length, 2);
});

test('invalid registration and transition payloads are rejected before database access', async () => {
  const store = { transaction() { assert.fail('Unexpected transaction'); } };
  for (const invalid of [null, { ...command, severity: 'unknown' }, { ...command, systems: [] },
    { ...command, systems: ['db', 'db'] }, { ...command, eventSha256: 123 }]) {
    await assert.rejects(registerSyntheticIncident(store, context, invalid), /Invalid incident/);
  }
  for (const invalid of [null, { ...triage, expectedVersion: 0 }, { ...triage, state: null },
    { ...triage, responsePlan: 42 }, { ...triage, evidenceSha256: [initial] }]) {
    await assert.rejects(changeSyntheticIncident(store, context, command.id, invalid), /Invalid incident/);
  }
  await assert.rejects(readSyntheticIncident(store, { ...context, correlationId: 'bad' }, command.id), /Invalid incident context/);
});

test('corrupt or foreign persisted rows and non-boolean write acknowledgements fail closed', async () => {
  const f = fixture();
  await registerSyntheticIncident(f.store, context, command);
  for (const corrupt of [row => ({ ...row, scope: 'foreign' }), row => ({ ...row, id: 'foreign' }),
    row => ({ ...row, version: 0 }), row => ({ ...row, state: null }), row => ({ ...row, evidence: ['invalid'] })]) {
    const store = { transaction: work => f.store.transaction(tx => work({ ...tx, async load(...args) {
      return corrupt(await tx.load(...args));
    } })) };
    await assert.rejects(readSyntheticIncident(store, context, command.id), /unavailable|Invalid persisted/);
    await assert.rejects(changeSyntheticIncident(store, context, command.id, triage), /unavailable|Invalid persisted/);
  }
  const store = { transaction: work => f.store.transaction(tx => work({ ...tx, async replace(...args) {
    await tx.replace(...args);
    return 'true';
  } })) };
  await assert.rejects(changeSyntheticIncident(store, context, command.id, triage), /version conflict/);
  assert.equal((await readSyntheticIncident(f.store, context, command.id)).version, 1);
  assert.equal(f.state().audits.length, 1);
  assert.equal(f.state().notices.length, 1);
});
