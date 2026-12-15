const assert = require('node:assert/strict');
const { test } = require('node:test');
const { randomUUID } = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const ts = require('typescript');

// Compile only the touched sources; this test also runs before the full API build.
const work = fs.mkdtempSync(path.join(os.tmpdir(), 'saures-core-event-evidence-'));
let evidence, InternalOutboxWorker;
try {
  for (const name of ['core-event-evidence', 'internal-outbox-worker']) {
    const source = fs.readFileSync(path.join(__dirname, '../apps/api/src', name + '.ts'), 'utf8');
    const result = ts.transpileModule(source, {
      compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
      reportDiagnostics: true,
    });
    assert.deepEqual(result.diagnostics, []);
    fs.writeFileSync(path.join(work, name + '.js'), result.outputText);
  }
  evidence = require(path.join(work, 'core-event-evidence.js'));
  ({ InternalOutboxWorker } = require(path.join(work, 'internal-outbox-worker.js')));
} finally {
  fs.rmSync(work, { recursive: true, force: true });
}

function event() {
  return { event_id: randomUUID(), correlation_id: randomUUID(), causation_id: randomUUID(),
    lease_generation: 1n, event_type: 'core.synthetic.projection', schema_version: 1,
    payload: { secret: 'SYNTHETIC_SENTINEL' } };
}
const find = row => evidence.coreEventTraces().recent.filter(trace => trace.eventId === row.event_id);

function worker(row, { handlerFails = false, commitFails = false, retryApplied = true, retryFails = false, changeHandlerEvent = false } = {}) {
  let transactions = 0;
  const { event_id, lease_generation } = row;
  const db = {
    async $queryRaw(strings) {
      assert.match(strings.join(' '), /correlation_id, causation_id, payload/);
      return [row];
    },
    async $transaction(callback) {
      transactions++;
      const retry = transactions === 2;
      const tx = { async $queryRaw(strings, ...args) {
        assert.equal(args[0], event_id);
        assert.equal(args[2], lease_generation);
        if (strings.join(' ').includes('receive_internal')) return [{ accepted: true }];
        if (retry && retryFails) throw Error('SYNTHETIC_SENTINEL');
        return [{ applied: retry ? retryApplied : true }];
      } };
      const result = await callback(tx);
      assert.deepEqual(find(row), [], 'Trace must not claim a transaction outcome before commit');
      if (!retry && commitFails) throw Error('SYNTHETIC_SENTINEL');
      return result;
    },
  };
  return new InternalOutboxWorker(db, new Map([[row.event_type, {
    id: 'fixture', schemaVersion: 1,
    async apply(_tx, claimed) {
      if (changeHandlerEvent) Object.assign(claimed, event(), { lease_generation: 9n });
      if (handlerFails) throw Error('SYNTHETIC_SENTINEL');
    },
  }]]));
}

test('worker records the immutable correlation envelope only after commit', async () => {
  const row = event();
  assert.equal(await worker(row).runOnce(), true);
  assert.deepEqual(find(row), [{ eventId: row.event_id, correlationId: row.correlation_id,
    causationId: row.causation_id, leaseGeneration: '1', outcome: 'committed' }]);
});

test('failure paths never report successful business completion', async () => {
  for (const [options, expected] of [
    [{ handlerFails: true }, 'retry-transition-committed'],
    [{ commitFails: true }, 'retry-transition-committed'],
    [{ handlerFails: true, retryApplied: false }, 'lease-not-applied'],
    [{ handlerFails: true, retryFails: true }, 'retry-transition-failed'],
  ]) {
    const row = event();
    const result = worker(row, options).runOnce();
    if (options.retryFails) await assert.rejects(result);
    else assert.equal(await result, true);
    assert.equal(find(row).length, 1);
    assert.equal(find(row)[0].outcome, expected);
  }
  assert(!JSON.stringify(evidence.coreEventTraces()).includes('SYNTHETIC_SENTINEL'));
});

test('bounded protected trace rejects invalid input and returns defensive copies', () => {
  const invalid = event();
  evidence.recordCoreEventTrace({ ...invalid, correlation_id: 'SYNTHETIC_SENTINEL' }, 'committed');
  evidence.recordCoreEventTrace({ ...invalid, lease_generation: -1n }, 'committed');
  assert.deepEqual(find(invalid), []);
  const first = event();
  evidence.recordCoreEventTrace(first, 'committed');
  for (let i = 0; i < evidence.CORE_EVENT_TRACE_LIMIT; i++) {
    evidence.recordCoreEventTrace(event(), 'committed');
  }
  const snapshot = evidence.coreEventTraces();
  assert.equal(snapshot.recent.length, snapshot.limit);
  assert.equal(snapshot.scope, 'process-local');
  assert.deepEqual(find(first), []);
  snapshot.recent[0].outcome = 'tampered';
  assert.equal(evidence.coreEventTraces().recent[0].outcome, 'committed');
});

test('handler changes cannot alter completion, retry or trace identity', async () => {
  for (const handlerFails of [false, true]) {
    const row = event();
    assert.equal(await worker(row, { changeHandlerEvent: true, handlerFails }).runOnce(), true);
    assert.deepEqual(find(row), [{
      eventId: row.event_id, correlationId: row.correlation_id, causationId: row.causation_id,
      leaseGeneration: '1', outcome: handlerFails ? 'retry-transition-committed' : 'committed',
    }]);
  }
});
