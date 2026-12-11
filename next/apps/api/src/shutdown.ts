import type { INestApplication } from '@nestjs/common';
import { OutboxLifecycle } from './outbox-lifecycle';

export function installShutdown(app: INestApplication, outbox: OutboxLifecycle) {
  let stopping = false;
  function shutdown() {
    if (stopping) return;
    stopping = true;
    const deadline = setTimeout(() => {
      console.error('Synthetic API shutdown deadline exceeded');
      process.exit(1);
    }, 3500);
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
