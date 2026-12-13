/** Exercise the real NestJS Auth handlers against the physical recovery copy. */
require('reflect-metadata');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { Module } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');
const { AuthController, AuthGuard } = require('../dist/api/apps/api/src/auth');
const { Database } = require('../dist/api/apps/api/src/db');
const { totp } = require('../dist/api/apps/api/src/auth-factors');

async function main() {
  const fixture = JSON.parse(readFileSync(0, 'utf8'));
  const approved = 'postgresql://saures_demo:local-fixture@127.0.0.1:55432/saures_demo?schema=saures_pilot';
  Object.assign(process.env, {
    DATABASE_URL: approved,
    SAURES_PILOT_DEMO: '1',
    SAURES_SYNTHETIC_AUTH_REQUIRE_FENCE: '1',
    SAURES_SYNTHETIC_AUTH: '1',
    SAURES_SYNTHETIC_AUTH_KEYS: JSON.stringify({'pitr-fixture': fixture.factorKey}),
    SAURES_SYNTHETIC_AUTH_KEY_VERSION: 'pitr-fixture',
    SAURES_SYNTHETIC_AUTH_RATE_KEY: fixture.rateKey,
  });
  const url = new URL(approved);
  url.port = '5432';
  url.searchParams.set('host', fixture.socket);
  const db = new Database({datasourceUrl: url.href});
  class TestAuthModule {}
  Module({
    controllers: [AuthController],
    providers: [AuthGuard, {provide: Database, useValue: db}],
  })(TestAuthModule);
  const app = await NestFactory.create(TestAuthModule, {logger: false, abortOnError: false});
  try {
    await app.listen(0, '127.0.0.1');
    const endpoint = `http://127.0.0.1:${app.getHttpServer().address().port}/api/pilot/auth/`;
    async function post(path, payload) {
      return fetch(endpoint + path, {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload), signal: AbortSignal.timeout(3000),
      });
    }
    async function me(token) {
      return fetch(endpoint + 'me', {
        headers: {Authorization: 'Bearer ' + token}, signal: AbortSignal.timeout(3000),
      });
    }
    const login = 'synthetic-restore-admin';
    assert.equal((await post('login', {login, password: fixture.oldPassword})).status, 401);
    assert.equal((await me(fixture.oldBearer)).status, 401);
    const first = await post('login', {login, password: fixture.newPassword});
    assert.equal(first.status, 200);
    const challenge = await first.json();
    assert.equal(typeof challenge.challenge, 'string');
    assert.equal(Object.hasOwn(challenge, 'token'), false);
    assert.equal((await me(challenge.challenge)).status, 401);
    const step = BigInt(Math.floor(Date.now() / 30000));
    const newFactor = Buffer.from(fixture.newFactor, 'hex');
    const oldFactor = Buffer.from(fixture.oldFactor, 'hex');
    const enrolled = BigInt(fixture.enrolledStep);
    const nextStep = step > enrolled ? step : enrolled + 1n;
    const currentCode = totp(newFactor, nextStep);
    const oldCode = [step, step - 1n, step + 1n].map(value => totp(oldFactor, value)).find(value =>
      ![step, step - 1n, step + 1n].some(newStep => totp(newFactor, newStep) === value));
    assert.equal(typeof oldCode, 'string');
    const prove = code => post('mfa/verify', {challenge: challenge.challenge, code});
    assert.equal((await prove(oldCode)).status, 401);
    assert.equal((await prove(fixture.oldRecovery)).status, 401);
    const second = await prove(currentCode);
    assert.equal(second.status, 200);
    const {token} = await second.json();
    assert.equal(typeof token, 'string');
    const user = await me(token);
    assert.equal(user.status, 200);
    const actor = await user.json();
    assert.equal(actor.id, '91001');
    assert.equal(actor.role, 'admin');
    assert.equal((await prove(currentCode)).status, 401);
  } finally {
    await app.close();
  }
}

main().catch(error => {
  console.error(error.stack);
  console.error('Break Glass: controlled NestJS login/MFA did not meet the expected contract');
  process.exitCode = 1;
});
