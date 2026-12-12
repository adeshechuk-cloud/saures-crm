import { Injectable, OnApplicationBootstrap } from '@nestjs/common';
import { Database } from './db';
import { InternalOutboxWorker, syntheticCoreVersion } from './internal-outbox-worker';

const intervalMs = 250;
const maxBackoffMs = 4000;

@Injectable()
export class OutboxLifecycle implements OnApplicationBootstrap {
  private worker?: InternalOutboxWorker;
  private running?: Promise<void>;
  private timer?: ReturnType<typeof setTimeout>;
  private failures = 0;
  draining = false;

  constructor(private readonly db: Database) {}

  async onApplicationBootstrap() {
    const enabled = process.env.SAURES_SYNTHETIC_OUTBOX;
    if (enabled === undefined || enabled === '0') return;
    if (enabled !== '1' || process.env.SAURES_PILOT_DEMO !== '1') {
      throw new Error('Worker requires an explicit synthetic opt-in');
    }
    await this.checkSchema();
    await this.db.$queryRaw`SELECT event_id FROM saures_core_dev.runtime_projection LIMIT 0`;
    if (this.draining) return;
    this.worker = new InternalOutboxWorker(this.db, new Map([
      ['core.synthetic.projection', {
        id: 'core-runtime-projection',
        schemaVersion: 1,
        async apply(tx, event, worker) {
          await tx.$queryRaw`
            SELECT 1 FROM saures_core_dev.write_runtime_projection(
              ${event.event_id}::uuid, ${worker}::uuid, ${event.lease_generation}, ${syntheticCoreVersion}::int
            )`;
        },
      }],
    ]));
    this.schedule(intervalMs);
  }

  async verifyReady() {
    if (this.worker) await this.checkSchema();
  }

  private async checkSchema() {
    await this.db.$queryRaw`
      SELECT 1 FROM saures_core_dev.require_runtime_version(${syntheticCoreVersion}::int)`;
  }

  get status() {
    return this.draining ? 'draining' : this.failures ? 'backoff' : this.worker ? 'polling' : 'disabled';
  }

  private schedule(delay: number) {
    if (this.draining) return;
    this.timer = setTimeout(() => {
      this.running = this.poll();
    }, delay);
  }

  private async poll() {
    try {
      await this.worker?.runOnce();
      this.failures = 0;
    } catch {
      this.failures = Math.min(this.failures + 1, 4);
      if (this.failures === 1 && !this.draining) console.warn('Synthetic Core poll temporarily unavailable');
    } finally {
      this.schedule(Math.min(maxBackoffMs, intervalMs * 2 ** this.failures));
    }
  }

  async drain() {
    this.draining = true;
    clearTimeout(this.timer);
    try {
      await this.worker?.stop().catch(() => undefined);
    } finally {
      await this.running;
    }
  }
}
