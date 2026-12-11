import { randomUUID } from 'node:crypto';
import type { Prisma, PrismaClient } from '@prisma/client';

type Event = {
  event_id: string;
  event_type: string;
  schema_version: number;
  lease_generation: bigint;
  payload: Prisma.JsonValue;
};

type Handler = Readonly<{
  id: string;
  schemaVersion: number;
  apply(tx: Prisma.TransactionClient, event: Event): Promise<void>;
}>;

/** Opt-in synthetic Core worker without external handlers. */
export class InternalOutboxWorker {
  private readonly owner = randomUUID();
  private active?: Promise<boolean>;
  private stopping = false;

  constructor(
    private readonly db: PrismaClient,
    private readonly handlers: ReadonlyMap<string, Handler>,
  ) {}

  async runOnce(): Promise<boolean> {
    if (this.stopping || this.active) return false;
    this.active = this.dispatch();
    try {
      return await this.active;
    } finally {
      this.active = undefined;
    }
  }

  async stop() {
    this.stopping = true;
    await this.active;
  }

  private async transaction<T>(act: (tx: Prisma.TransactionClient) => Promise<T>) {
    return this.db.$transaction(async tx => {
      const [fence] = await tx.$queryRaw<{ locked: boolean }[]>`
        SELECT pg_try_advisory_xact_lock_shared(1533124402, 222) AS locked`;
      if (!fence.locked) throw new Error('Core migration in progress');
      return act(tx);
    });
  }

  private async dispatch() {
    const [event] = await this.db.$queryRaw<Event[]>`
      SELECT event_id, event_type, schema_version, lease_generation, payload
      FROM saures_core_dev.claim(${this.owner}::uuid, true)`;
    if (!event || this.stopping) return false;

    try {
      const handler = this.handlers.get(event.event_type);
      if (!handler || handler.schemaVersion !== event.schema_version) {
        throw new Error('Unregistered internal event contract');
      }
      await this.transaction(async tx => {
        const [receipt] = await tx.$queryRaw<{ accepted: boolean }[]>`
          SELECT saures_core_dev.receive(
            ${event.event_id}::uuid, ${this.owner}::uuid, ${event.lease_generation}, ${handler.id}
          ) AS accepted`;
        if (receipt.accepted) await handler.apply(tx, event);
        if (!await this.finish(tx, event, 'done')) throw new Error('Internal lease expired');
      });
    } catch {
      // The former business transaction has rolled back before requesting a retry.
      await this.transaction(tx => this.finish(tx, event, 'retry'));
    }
    return true;
  }

  private async finish(tx: Prisma.TransactionClient, event: Event, outcome: 'done' | 'retry') {
    const [result] = await tx.$queryRaw<{ applied: boolean }[]>`
      SELECT saures_core_dev.finish(
        ${event.event_id}::uuid, ${this.owner}::uuid, ${event.lease_generation}, ${outcome}
      ) AS applied`;
    return result.applied;
  }
}
