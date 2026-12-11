import type { INestApplication } from '@nestjs/common';
import { OutboxLifecycle } from './outbox-lifecycle';

export function syntheticGraceMs(value = process.env.SAURES_SYNTHETIC_GRACE_MS): number {
  if (value === undefined) return 3500;
  if (!/^[1-9][0-9]{2,4}$/.test(value) || Number(value) < 500 || Number(value) > 15000) {
    throw new Error('Invalid synthetic shutdown grace');
  }
  return Number(value);
}

export function installShutdown(app: INestApplication, outbox: OutboxLifecycle, graceMs: number) {
  let stopping = false;
  function shutdown() {
    if (stopping) return;
    stopping = true;
    const deadline = setTimeout(() => {
      console.error('Synthetic API shutdown deadline exceeded');
      process.exit(1);
    }, graceMs);
    // Keep readiness observable while draining. app.close alone would call
    // Database.onModuleDestroy before Nest's later shutdown hooks.
    void outbox.drain().then(() => app.close()).then(() => {
      clearTimeout(deadline);
      process.removeListener('SIGTERM', shutdown);
      process.removeListener('SIGINT', shutdown);
    }).catch(() => {
      console.error('Synthetic API shutdown failed');
      process.exit(1);
    });
  }
  process.on('SIGTERM', shutdown);
  process.on('SIGINT', shutdown);
}
