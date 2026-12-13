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
  const outcome = await applyTransfer(f.owner, principal, preview.plan, 'request-1');
  assert.deepEqual(outcome, { status: 'applied', count: 2 });
  assert.deepEqual(await applyTransfer(f.owner, principal, {
    ...preview.plan, items: [...preview.plan.items].reverse(),
  }, 'request-1'), outcome);
  assert.deepEqual(f.state().records.map(item => [item.ownerId, item.authorId, item.version]), [
    ['recipient', 'original', 2], ['recipient', 'original', 5],
  ]);
  assert.equal(f.state().audit.length, 1);
  assert.equal(f.state().receipts.size, 1);
  assert.deepEqual(f.state().events, [{
    kind: 'organization.transfer.completed', scope: 'dept-a', domain: 'tasks', previewId: 'preview-a', count: 2,
  }]);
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

test('inactive or foreign recipients and revoked sessions do not commit', async () => {
  for (const change of [
    f => { f.people.get('recipient').active = false; },
    f => { f.people.get('recipient').scope = 'foreign'; },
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
