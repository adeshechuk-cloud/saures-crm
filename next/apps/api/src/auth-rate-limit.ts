import { HttpException } from '@nestjs/common';
import type { Prisma } from '@prisma/client';
import { createHmac, randomInt } from 'node:crypto';
import type { Database } from './db';

export type AuthPeer = {socket?: {remoteAddress?: string}};

const limits = {
  login: {source: 120, subject: 12},
  verify: {source: 100, subject: 12},
  reset: {source: 50, subject: 8},
  accept: {source: 50, subject: 8},
  confirm: {source: 50, subject: 8},
  password: {source: 50, subject: 8},
} as const;
type Operation = keyof typeof limits;

function sourceIdentity(request?: AuthPeer) {
  // Never accept forwarding headers supplied by a client. Behind Nginx a
  // process sees the immediate peer, unless a deployment adds a trusted source.
  const address = (request?.socket?.remoteAddress ?? '').toLowerCase();
  const mapped = address.startsWith('::ffff:') ? address.slice(7) : address;
  if (/^(?:[0-9]{1,3}\.){3}[0-9]{1,3}$/.test(mapped)) return mapped;
  if (!address.includes(':')) return 'unknown';

  let canonical: string;
  try {
    canonical = new URL(`http://[${address}]/`).hostname.slice(1, -1);
  } catch {
    return 'unknown';
  }
  const [head, tail] = canonical.split('::');
  const before = head ? head.split(':') : [];
  const after = tail ? tail.split(':') : [];
  const network = tail === undefined
    ? before
    : [...before, ...Array<string>(8 - before.length - after.length).fill('0'), ...after];
  return network.slice(0, 4).join(':') + '::/64';
}

export function rateKey(env: NodeJS.ProcessEnv): Buffer {
  const key = env.SAURES_SYNTHETIC_AUTH_RATE_KEY;
  if (key && /^[a-f0-9]{64}$/.test(key)) return Buffer.from(key, 'hex');
  if (key !== undefined || env.SAURES_SYNTHETIC_AUTH === '1') throw Error('Synthetic Auth rate key is invalid');
  // Existing disabled staff-demo fixtures already have a shared operator DSN.
  // Auth-enabled profiles use the separately provisioned rate key above.
  const password = new URL(env.DATABASE_URL ?? '').password;
  if (!password) throw Error('Pilot Auth rate key unavailable');
  return createHmac('sha256', password).update('saures/staff-auth-rate/v1').digest();
}

async function reserve(tx: Prisma.TransactionClient, bucket: string, limit: number) {
  const changed = await tx.$queryRaw<{attempts: number}[]>`
    INSERT INTO pilot_auth_rate_limits (bucket, window_started, attempts)
      VALUES (${bucket}, date_trunc('minute', clock_timestamp()), 1)
    ON CONFLICT (bucket) DO UPDATE SET
      window_started = GREATEST(pilot_auth_rate_limits.window_started, EXCLUDED.window_started),
      attempts = CASE WHEN pilot_auth_rate_limits.window_started < EXCLUDED.window_started
                      THEN 1 ELSE pilot_auth_rate_limits.attempts + 1 END
    WHERE pilot_auth_rate_limits.window_started < EXCLUDED.window_started
      OR pilot_auth_rate_limits.attempts < ${limit}
    RETURNING attempts`;
  return changed.length === 1;
}

export async function limitRequests(db: Database, operation: Operation, subject: string, request?: AuthPeer) {
  const key = rateKey(process.env);
  const source = sourceIdentity(request);
  const bucket = (...parts: string[]) =>
    createHmac('sha256', key).update(JSON.stringify([operation, ...parts])).digest('hex');
  const budget = limits[operation];
  const admitted = await db.$transaction(async tx => {
    if (!await reserve(tx, bucket('source', source), budget.source)) return false;
    // Staff password changes act on an already authenticated account. A
    // shared account bucket prevents rotating addresses or bearer sessions
    // from resetting its current-password verification budget.
    const subjectBucket = operation === 'password'
      ? bucket('subject', subject)
      : bucket('subject', source, subject);
    return reserve(tx, subjectBucket, budget.subject);
  });
  // Database TTL uses the expiry index. The sampling cannot remove active windows.
  if (randomInt(128) === 0) {
    await db.$executeRaw`
      DELETE FROM pilot_auth_rate_limits WHERE window_started < clock_timestamp() - interval '15 minutes'`;
  }
  if (!admitted) throw new HttpException('Слишком много попыток', 429);
}
