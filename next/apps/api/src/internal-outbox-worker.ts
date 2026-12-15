import { randomUUID } from 'node:crypto';
import type { Prisma, PrismaClient } from '@prisma/client';
import { recordCoreEventTrace } from './core-event-evidence';

export const syntheticCoreVersion = 7;

type Event = {
  event_id: string;
  event_type: string;
  schema_version: number;
  lease_generation: bigint;
  correlation_id: string;
  causation_id: string | null;
  payload: Prisma.JsonValue;
};

type Handler = Readonly<{
  id: string;
  schemaVersion: number;
  apply(tx: Prisma.TransactionClient, event: Event, worker: string): Promise<void>;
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

  private async dispatch() {
    const [event] = await this.db.$queryRaw<Event[]>`
      SELECT event_id, event_type, schema_version, lease_generation, correlation_id, causation_id, payload
      FROM saures_core_dev.claim_internal(${this.owner}::uuid, ${syntheticCoreVersion}::int)`;
    if (!event) return false;

    try {
      const handler = this.handlers.get(event.event_type);
      if (!handler || handler.schemaVersion !== event.schema_version) {
        throw new Error('Unregistered internal event contract');
      }
      await this.db.$transaction(async tx => {
        const [receipt] = await tx.$queryRaw<{ accepted: boolean }[]>`
          SELECT saures_core_dev.receive_internal(
            ${event.event_id}::uuid, ${this.owner}::uuid, ${event.lease_generation}, ${handler.id}, ${syntheticCoreVersion}::int
          ) AS accepted`;
        // Keep the claimed identity and lease separate from the handler input.
        if (receipt.accepted) await handler.apply(tx, { ...event }, this.owner);
        if (!await this.finish(tx, event, 'done')) throw new Error('Internal lease expired');
      });
    } catch {
      // The former business transaction has rolled back before requesting a retry.
      try {
        const applied = await this.db.$transaction(tx => this.finish(tx, event, 'retry'));
        recordCoreEventTrace(event, applied ? 'retry-transition-committed' : 'lease-not-applied');
      } catch (error) {
        recordCoreEventTrace(event, 'retry-transition-failed');
        throw error;
      }
      return true;
    }
    // Only report the completion after the enclosing transaction resolves.
    recordCoreEventTrace(event, 'committed');
    return true;
  }

  private async finish(tx: Prisma.TransactionClient, event: Event, outcome: 'done' | 'retry') {
    const [result] = await tx.$queryRaw<{ applied: boolean }[]>`
      SELECT saures_core_dev.finish_internal(
        ${event.event_id}::uuid, ${this.owner}::uuid, ${event.lease_generation}, ${outcome}, ${syntheticCoreVersion}::int
      ) AS applied`;
    return result.applied;
  }
}
