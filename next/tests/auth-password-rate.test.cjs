const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const ts = require('typescript');
require('reflect-metadata');

// Exercise the real controller and limiter without depending on a compiled API
// or connecting to a database. The fixture emulates only the reservation SQL.
const previousLoader = require.extensions['.ts'];
require.extensions['.ts'] = (module, filename) => {
  const { outputText, diagnostics } = ts.transpileModule(fs.readFileSync(filename, 'utf8'), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
      experimentalDecorators: true, emitDecoratorMetadata: true, esModuleInterop: true },
    reportDiagnostics: true,
  });
  assert.deepEqual(diagnostics, []);
  module._compile(outputText, filename);
};
let AuthController, passwordHash, limitRequests;
try {
  ({ AuthController } = require('../apps/api/src/auth.ts'));
  ({ passwordHash } = require('../packages/core/index.ts'));
  ({ limitRequests } = require('../apps/api/src/auth-rate-limit.ts'));
} finally {
  if (previousLoader) require.extensions['.ts'] = previousLoader;
  else delete require.extensions['.ts'];
}

const current = 'Synthetic-original-password';
const replacement = 'Synthetic-replacement-password';
const credential = passwordHash(current);
const request = (user, source, session = 'one') => ({
  actor: { id: BigInt(user), name: 'Synthetic account', role: 'manager' },
  digest: session, socket: { remoteAddress: source }, headers: { 'x-forwarded-for': '192.0.2.1' },
});
const doesReject = (operation, status) => assert.rejects(operation, error => error.getStatus?.() === status);

function fixture() {
  const buckets = new Map();
  let minute = 1;
  let reads = 0;
  const tx = { $queryRaw: async (sql, bucket, limit) => {
    assert.match(sql.join('?'), /INSERT INTO pilot_auth_rate_limits/);
    assert.match(bucket, /^[a-f0-9]{64}$/);
    const active = buckets.get(bucket);
    if (active?.minute === minute && active.attempts >= limit) return [];
    const attempts = active?.minute === minute ? active.attempts + 1 : 1;
    buckets.set(bucket, { minute, attempts });
    return [{ attempts }];
  } };
  const db = {
    pilotCredential: { findUnique: async () => { reads++; return { digest: credential }; } },
    $transaction: operation => operation(tx),
    $executeRaw: async () => 0,
  };
  return { db, reads: () => reads, nextWindow: () => { minute++; } };
}

test('password verification has a shared account budget across peers and sessions', async () => {
  const previous = process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY;
  const oldMode = process.env.SAURES_SYNTHETIC_AUTH;
  process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY = 'ab'.repeat(32);
  process.env.SAURES_SYNTHETIC_AUTH = '0';
  try {
    const { db, reads, nextWindow } = fixture();
    const first = new AuthController(db);
    const second = new AuthController(db);
    const wrong = { current_password: 'wrong', new_password: replacement };
    await doesReject(() => first.password(request(1, '127.0.0.1'), {
      current_password: current, new_password: current,
    }), 400);
    assert.equal(reads(), 0);
    for (let i = 0; i < 8; i++) {
      const controller = i % 2 === 0 ? first : second;
      await doesReject(() => controller.password(request(1, `192.0.2.${i+1}`, String(i)), wrong), 401);
    }
    await doesReject(() => second.password(request(1, '198.51.100.1', 'fresh'), wrong), 429);
    await doesReject(() => first.password(request(1, '198.51.100.2'), {
      current_password: current, new_password: replacement,
    }), 429);
    assert.equal(reads(), 8, 'blocked attempts must not read or verify a credential');
    await doesReject(() => first.password(request(2, '192.0.2.1'), wrong), 401);
    assert.equal(reads(), 9);
    nextWindow();
    await doesReject(() => second.password(request(1, '192.0.2.1'), wrong), 401);
    assert.equal(reads(), 10);
  } finally {
    if (previous === undefined) delete process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY;
    else process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY = previous;
    if (oldMode === undefined) delete process.env.SAURES_SYNTHETIC_AUTH;
    else process.env.SAURES_SYNTHETIC_AUTH = oldMode;
  }
});

test('password operation caps individual sources without constraining login', async () => {
  const previous = process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY;
  process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY = 'cd'.repeat(32);
  try {
    const { db } = fixture();
    const peer = request(1, '192.0.2.10');
    for (let i = 0; i < 50; i++) await limitRequests(db, 'password', String(i), peer);
    await doesReject(() => limitRequests(db, 'password', '51', peer), 429);
    await limitRequests(db, 'login', 'synthetic', peer);
    await limitRequests(db, 'password', '51', request(51, '192.0.2.11'));
  } finally {
    if (previous === undefined) delete process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY;
    else process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY = previous;
  }
});
