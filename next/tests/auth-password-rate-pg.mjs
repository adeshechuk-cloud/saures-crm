/* Targeted regression: actual staff AuthController over HTTP + disposable PostgreSQL.
   Deliberately separate from test:all-local. A newly provisioned, empty demo
   database and a unique, out-of-band marker are required before any writes. */
import assert from 'node:assert/strict';
import { createHmac, randomBytes } from 'node:crypto';
import { fork } from 'node:child_process';
import { once } from 'node:events';
import http from 'node:http';
import { Database, requireDemo } from '../dist/api/apps/api/src/db.js';
import { passwordHash, tokenHash, verifyPassword } from '../dist/api/packages/core/index.js';

const marker = process.env.SAURES_PASSWORD_RATE_FIXTURE_TOKEN;
const rateKey = process.env.SAURES_SYNTHETIC_AUTH_RATE_KEY;
const children = new Set();
const peers = ['127.0.0.2', '127.0.0.3', '127.0.0.4', '127.0.0.5'];
const accounts = [710001n, 710002n];
const token = () => randomBytes(32).toString('hex');

async function closeApi(child) {
  if (child.exitCode !== null || child.signalCode !== null) { children.delete(child); return; }
  const exit = once(child, 'exit', { signal: AbortSignal.timeout(10000) });
  try {
    if (child.connected) child.send('stop');
    const [code] = await exit;
    assert.equal(code, 0, 'Auth test process did not close normally');
  } catch (error) {
    child.kill();
    throw error;
  } finally { children.delete(child); }
}

async function startApi() {
  const child = fork(new URL('./auth-rate-instance.cjs', import.meta.url), [], {
    stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  });
  children.add(child);
  const port = await Promise.race([
    once(child, 'message', { signal: AbortSignal.timeout(20000) }).then(([value]) => value),
    once(child, 'exit').then(() => { throw Error('Auth test process failed to start'); }),
  ]);
  assert(Number.isInteger(port) && port > 0 && port < 65536, 'Unexpected Auth test port');
  return { child, port };
}

function httpStatus(port, source, session, data, forwarded = '192.0.2.1') {
  const payload = JSON.stringify(data);
  return new Promise((resolve, reject) => {
    const req = http.request({
      host: '127.0.0.1', port, localAddress: source,
      path: '/api/pilot/auth/password', method: 'POST', agent: false,
      headers: { Authorization: 'Bearer ' + session, 'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(payload), 'X-Forwarded-For': forwarded },
    }, res => { res.resume(); res.once('end', () => resolve(res.statusCode)); });
    req.once('error', reject);
    req.setTimeout(18000, () => req.destroy(Error('Auth test request timed out')));
    req.end(payload);
  });
}

async function emptyFixture(db) {
  assert.equal((await db.meta.findUnique({ where: { key: `password-rate-regression:${marker}` } }))?.value,
    'demo', 'Dedicated disposable fixture marker not found');
  const counts = await db.$queryRaw`SELECT
    (SELECT count(*)::integer FROM saures_pilot.users) AS users,
    (SELECT count(*)::integer FROM saures_pilot.pilot_credentials) AS credentials,
    (SELECT count(*)::integer FROM saures_pilot.pilot_sessions) AS sessions,
    (SELECT count(*)::integer FROM saures_pilot.pilot_auth_rate_limits) AS rates,
    (SELECT count(*)::integer FROM saures_pilot.pilot_audit) AS audit`;
  assert(Object.values(counts[0]).every(value => value === 0), 'Disposable fixture must be empty');
}

async function readyWindow(db) {
  const [{ epoch }] = await db.$queryRaw`SELECT extract(epoch FROM clock_timestamp())::double precision AS epoch`;
  const remaining = 60 - epoch % 60;
  // Avoid nondeterministic rollover of the actual PostgreSQL minute window.
  if (remaining < 22) await new Promise(resolve => setTimeout(resolve, (remaining + 0.2) * 1000));
}

async function accountAttempts(db, account) {
  const bucket = createHmac('sha256', Buffer.from(rateKey, 'hex'))
    .update(JSON.stringify(['password', 'subject', String(account)])).digest('hex');
  const [row] = await db.$queryRaw`SELECT attempts, window_started = date_trunc('minute', clock_timestamp()) AS current
    FROM saures_pilot.pilot_auth_rate_limits WHERE bucket=${bucket}`;
  assert(row?.current, 'Missing or expired account budget; repeat with a fresh fixture if the window crossed');
  return row.attempts;
}

async function main() {
  // Always keep the existing production/DSN guard authoritative. No DB
  // credentials, rate keys, fixture tokens or password hashes are logged.
  requireDemo();
  assert(/^[a-f0-9]{64}$/.test(marker ?? ''), 'Disposable fixture marker required');
  assert(/^[a-f0-9]{64}$/.test(rateKey ?? ''), 'Dedicated synthetic rate key required');
  assert(process.env.SAURES_SYNTHETIC_AUTH === '0', 'Disabled optional MFA fixture required');
  const db = new Database();
  await db.$connect();
  try {
    await emptyFixture(db);
    await db.onModuleInit();
    const current = [token(), token()];
    const replacement = [token(), token()];
    const digests = current.map(passwordHash);
    const sessions = accounts.map(() => [token(), token()]);
    await db.$transaction(async tx => {
      await tx.user.createMany({ data: accounts.map((id, i) => ({ id,
        name: `Synthetic password-rate user ${i}`, role: 'manager', active: 1n })) });
      await tx.pilotCredential.createMany({ data: accounts.map((id, i) => ({ user_id: id,
        login: `password-rate-fixture-${i}`, digest: digests[i] })) });
      await tx.pilotSession.createMany({ data: accounts.flatMap((id, i) => sessions[i].map(value => ({
        user_id: id, digest: tokenHash(value), expires_at: new Date(Date.now() + 3600000),
      }))) });
    });
    const first = await startApi();
    const second = await startApi();
    await readyWindow(db);
    const wrong = { current_password: 'synthetic-incorrect-password', new_password: replacement[0] };
    const statuses = await Promise.all(Array.from({ length: 20 }, (_, i) =>
      httpStatus(i % 2 ? first.port : second.port, peers[i % peers.length], sessions[0][i % 2], wrong,
        `192.0.2.${i+1}`)));
    assert.equal(statuses.filter(status => status === 401).length, 8, 'Wrong-password admission count');
    assert.equal(statuses.filter(status => status === 429).length, 12, 'Throttled response count');
    assert.equal(await accountAttempts(db, accounts[0]), 8, 'Persisted account attempt count');
    assert.equal(await httpStatus(second.port, '127.0.0.6', sessions[0][0], {
      current_password: current[0], new_password: replacement[0],
    }), 429, 'An already exhausted account must reject even a valid current password from a new peer');
    const unchanged = await db.pilotCredential.findUniqueOrThrow({ where: { user_id: accounts[0] } });
    assert(unchanged.digest === digests[0], 'Exhaustion changed the credential');
    assert.equal(await db.pilotSession.count({ where: { user_id: accounts[0] } }), 2);
    assert.equal(await db.pilotAudit.count({ where: { actor_id: accounts[0], action: 'credential.change' } }), 0);

    // Both accounts share one peer, but the account budget must be separate.
    assert.equal(await httpStatus(first.port, peers[0], sessions[1][0], {
      current_password: current[1], new_password: replacement[1],
    }), 200, 'Independent account could not change its valid password');
    const changed = await db.pilotCredential.findUniqueOrThrow({ where: { user_id: accounts[1] } });
    assert(verifyPassword(replacement[1], changed.digest), 'New credential verification failed');
    assert.equal(await db.pilotSession.count({ where: { user_id: accounts[1] } }), 0);
    assert.equal(await db.pilotAudit.count({ where: { actor_id: accounts[1], action: 'credential.change' } }), 1);
    assert.equal(await accountAttempts(db, accounts[1]), 1);
    assert.equal(await accountAttempts(db, accounts[0]), 8);
    console.log('Staff password HTTP/PostgreSQL: 20 concurrent requests, 8 HTTP 401, 12 HTTP 429; 2 processes, 4 peers, 2 sessions, durable account budget and independent successful account');
  } finally {
    // Cluster contents are disposable, but the harness owns only its children.
    const closed = await Promise.allSettled([...children].map(closeApi));
    await db.$disconnect();
    if (closed.some(result => result.status === 'rejected')) throw Error('Auth test process cleanup failed');
  }
}

try { await main(); }
catch (error) {
  console.error(error instanceof assert.AssertionError ? error.message : 'Staff password HTTP/PostgreSQL regression failed');
  process.exitCode = 1;
}
