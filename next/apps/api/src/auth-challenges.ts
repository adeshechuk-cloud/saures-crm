import { BadRequestException, NotFoundException, UnauthorizedException } from '@nestjs/common';
import type { Prisma, User } from '@prisma/client';
import { randomBytes } from 'node:crypto';
import { allowed, newToken, tokenHash } from '../../../packages/core';
import { displayFactor, EncryptedFactor, FactorKeyring, freshTotpStep } from './auth-factors';

type Store = Prisma.TransactionClient;
type Purpose = 'invite' | 'reset' | 'mfa-enroll' | 'mfa-login';
type Challenge = {
  digest: string;
  user_id: bigint;
  issued_role: string;
  issuer_id: bigint | null;
  login: string | null;
  credential_digest: string | null;
  session_digest: string | null;
  key_version: string | null;
  encrypted_factor: string | null;
  expires_at: Date;
};
type Factor = EncryptedFactor & {last_step: bigint};

export function syntheticAuthEnabled() {
  return process.env.SAURES_PILOT_DEMO === '1' && process.env.SAURES_SYNTHETIC_AUTH === '1';
}

export function requireSyntheticAuth() {
  if (!syntheticAuthEnabled()) throw new NotFoundException();
}

export function tokenInput(value: unknown, field = 'token') {
  if (typeof value !== 'string' || !/^[a-f0-9]{64}$/.test(value)) {
    throw new BadRequestException(`Некорректное поле ${field}`);
  }
  return value;
}

export function activeUser(user: User | null): user is User {
  return Boolean(user && user.active === 1n && allowed(user.role, 'read'));
}

export function refused(): never {
  throw new UnauthorizedException('Запрос не подтверждён');
}

export async function createPilotSession(tx: Store, user: User) {
  const token = newToken();
  await tx.pilotSession.deleteMany({where: {user_id: user.id, expires_at: {lte: new Date()}}});
  await tx.pilotSession.create({
    data: {digest: tokenHash(token), user_id: user.id, expires_at: new Date(Date.now() + 8 * 3600000)},
  });
  await tx.pilotAudit.create({data: {actor_id: user.id, action: 'login'}});
  return {token, user: {id: String(user.id), name: user.name, role: user.role}};
}

export async function authFactor(tx: Store, userId: bigint) {
  const [factor] = await tx.$queryRaw<Factor[]>`
    SELECT key_version, encrypted_factor, last_step
      FROM pilot_auth_factors WHERE user_id=${userId}`;
  return factor;
}

const minutes: Record<Purpose, number> = {invite: 15, reset: 10, 'mfa-enroll': 5, 'mfa-login': 3};

export async function issueChallenge(tx: Store, purpose: Purpose, user: User, attributes: {
  issuerId?: bigint; login?: string; credentialDigest?: string; sessionDigest?: string; factor?: EncryptedFactor;
}) {
  const token = newToken();
  const expiry = new Date(Date.now() + minutes[purpose] * 60_000);
  // Caller holds the account lock. Bound active material and prevent inbox spam.
  if (purpose !== 'mfa-login') {
    const [recent] = await tx.$queryRaw<[{present: boolean}]>`
      SELECT EXISTS(
        SELECT 1 FROM pilot_auth_challenges WHERE user_id=${user.id} AND purpose=${purpose}
          AND consumed_at IS NULL AND expires_at > clock_timestamp()
      ) AS present`;
    if (purpose === 'reset' && recent.present) return null;
    await tx.$executeRaw`
      DELETE FROM pilot_auth_challenges WHERE user_id=${user.id} AND purpose=${purpose}`;
  } else {
    await tx.$executeRaw`
      DELETE FROM pilot_auth_challenges WHERE user_id=${user.id} AND purpose=${purpose}
        AND (consumed_at IS NOT NULL OR expires_at <= clock_timestamp())`;
    // Independent pending challenges are allowed for multiple browser windows.
    const [active] = await tx.$queryRaw<[{count: number}]>`
      SELECT count(*)::int AS count FROM pilot_auth_challenges
      WHERE user_id=${user.id} AND purpose=${purpose}`;
    if (active.count >= 5) return null;
  }
  await tx.$executeRaw`
    INSERT INTO pilot_auth_challenges
      (digest,purpose,user_id,issued_role,issuer_id,login,credential_digest,session_digest,
       key_version,encrypted_factor,expires_at)
    VALUES
      (${tokenHash(token)},${purpose},${user.id},${user.role},${attributes.issuerId ?? null},
       ${attributes.login ?? null},${attributes.credentialDigest ?? null},${attributes.sessionDigest ?? null},
       ${attributes.factor?.key_version ?? null},${attributes.factor?.encrypted_factor ?? null},${expiry})
  `;
  return {token, expires_at: expiry};
}

export async function locateChallenge(tx: Store, purpose: Purpose, token: string) {
  const [existing] = await tx.$queryRaw<Challenge[]>`
    SELECT * FROM pilot_auth_challenges
      WHERE digest=${tokenHash(token)} AND purpose=${purpose}
        AND consumed_at IS NULL AND expires_at > clock_timestamp() AND attempts < 5`;
  return existing;
}

export async function attemptChallenge(tx: Store, purpose: Purpose, token: string) {
  const [challenge] = await tx.$queryRaw<Challenge[]>`
    UPDATE pilot_auth_challenges SET attempts=attempts+1
      WHERE digest=${tokenHash(token)} AND purpose=${purpose}
        AND consumed_at IS NULL AND expires_at > clock_timestamp() AND attempts < 5
      RETURNING *`;
  return challenge;
}

export async function consumeChallenge(tx: Store, challenge: Challenge) {
  await tx.$executeRaw`
    UPDATE pilot_auth_challenges SET consumed_at=clock_timestamp() WHERE digest=${challenge.digest}`;
}

export async function lockCredentialAccounts(tx: Store, ids: readonly bigint[]) {
  // Match login's lock ordering. User rows additionally serialize the case
  // where an imported recipient has no credential yet.
  const accounts = [...new Set(ids)].sort((a, b) => a < b ? -1 : a === b ? 0 : 1);
  for (const account of accounts) {
    await tx.$queryRaw`SELECT user_id FROM pilot_credentials WHERE user_id=${account} FOR UPDATE`;
  }
  for (const account of accounts) {
    await tx.$queryRaw`SELECT id FROM users WHERE id=${account} FOR UPDATE`;
  }
}

export async function authorizedChallengeUser(tx: Store, challenge: Challenge) {
  const user = await tx.user.findUnique({where: {id: challenge.user_id}});
  if (!activeUser(user) || user.role !== challenge.issued_role) return null;
  const credential = await tx.pilotCredential.findUnique({where: {user_id: user.id}});
  if ((credential?.digest ?? null) !== challenge.credential_digest) return null;
  if (challenge.issuer_id !== null) {
    const issuer = await tx.user.findUnique({where: {id: challenge.issuer_id}});
    if (!activeUser(issuer) || issuer.role !== 'admin') return null;
  }
  return user;
}

export function newFactor(userId: bigint) {
  const secret = randomBytes(20);
  return {
    secret: displayFactor(secret),
    encrypted: FactorKeyring.fromEnvironment(process.env).encrypt(userId, secret),
  };
}

export function verifyFactor(userId: bigint, factor: EncryptedFactor, code: string, lastStep: bigint) {
  const secret = FactorKeyring.fromEnvironment(process.env).decrypt(userId, factor);
  return freshTotpStep(secret, code, lastStep);
}

export async function replaceRecoveryCodes(tx: Store, userId: bigint) {
  const codes = Array.from({length: 8}, newToken);
  await tx.$executeRaw`DELETE FROM pilot_auth_recovery WHERE user_id=${userId}`;
  for (const code of codes) {
    await tx.$executeRaw`INSERT INTO pilot_auth_recovery (user_id,digest) VALUES (${userId},${tokenHash(code)})`;
  }
  return codes;
}

export async function verifyLoginFactor(tx: Store, userId: bigint, code: string) {
  const factor = await authFactor(tx, userId);
  if (!factor) return false;
  const ring = FactorKeyring.fromEnvironment(process.env);
  const secret = ring.decrypt(userId, factor);
  let step = factor.last_step;
  if (/^[a-f0-9]{64}$/.test(code)) {
    const consumed = await tx.$executeRaw`
      DELETE FROM pilot_auth_recovery WHERE user_id=${userId} AND digest=${tokenHash(code)}`;
    if (consumed !== 1) return false;
  } else {
    const accepted = freshTotpStep(secret, code, step);
    if (accepted === null) return false;
    step = accepted;
  }
  const rewrapped = ring.rewrap(userId, factor);
  await tx.$executeRaw`
    UPDATE pilot_auth_factors
      SET last_step=${step},key_version=${rewrapped.key_version},encrypted_factor=${rewrapped.encrypted_factor}
      WHERE user_id=${userId}`;
  if (rewrapped !== factor) {
    await tx.pilotAudit.create({data: {actor_id: userId, action: 'mfa.factor.rewrap'}});
  }
  return true;
}

export async function finishEnrollment(tx: Store, challenge: Challenge, code: string, currentSession: string | null) {
  const userId = challenge.user_id;
  if (!challenge.key_version || !challenge.encrypted_factor || await authFactor(tx, userId)) return null;
  const step = verifyFactor(userId, {
    key_version: challenge.key_version, encrypted_factor: challenge.encrypted_factor,
  }, code, -1n);
  if (step === null) return null;
  await tx.$executeRaw`
    INSERT INTO pilot_auth_factors (user_id,key_version,encrypted_factor,last_step)
    VALUES (${userId},${challenge.key_version},${challenge.encrypted_factor},${step})`;
  await consumeChallenge(tx, challenge);
  const retained = currentSession ? {digest: {not: currentSession}} : {};
  await tx.pilotSession.deleteMany({where: {user_id: userId, ...retained}});
  await tx.pilotAudit.create({data: {actor_id: userId, action: 'mfa.enroll'}});
  return replaceRecoveryCodes(tx, userId);
}
