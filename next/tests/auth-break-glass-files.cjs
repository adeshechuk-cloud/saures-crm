const assert = require('node:assert/strict');
const {mkdtemp, chmod, lstat, readFile, rm, symlink, writeFile} = require('node:fs/promises');
const path = require('node:path');
const {test} = require('node:test');
const {spawnSync} = require('node:child_process');
const {randomBytes} = require('node:crypto');
const {
  consumeRecoveryGrant, issueRecoveryGrant, prepareEnrollment, reconcileAccount, recoveryDataSource, restoreAccount,
} = require('../dist/api/apps/api/src/auth-break-glass.js');
const {FactorKeyring, totp} = require('../dist/api/apps/api/src/auth-factors.js');
const {tokenHash, verifyPassword} = require('../dist/api/packages/core/index.js');

const grantId = '10000000-0000-4000-8000-000000000003';
const userId = 3n;
const key = () => randomBytes(32).toString('hex');

function makeEnvironment(directory) {
  const url = new URL('postgresql://recovery_operator@localhost/saures_demo');
  url.searchParams.set('host', directory);
  url.searchParams.set('schema', 'saures_pilot');
  return {
    SAURES_AUTH_BREAK_GLASS: '1',
    SAURES_PILOT_DEMO: '1',
    SAURES_AUTH_RECOVERY_DSN: url.href,
    SAURES_AUTH_RECOVERY_EXECUTOR_DSN: url.href.replace('recovery_operator', 'recovery_executor'),
    SAURES_SYNTHETIC_AUTH_KEY_VERSION: 'operator',
    SAURES_SYNTHETIC_AUTH_KEYS: JSON.stringify({operator: key()}),
  };
}

test('operators use a protected local synthetic socket and handoff files', async () => {
  const directory = await mkdtemp('/tmp/saures-auth-operator-');
  try {
    const env = makeEnvironment(directory);
    const files = Object.fromEntries(['grant', 'factor', 'confirmation', 'result', 'link', 'uncertain'].map(name =>
      [name, path.join(directory, name)]));
    assert.equal(await recoveryDataSource(env), env.SAURES_AUTH_RECOVERY_DSN);
    assert.equal(await recoveryDataSource(env, 'executor'), env.SAURES_AUTH_RECOVERY_EXECUTOR_DSN);
    await assert.rejects(() => recoveryDataSource({...env, SAURES_AUTH_RECOVERY_EXECUTOR_DSN: undefined}, 'executor'));
    await assert.rejects(() => recoveryDataSource({...env, SAURES_AUTH_RECOVERY_DSN: env.SAURES_AUTH_RECOVERY_EXECUTOR_DSN}, 'executor'));
    for (const replacement of [
      {},
      {...env, SAURES_PILOT_DEMO: '0'},
      {...env, SAURES_AUTH_RECOVERY_DSN: env.SAURES_AUTH_RECOVERY_DSN.replace('@localhost', '@192.0.2.1')},
      {...env, SAURES_AUTH_RECOVERY_DSN: env.SAURES_AUTH_RECOVERY_DSN.replace('recovery_operator', 'saures_demo')},
      {...env, SAURES_AUTH_RECOVERY_DSN: env.SAURES_AUTH_RECOVERY_DSN.replace('saures_demo', 'customer_data')},
    ]) {
      await assert.rejects(() => recoveryDataSource(replacement));
    }
    await chmod(directory, 0o755);
    await assert.rejects(() => recoveryDataSource(env));
    await chmod(directory, 0o700);

    const observed = [];
    const tx = {
      $executeRaw: async (parts, ...values) => { observed.push({sql: parts.join('?'), values}); },
      $queryRaw: async (parts, ...values) => {
        observed.push({sql: parts.join('?'), values});
        return parts.join('').includes('issue_break_glass') ? [{grantId}] : [{userId}];
      },
    };
    const database = {...tx, $transaction: async callback => callback(tx)};
    await assert.rejects(() => reconcileAccount(database, userId, 'invalid'));
    const proof = key();
    await reconcileAccount(database, userId, proof);
    assert.deepEqual(observed[0].values, [userId, proof]);
    await issueRecoveryGrant(database, userId, files.grant);
    const grant = JSON.parse(await readFile(files.grant, 'utf8'));
    assert.equal(grant.grantId, grantId);
    assert.deepEqual(observed[1].values, [userId, tokenHash(grant.token)]);
    assert.equal((await lstat(files.grant)).mode & 0o777, 0o600);

    await symlink(files.grant, files.link);
    await assert.rejects(() => prepareEnrollment(env, files.link, files.factor));
    await chmod(files.grant, 0o644);
    await assert.rejects(() => prepareEnrollment(env, files.grant, files.factor));
    await chmod(files.grant, 0o600);
    await prepareEnrollment(env, files.grant, files.factor);
    const enrollment = JSON.parse(await readFile(files.factor, 'utf8'));
    const seed = FactorKeyring.fromEnvironment(env).decrypt(userId, {
      key_version: enrollment.keyVersion, encrypted_factor: enrollment.encryptedFactor,
    });
    const step = BigInt(Math.floor(Date.now() / 30000));
    const valid = totp(seed, step);
    const wrong = ['000000', '000001', '000002', '000003'].find(code =>
      ![step, step - 1n, step + 1n].some(candidate => code === totp(seed, candidate)));
    await writeFile(files.confirmation, wrong, {mode: 0o600});
    await assert.rejects(
      () => restoreAccount(database, env, files.grant, files.factor, 'synthetic-recovery', files.confirmation, files.result),
      /could not be confirmed/,
    );
    assert.equal(observed.length, 2);
    await assert.rejects(() => lstat(files.result), {code: 'ENOENT'});

    await writeFile(files.confirmation, valid, {mode: 0o600});
    await restoreAccount(database, env, files.grant, files.factor, 'synthetic-recovery', files.confirmation, files.result);
    const handoff = JSON.parse(await readFile(files.result, 'utf8'));
    assert.equal((await lstat(files.result)).mode & 0o777, 0o600);
    const params = observed[2].values;
    assert.match(observed[2].sql, /consume_break_glass/);
    assert.equal(params[1], tokenHash(grant.token));
    assert(verifyPassword(handoff.password, params[3]));
    assert(!verifyPassword('Synthetic before-password', params[3]));
    assert.equal(params[5], enrollment.encryptedFactor);
    assert.equal(params[6], step);
    assert.deepEqual(params[7].values, handoff.recoveryCodes.map(tokenHash));
    assert(!params.includes(handoff.password) && !params.includes(enrollment.totpSecret));
    await assert.rejects(() => restoreAccount(
      database, env, files.grant, files.factor, 'synthetic-recovery', files.confirmation, files.result,
    ));
    assert.equal(observed.length, 3);

    // A connection failure leaves the durable output for reconciliation,
    // without allowing a silent retry to replace it.
    const disconnected = {$transaction: async () => { throw Error('synthetic connection lost'); }};
    await assert.rejects(() => restoreAccount(
      disconnected, env, files.grant, files.factor, 'synthetic-recovery', files.confirmation, files.uncertain,
    ), /synthetic connection lost/);
    assert.equal((await lstat(files.uncertain)).mode & 0o777, 0o600);
    const uncertain = JSON.parse(await readFile(files.uncertain, 'utf8'));
    assert.equal(uncertain.grantId, grantId);
    assert.notEqual(uncertain.password, handoff.password);

    const wrongTarget = {$transaction: callback => callback({$queryRaw: async () => [{userId: 4n}]})};
    await assert.rejects(() => consumeRecoveryGrant(wrongTarget, grant, {
      login: handoff.login, digest: params[3], keyVersion: enrollment.keyVersion,
      encryptedFactor: enrollment.encryptedFactor, lastStep: step, recoveryDigests: params[7].values,
    }));
  } finally {
    await rm(directory, {recursive: true, force: true});
  }
});


test('operator process emits only sanitized audit events on failures', () => {
  const cli = path.join(__dirname, '../dist/api/apps/api/src/auth-break-glass.js');
  const sentinel = 'SYNTHETIC-MUST-NOT-BE-EMITTED';
  const result = spawnSync(process.execPath, [cli, 'restore', sentinel], {encoding: 'utf8'});
  assert.equal(result.status, 1);
  const entries = [JSON.parse(result.stdout), JSON.parse(result.stderr)];
  assert.deepEqual(entries.map(event => event.status), ['started', 'unconfirmed']);
  assert.equal(entries[0].invocation, entries[1].invocation);
  assert(entries.every(event => event.operation === 'restore' && event.event === 'auth.break_glass.cli'));
  assert(![result.stdout, result.stderr].some(line => line.includes(sentinel)));
});
