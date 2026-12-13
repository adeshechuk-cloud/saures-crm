import { randomBytes, randomUUID } from 'node:crypto';
import { constants } from 'node:fs';
import { lstat, open, realpath, rm } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { Prisma, PrismaClient } from '@prisma/client';
import { id, loginName, newToken, passwordHash, tokenHash } from '../../../packages/core';
import { assertRuntimePolicy } from '../../../packages/core/runtime-policy';
import { displayFactor, FactorKeyring, freshTotpStep } from './auth-factors';

type Grant = {grantId: string; userId: string; token: string};
type Enrollment = {grantId: string; keyVersion: string; encryptedFactor: string; totpSecret: string};
type RecoveryInput = {
  login: string;
  digest: string;
  keyVersion: string;
  encryptedFactor: string;
  lastStep: bigint;
  recoveryDigests: string[];
};
const digestPattern = /^[0-9a-f]{64}$/;
const uuidPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const maxFile = 16 * 1024;
type ConnectionRole = 'operator' | 'executor';
type Operation = 'reconcile' | 'issue' | 'prepare' | 'restore';
const argumentCounts: Readonly<Record<Operation, number>> = {reconcile: 2, issue: 2, prepare: 2, restore: 5};

async function privateDirectory(path: string) {
  const normalized = resolve(path);
  if (await realpath(normalized) !== normalized) throw Error('A private local directory is required');
  const directory = await lstat(normalized);
  if (!directory.isDirectory() || directory.uid !== process.getuid?.() || (directory.mode & 0o777) !== 0o700) {
    throw Error('A private local directory is required');
  }
  return normalized;
}

export async function recoveryDataSource(env: NodeJS.ProcessEnv, role: ConnectionRole = 'operator') {
  assertRuntimePolicy(env);
  if (env.SAURES_AUTH_BREAK_GLASS !== '1' || env.SAURES_PILOT_DEMO !== '1') {
    throw Error('Break Glass requires the isolated synthetic profile');
  }
  const source = role === 'executor' ? env.SAURES_AUTH_RECOVERY_EXECUTOR_DSN : env.SAURES_AUTH_RECOVERY_DSN;
  const url = new URL(source ?? '');
  if (role === 'executor' && env.SAURES_AUTH_RECOVERY_DSN &&
      new URL(env.SAURES_AUTH_RECOVERY_DSN).username === url.username) {
    throw Error('Break Glass requires a distinct executor identity');
  }
  const socket = url.searchParams.get('host');
  if (!['postgresql:', 'postgres:'].includes(url.protocol) ||
      url.hostname !== 'localhost' || url.port || url.hash || url.pathname !== '/saures_demo' ||
      !/^[a-z][a-z0-9_]{2,62}$/.test(url.username) || url.username === 'saures_demo' ||
      url.searchParams.size !== 2 || url.searchParams.get('schema') !== 'saures_pilot' ||
      !socket?.startsWith('/') || await privateDirectory(socket) !== socket) {
    throw Error('Break Glass requires a private synthetic PostgreSQL socket and a dedicated operator');
  }
  return url.href;
}

async function privateInputFile(path: string) {
  const target = resolve(path);
  await privateDirectory(dirname(target));
  const file = await open(target, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const metadata = await file.stat();
    if (!metadata.isFile() || metadata.uid !== process.getuid?.() || metadata.nlink !== 1 ||
        (metadata.mode & 0o777) !== 0o600 || metadata.size > maxFile) {
      throw Error('A protected input file is required');
    }
    const bytes = Buffer.alloc(maxFile + 1);
    const {bytesRead} = await file.read(bytes, 0, bytes.length, 0);
    if (bytesRead > maxFile) throw Error('Input exceeds maximum length');
    return bytes.subarray(0, bytesRead).toString('utf8');
  } finally {
    await file.close();
  }
}

async function newPrivateFile(path: string, value: unknown) {
  const target = resolve(path);
  const directory = await privateDirectory(dirname(target));
  const file = await open(target, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL | constants.O_NOFOLLOW, 0o600);
  try {
    await file.chmod(0o600);
    await file.writeFile(JSON.stringify(value) + '\n', 'utf8');
    await file.sync();
    const folder = await open(directory, constants.O_RDONLY | constants.O_DIRECTORY | constants.O_NOFOLLOW);
    try {
      await folder.sync();
    } finally {
      await folder.close();
    }
  } catch {
    await rm(target, {force: true});
    throw Error('Could not write the protected handoff');
  } finally {
    await file.close();
  }
}

async function readObject(path: string): Promise<Record<string, unknown>> {
  const json: unknown = JSON.parse(await privateInputFile(path));
  if (!json || typeof json !== 'object' || Array.isArray(json)) throw Error('Invalid input object');
  return json as Record<string, unknown>;
}

async function grantFrom(path: string): Promise<Grant> {
  const {grantId, userId, token} = await readObject(path);
  if (typeof grantId !== 'string' || !uuidPattern.test(grantId) ||
      typeof token !== 'string' || !digestPattern.test(token)) throw Error('Invalid recovery grant');
  return {grantId, userId: String(id(userId)), token};
}

async function enrollmentFrom(path: string, grant: Grant): Promise<Enrollment> {
  const {grantId, keyVersion, encryptedFactor, totpSecret} = await readObject(path);
  if (grantId !== grant.grantId || typeof keyVersion !== 'string' || !/^[A-Za-z0-9_-]{1,32}$/.test(keyVersion) ||
      typeof encryptedFactor !== 'string' || !/^v2\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(encryptedFactor) ||
      typeof totpSecret !== 'string' || !/^[A-Z2-7]{32}$/.test(totpSecret)) throw Error('Invalid factor enrollment');
  return {grantId, keyVersion, encryptedFactor, totpSecret};
}

export async function reconcileAccount(db: PrismaClient, userId: bigint, proof: string) {
  if (!digestPattern.test(proof)) throw Error('A reconciliation SHA-256 is required');
  await db.$executeRaw`SELECT saures_pilot.reconcile_break_glass(${userId}, ${proof})`;
}

export async function issueRecoveryGrant(db: PrismaClient, userId: bigint, path: string) {
  const token = newToken();
  await db.$transaction(async tx => {
    const [{grantId}] = await tx.$queryRaw<{grantId: string}[]>`
      SELECT saures_pilot.issue_break_glass(${userId}, ${tokenHash(token)}) AS "grantId"`;
    await newPrivateFile(path, {grantId, userId: String(userId), token});
  });
}

export async function prepareEnrollment(env: NodeJS.ProcessEnv, grantPath: string, output: string) {
  const grant = await grantFrom(grantPath);
  const factor = randomBytes(20);
  const encrypted = FactorKeyring.fromEnvironment(env).encrypt(BigInt(grant.userId), factor);
  await newPrivateFile(output, {
    grantId: grant.grantId,
    keyVersion: encrypted.key_version,
    encryptedFactor: encrypted.encrypted_factor,
    totpSecret: displayFactor(factor),
  });
}

export async function consumeRecoveryGrant(db: PrismaClient, grant: Grant, credentials: RecoveryInput) {
  const recovery = Prisma.sql`ARRAY[${Prisma.join(credentials.recoveryDigests)}]::text[]`;
  await db.$transaction(async tx => {
    const [{userId}] = await tx.$queryRaw<{userId: bigint}[]>`
      SELECT saures_pilot.consume_break_glass(
        ${grant.grantId}::uuid, ${tokenHash(grant.token)}, ${credentials.login}, ${credentials.digest},
        ${credentials.keyVersion}, ${credentials.encryptedFactor}, ${credentials.lastStep}, ${recovery}
      ) AS "userId"`;
    // A modified local grant file cannot commit a factor encrypted for a
    // different identity. The grant consumption is rolled back with the write.
    if (String(userId) !== grant.userId) throw Error('Recovery result requires reconciliation');
  });
}

export async function restoreAccount(
  db: PrismaClient, env: NodeJS.ProcessEnv, grantPath: string, enrollmentPath: string, loginRaw: string,
  confirmationPath: string, output: string,
) {
  const login = loginName(loginRaw);
  const grant = await grantFrom(grantPath);
  const factor = await enrollmentFrom(enrollmentPath, grant);
  const confirmation = (await privateInputFile(confirmationPath)).trim();
  const decoded = FactorKeyring.fromEnvironment(env).decrypt(BigInt(grant.userId), {
    key_version: factor.keyVersion, encrypted_factor: factor.encryptedFactor,
  });
  if (displayFactor(decoded) !== factor.totpSecret) throw Error('Factor enrollment could not be confirmed');
  const step = freshTotpStep(decoded, confirmation, -1n);
  if (step === null) throw Error('Factor enrollment could not be confirmed');

  // The caller never supplies a password. A previous password or recovery code
  // cannot be intentionally re-selected after the restored verifiers were erased.
  const password = newToken();
  const codes = Array.from({length: 8}, newToken);
  const digest = passwordHash(password);
  // Durably stage the handoff before the one-time database transition.
  // If commit acknowledgement is lost, the same handoff can be reconciled.
  await newPrivateFile(output, {grantId: grant.grantId, login, password, recoveryCodes: codes});
  await consumeRecoveryGrant(db, grant, {
    login, digest, keyVersion: factor.keyVersion, encryptedFactor: factor.encryptedFactor, lastStep: step,
    recoveryDigests: codes.map(tokenHash),
  });
}

function commandName(command: string | undefined): Operation | 'invalid' {
  if (command && Object.hasOwn(argumentCounts, command)) return command as Operation;
  return 'invalid';
}

async function cli(command: Operation | 'invalid', args: string[]) {
  if (command === 'invalid' || args.length !== argumentCounts[command]) throw Error('Invalid command');
  const url = await recoveryDataSource(process.env, command === 'restore' ? 'executor' : 'operator');
  if (command === 'prepare') {
    await prepareEnrollment(process.env, args[0], args[1]);
    return;
  }
  const database = new PrismaClient({datasourceUrl: url, log: []});
  try {
    if (command === 'reconcile') await reconcileAccount(database, id(args[0]), args[1]);
    if (command === 'issue') await issueRecoveryGrant(database, id(args[0]), args[1]);
    if (command === 'restore') {
      await restoreAccount(database, process.env, args[0], args[1], args[2], args[3], args[4]);
    }
  } finally {
    await database.$disconnect();
  }
}

if (require.main === module) {
  const [raw, ...args] = process.argv.slice(2);
  const operation = commandName(raw);
  const invocation = randomUUID();
  const audit = (status: 'started' | 'completed' | 'unconfirmed') => JSON.stringify({
    event: 'auth.break_glass.cli', invocation, operation, status, occurredAt: new Date().toISOString(),
  });
  // Output is intended for a protected collector outside the restored DB.
  // Never emit command arguments, filenames, Prisma errors or secret values.
  console.log(audit('started'));
  cli(operation, args).then(() => {
    console.log(audit('completed'));
  }).catch(() => {
    console.error(audit('unconfirmed'));
    process.exitCode = 1;
  });
}
