import assert from 'node:assert/strict';
import { randomBytes } from 'node:crypto';
import { fork } from 'node:child_process';
import { once } from 'node:events';
import http from 'node:http';
import { AuthController } from '../dist/api/apps/api/src/auth.js';
import { bootstrapFirstAdmin } from '../dist/api/apps/api/src/auth-bootstrap.js';
import { FactorKeyring, displayFactor, totp } from '../dist/api/apps/api/src/auth-factors.js';
import { Database } from '../dist/api/apps/api/src/db.js';
import { passwordHash, tokenHash } from '../dist/api/packages/core/index.js';

const base = 'http://127.0.0.1:8790/api/pilot/';
const request = async (path, {method = 'GET', token, data} = {}) => {
  const response = await fetch(base + path, {
    method,
    headers: {
      ...(token && {Authorization: 'Bearer ' + token}),
      ...(data !== undefined && {'Content-Type': 'application/json'}),
    },
    ...(data !== undefined && {body: JSON.stringify(data)}),
    signal: AbortSignal.timeout(12000),
  });
  return {status: response.status, body: await response.json()};
};
const post = (path, data, token) => request('auth/' + path, {method: 'POST', data, token});
function statusOnly(response, expected) {
  assert.equal(response.status, expected);
  return response.body;
}
function decodeBase32(encoded) {
  let bits = 0;
  let value = 0;
  const bytes = [];
  for (const letter of encoded) {
    value = (value << 5) | 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'.indexOf(letter);
    bits += 5;
    if (bits >= 8) {
      bits -= 8;
      bytes.push((value >>> bits) & 255);
    }
  }
  return Buffer.from(bytes);
}
async function initialAdmin(login, password) {
  const setup = statusOnly(await post('login', {login, password}), 200);
  assert.equal(setup.enrollment_required, true);
  assert.equal('token' in setup, false);
  statusOnly(await request('auth/me', {token: setup.challenge}), 401);
  const step = BigInt(Math.floor(Date.now() / 30000));
  const result = statusOnly(await post('mfa/verify', {
    challenge: setup.challenge, code: totp(decodeBase32(setup.secret), step),
  }), 200);
  assert.equal(result.recovery_codes.length, 8);
  return result.token;
}

async function startSecondApi() {
  const child = fork(new URL('./auth-rate-instance.cjs', import.meta.url), [], {
    stdio: ['ignore', 'ignore', 'ignore', 'ipc'],
  });
  const port = await Promise.race([
    once(child, 'message', {signal: AbortSignal.timeout(12000)}).then(([value]) => value),
    once(child, 'exit').then(() => { throw Error('Second Auth process failed to start'); }),
  ]);
  assert.equal(typeof port, 'number');
  return {
    port,
    async close() {
      child.send('stop');
      const [code] = await once(child, 'exit', {signal: AbortSignal.timeout(12000)});
      assert.equal(code, 0);
    },
  };
}

function probeLogin(port, login, source = '127.0.0.1') {
  const payload = JSON.stringify({login, password: 'Synthetic incorrect password'});
  return new Promise((resolve, reject) => {
    const probe = http.request({
      host: '127.0.0.1', port, path: '/api/pilot/auth/login', method: 'POST', localAddress: source,
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(payload),
        'X-Forwarded-For': '192.0.2.' + Math.floor(1 + 100 * Math.random()),
        'X-Real-IP': '198.51.100.10',
      },
    }, response => {
      response.resume();
      response.on('end', () => resolve(response.statusCode));
    });
    probe.setTimeout(12000, () => probe.destroy(Error('Auth API probe timed out')));
    probe.on('error', reject);
    probe.end(payload);
  });
}

async function verifySharedRateLimit() {
  const login = 'rate-probe-' + randomBytes(4).toString('hex');
  let second = await startSecondApi();
  try {
    const remaining = 60_000 - Date.now() % 60_000;
    if (remaining < 12_000) await new Promise(resolve => setTimeout(resolve, remaining + 100));
    const replies = await Promise.all(Array.from({length: 20}, (_, i) =>
      probeLogin(i % 2 ? second.port : 8790, login)));
    assert.equal(replies.filter(code => code === 401).length, 12);
    assert.equal(replies.filter(code => code === 429).length, 8);
    await second.close();
    second = null;
    second = await startSecondApi();
    assert.equal(await probeLogin(second.port, login), 429);
    assert.equal(await probeLogin(second.port, login, '127.0.0.2'), 401);
    assert.equal(await probeLogin(second.port, 'other-' + login), 401);
  } finally {
    await second?.close();
  }
}

async function bootstrapOnEmptyFixture(db, env) {
  const url = new URL(process.env.DATABASE_URL);
  url.searchParams.set('schema', 'saures_auth_bootstrap_fixture');
  await db.$executeRaw`CREATE SCHEMA saures_auth_bootstrap_fixture`;
  const fixture = new Database({datasourceUrl: url.href});
  try {
    await fixture.$executeRaw`CREATE TABLE users (
      id bigint PRIMARY KEY, role text NOT NULL, name text NOT NULL, active bigint NOT NULL
    )`;
    await fixture.$executeRaw`CREATE TABLE pilot_credentials (
      user_id bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      login text UNIQUE NOT NULL, digest text NOT NULL
    )`;
    await fixture.$executeRaw`CREATE TABLE pilot_audit (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor_id bigint NOT NULL,
      action text NOT NULL, entity_id bigint, created_at timestamptz NOT NULL DEFAULT now()
    )`;
    await fixture.$executeRaw`CREATE TABLE pilot_auth_factors (
      user_id bigint PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      key_version text NOT NULL, encrypted_factor text NOT NULL, last_step bigint NOT NULL
    )`;
    await fixture.$executeRaw`CREATE TABLE pilot_first_admin (
      singleton boolean PRIMARY KEY CHECK (singleton), created_at timestamptz NOT NULL DEFAULT now()
    )`;

    await assert.rejects(() => fixture.$transaction(tx => bootstrapFirstAdmin(tx, {
      ...env, PILOT_BOOTSTRAP_TOKEN: randomBytes(32).toString('hex'),
    }, 'incorrect-bootstrap')), /Invalid bootstrap/);
    const start = login => fixture.$transaction(tx => bootstrapFirstAdmin(tx, env, login));
    const contenders = await Promise.allSettled([start('first-admin-one'), start('first-admin-two')]);
    assert.deepEqual(contenders.map(attempt => attempt.status).sort(), ['fulfilled', 'rejected']);
    assert.equal(await fixture.user.count(), 1);
    assert.equal(await fixture.pilotCredential.count(), 1);
    assert.equal(await fixture.pilotAudit.count(), 1);
    const [factor] = await fixture.$queryRaw`
      SELECT key_version FROM pilot_auth_factors WHERE user_id=1`;
    assert.equal(factor.key_version, env.SAURES_SYNTHETIC_AUTH_KEY_VERSION);
    await fixture.user.delete({where: {id: 1n}});
    await assert.rejects(() => start('first-admin-replay'));
    assert.equal(await fixture.user.count(), 0);
  } finally {
    await fixture.$disconnect();
    await db.$executeRaw`DROP SCHEMA saures_auth_bootstrap_fixture CASCADE`;
  }
}

const otherKey = randomBytes(32).toString('hex');
const originalKeys = JSON.parse(process.env.SAURES_SYNTHETIC_AUTH_KEYS);
const originalVersion = process.env.SAURES_SYNTHETIC_AUTH_KEY_VERSION;
const oldKeyring = FactorKeyring.fromEnvironment(process.env);
const rotatedKeyring = FactorKeyring.fromEnvironment({
  SAURES_SYNTHETIC_AUTH_KEYS: JSON.stringify({...originalKeys, rotated: otherKey}),
  SAURES_SYNTHETIC_AUTH_KEY_VERSION: 'rotated',
});
const sampleFactor = randomBytes(20);
assert.deepEqual(decodeBase32(displayFactor(sampleFactor)), sampleFactor);
const encrypted = oldKeyring.encrypt(1n, sampleFactor);
assert.equal(encrypted.key_version, originalVersion);
assert.deepEqual(rotatedKeyring.decrypt(1n, encrypted), sampleFactor);
assert.throws(() => rotatedKeyring.decrypt(2n, encrypted));
assert.equal(rotatedKeyring.encrypt(1n, sampleFactor).key_version, 'rotated');
const rewrapped = rotatedKeyring.rewrap(1n, encrypted);
assert.equal(rewrapped.key_version, 'rotated');
assert.equal(rewrapped.encrypted_factor.split('.')[2], encrypted.encrypted_factor.split('.')[2]);
const retiredKeyring = FactorKeyring.fromEnvironment({
  SAURES_SYNTHETIC_AUTH_KEYS: JSON.stringify({rotated: otherKey}),
  SAURES_SYNTHETIC_AUTH_KEY_VERSION: 'rotated',
});
assert.deepEqual(retiredKeyring.decrypt(1n, rewrapped), sampleFactor);
assert.throws(() => retiredKeyring.decrypt(1n, encrypted));
assert.equal(totp(Buffer.from('12345678901234567890'), 1n), '287082');

const db = new Database();
await db.onModuleInit();
try {
  const fixturePassword = randomBytes(24).toString('base64url');
  const targetId = 987660n;
  const issuerId = 987661n;
  const extraTarget = 987662n;
  const adminId = 987663n;
  const adminLogin = 'auth-challenge-admin';
  const login = 'auth-challenge-user';
  const issuerLogin = 'auth-challenge-issuer';
  await db.user.createMany({data: [
    {id: targetId, role: 'manager', name: 'Synthetic recipient', active: 1n},
    {id: issuerId, role: 'admin', name: 'Synthetic issuer', active: 1n},
    {id: extraTarget, role: 'viewer', name: 'Synthetic spare recipient', active: 1n},
    {id: adminId, role: 'admin', name: 'Synthetic administrator', active: 1n},
  ]});
  await db.pilotCredential.createMany({data: [
    {user_id: issuerId, login: issuerLogin, digest: passwordHash(fixturePassword)},
    {user_id: adminId, login: adminLogin, digest: passwordHash(fixturePassword)},
  ]});
  assert.deepEqual(statusOnly(await request('auth/capabilities'), 200), {syntheticAuth: true});
  const admin = await initialAdmin(adminLogin, fixturePassword);
  const issuer = await initialAdmin(issuerLogin, fixturePassword);
  const manager = statusOnly(await post('login', {login: 'manager', password: process.env.PILOT_MANAGER_PASSWORD}), 200).token;
  statusOnly(await post('invitations', {user_id: String(targetId), login}, manager), 403);
  statusOnly(await post('invitations', {user_id: String(targetId), login, role: 'admin'}, admin), 400);
  const revoked = statusOnly(await post('invitations', {
    user_id: String(extraTarget), login: 'revoked-invitation',
  }, issuer), 201);
  await db.user.update({where: {id: issuerId}, data: {active: 0n}});
  statusOnly(await post('invite/accept', {token: revoked.token, password: fixturePassword}), 401);
  const expired = statusOnly(await post('invitations', {
    user_id: String(extraTarget), login: 'expired-invitation',
  }, admin), 201);
  await db.$executeRaw`UPDATE pilot_auth_challenges SET expires_at=clock_timestamp() WHERE digest=${tokenHash(expired.token)}`;
  statusOnly(await post('invite/accept', {token: expired.token, password: fixturePassword}), 401);
  const invitation = statusOnly(await post('invitations', {user_id: String(targetId), login}, admin), 201);
  statusOnly(await post('reset/confirm', {token: invitation.token, password: fixturePassword}), 401);
  const invited = await Promise.all([1, 2].map(() => post('invite/accept', {
    token: invitation.token, password: fixturePassword,
  })));
  assert.deepEqual(invited.map(result => result.status).sort(), [200, 401]);
  assert.equal((await db.pilotCredential.findUniqueOrThrow({where: {user_id: targetId}})).login, login);
  const [invitationAudit] = await db.$queryRaw`
    SELECT count(*)::integer AS count FROM pilot_audit WHERE actor_id=${targetId} AND action='invitation.accept'`;
  assert.equal(invitationAudit.count, 1);

  const valid = {login, password: fixturePassword};
  assert.deepEqual(await post('login', {...valid, password: 'wrong'}), await post('login', {...valid, login: 'unknown-user'}));
  const one = statusOnly(await post('login', valid), 200).token;
  const peer = statusOnly(await post('login', valid), 200).token;
  const setup = statusOnly(await post('mfa/setup', {password: fixturePassword}, one), 200);
  const secret = decodeBase32(setup.secret);
  const nowStep = () => BigInt(Math.floor(Date.now() / 30000));
  const setupStep = nowStep() - 1n;
  const setupCode = totp(secret, setupStep);
  statusOnly(await post('mfa/enroll', {challenge: setup.challenge, code: setupCode}, peer), 401);
  const recovery = statusOnly(await post('mfa/enroll', {challenge: setup.challenge, code: setupCode}, one), 200).recovery_codes;
  assert.equal(new Set(recovery).size, 8);
  assert(recovery.every(code => /^[0-9a-f]{64}$/.test(code)));
  statusOnly(await request('auth/me', {token: peer}), 401);
  statusOnly(await post('mfa/enroll', {challenge: setup.challenge, code: setupCode}, one), 401);
  const [factor] = await db.$queryRaw`SELECT key_version, encrypted_factor FROM pilot_auth_factors WHERE user_id=${targetId}`;
  assert.equal(factor.key_version, originalVersion);
  assert.equal(factor.encrypted_factor.includes(setup.secret), false);
  const [storedRecovery] = await db.$queryRaw`
    SELECT digest FROM pilot_auth_recovery WHERE user_id=${targetId} AND digest=${tokenHash(recovery[0])}`;
  assert.equal(storedRecovery.digest === recovery[0], false);

  const first = statusOnly(await post('login', valid), 200);
  const second = statusOnly(await post('login', valid), 200);
  assert.equal('token' in first, false);
  assert.equal('user' in first, false);
  statusOnly(await request('auth/me', {token: first.challenge}), 401);
  const validStep = setupStep + 1n;
  const validFactor = totp(secret, validStep);
  const sameFactor = await Promise.all([first, second].map(({challenge}) =>
    post('mfa/verify', {challenge, code: validFactor})));
  assert.deepEqual(sameFactor.map(result => result.status).sort(), [200, 401]);
  const mfaAccess = sameFactor.find(result => result.status === 200).body.token;
  const rotated = statusOnly(await post('session/rotate', undefined, mfaAccess), 200).token;
  statusOnly(await request('auth/me', {token: mfaAccess}), 401);
  statusOnly(await request('auth/me', {token: rotated}), 200);
  statusOnly(await post('session/rotate', undefined, mfaAccess), 401);

  const recoveryChallenges = await Promise.all([1, 2].map(() => post('login', valid)));
  const sameRecovery = await Promise.all(recoveryChallenges.map(result =>
    post('mfa/verify', {challenge: result.body.challenge, code: recovery[0]})));
  assert.deepEqual(sameRecovery.map(result => result.status).sort(), [200, 401]);
  const attemptChallenge = statusOnly(await post('login', valid), 200).challenge;
  for (let i = 0; i < 5; i++) {
    statusOnly(await post('mfa/verify', {challenge: attemptChallenge, code: 'a'.repeat(64)}), 401);
  }
  statusOnly(await post('mfa/verify', {challenge: attemptChallenge, code: recovery[1]}), 401);

  const matchesCurrentCodes = [nowStep() - 1n, nowStep(), nowStep() + 1n].map(step => totp(secret, step));
  const deliberatelyBad = Array.from({length: 4}, (_, n) => String(n).padStart(6, '0'))
    .find(candidate => !matchesCurrentCodes.includes(candidate));
  statusOnly(await post('mfa/recovery-codes', {password: fixturePassword, code: deliberatelyBad}, rotated), 401);
  const replacementCodes = statusOnly(await post('mfa/recovery-codes', {
    password: fixturePassword, code: totp(secret, validStep + 1n),
  }, rotated), 200).recovery_codes;
  assert.equal(replacementCodes.some(code => recovery.includes(code)), false);
  const replaceChallenge = statusOnly(await post('login', valid), 200).challenge;
  statusOnly(await post('mfa/verify', {challenge: replaceChallenge, code: recovery[1]}), 401);
  statusOnly(await post('mfa/verify', {challenge: replaceChallenge, code: replacementCodes[0]}), 200);

  class MockAuth extends AuthController {
    deliveries = [];
    deliverSyntheticReset(destination, token) {
      this.deliveries.push({destination, token});
    }
  }
  const mock = new MockAuth(db);
  const missing = await mock.requestReset({login: 'unknown-user'});
  assert.deepEqual(missing, {ok: true});
  assert.equal(mock.deliveries.length, 0);
  assert.deepEqual(await mock.requestReset({login}), missing);
  assert.deepEqual(await mock.requestReset({login}), missing);
  assert.equal(mock.deliveries.length, 1);
  const {destination, token} = mock.deliveries[0];
  assert.equal(destination, login);
  const replacementPassword = randomBytes(24).toString('base64url');
  const reset = await Promise.allSettled([1, 2].map(() =>
    mock.confirmReset({token, password: replacementPassword})));
  assert.deepEqual(reset.map(result => result.status).sort(), ['fulfilled', 'rejected']);
  statusOnly(await post('login', valid), 401);
  const afterReset = statusOnly(await post('login', {login, password: replacementPassword}), 200);
  assert.equal('token' in afterReset, false);
  statusOnly(await request('auth/me', {token: rotated}), 401);
  statusOnly(await post('mfa/verify', {challenge: afterReset.challenge, code: replacementCodes[1]}), 200);

  const bootstrapSecret = randomBytes(20);
  const bootstrapToken = randomBytes(32).toString('hex');
  const bootstrapEnv = {
    ...process.env, PILOT_BOOTSTRAP_TOKEN: bootstrapToken,
    PILOT_BOOTSTRAP_EXPECTED_SHA256: tokenHash(bootstrapToken),
    PILOT_BOOTSTRAP_FACTOR_HEX: bootstrapSecret.toString('hex'),
    PILOT_BOOTSTRAP_TOTP: totp(bootstrapSecret, nowStep()), PILOT_USER_PASSWORD: replacementPassword,
  };
  await assert.rejects(() => db.$transaction(tx => bootstrapFirstAdmin(tx, bootstrapEnv, 'first-admin')), /Bootstrap already closed/);
  await bootstrapOnEmptyFixture(db, bootstrapEnv);

  await verifySharedRateLimit();

  process.env.SAURES_SYNTHETIC_AUTH = '0';
  await assert.rejects(() => mock.login({login, password: replacementPassword}), /Запрос не подтверждён/);
  console.log('Synthetic Auth invitation, password recovery, MFA and session tests passed');
} finally {
  await db.$disconnect();
}
