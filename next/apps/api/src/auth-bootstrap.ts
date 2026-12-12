import type { Prisma } from '@prisma/client';
import { timingSafeEqual } from 'node:crypto';
import { loginName, passwordHash, tokenHash } from '../../../packages/core';
import { requireSyntheticAuth, tokenInput } from './auth-challenges';
import { FactorKeyring, freshTotpStep } from './auth-factors';

export async function bootstrapFirstAdmin(tx: Prisma.TransactionClient, env: NodeJS.ProcessEnv, login: string) {
  requireSyntheticAuth();
  const actual = tokenHash(tokenInput(env.PILOT_BOOTSTRAP_TOKEN));
  const expected = tokenInput(env.PILOT_BOOTSTRAP_EXPECTED_SHA256);
  if (!timingSafeEqual(Buffer.from(actual), Buffer.from(expected))) throw Error('Invalid bootstrap');
  const rawFactor = env.PILOT_BOOTSTRAP_FACTOR_HEX;
  if (!rawFactor || !/^[0-9a-f]{40}$/.test(rawFactor)) throw Error('Invalid bootstrap factor');
  const factor = Buffer.from(rawFactor, 'hex');
  const step = freshTotpStep(factor, env.PILOT_BOOTSTRAP_TOTP ?? '', -1n);
  if (step === null) throw Error('Invalid bootstrap factor');
  const encrypted = FactorKeyring.fromEnvironment(env).encrypt(1n, factor);
  const digest = passwordHash(env.PILOT_USER_PASSWORD ?? '');
  await tx.$executeRaw`SELECT pg_advisory_xact_lock(1533124402, 303)`;
  if (await tx.user.count()) throw Error('Bootstrap already closed');
  // The marker survives account deletion, preserving the one-time boundary.
  await tx.$executeRaw`INSERT INTO pilot_first_admin (singleton) VALUES (true)`;
  await tx.user.create({data: {id: 1n, role: 'admin', name: 'Администратор', active: 1n}});
  await tx.pilotCredential.create({data: {user_id: 1n, login: loginName(login), digest}});
  await tx.$executeRaw`
    INSERT INTO pilot_auth_factors (user_id,key_version,encrypted_factor,last_step)
    VALUES (1,${encrypted.key_version},${encrypted.encrypted_factor},${step})`;
  await tx.pilotAudit.create({data: {actor_id: 1n, action: 'credential.first-admin'}});
}
