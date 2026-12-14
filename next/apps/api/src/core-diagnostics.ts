import { Controller, ForbiddenException, Get, Req, UseGuards } from '@nestjs/common';
import { Database } from './db';
import { OutboxLifecycle } from './outbox-lifecycle';
import { AuthGuard, Request } from './auth';
import { requestMetrics, requestTraces } from './request-evidence';
import { coreEventTraces } from './core-event-evidence';
import { CORE_DIAGNOSTICS, VERSIONED_API } from './openapi';
import { coreModuleManifest, dependencyOrder, resolveModuleAvailability } from '../../../packages/core/module-manifest';

export { dependencyOrder };
const moduleResolution = resolveModuleAvailability(coreModuleManifest);

@Controller(VERSIONED_API)
@UseGuards(AuthGuard)
export class CoreDiagnosticsController {
  constructor(private readonly db: Database, private readonly outbox: OutboxLifecycle) {}

  @Get(CORE_DIAGNOSTICS)
  async diagnostics(@Req() request: Request) {
    if (request.actor.role !== 'admin') throw new ForbiddenException();
    const state = this.outbox.status;
    let counts: {state: string; events: number}[] | null = null;
    if (state === 'polling' || state === 'draining') {
      try {
        counts = await this.db.$queryRaw<{state: string; events: number}[]>`
          SELECT state, events::integer FROM saures_core_dev.queue_metrics ORDER BY state`;
      } catch {
        // Queue details can be unavailable during database recovery.
      }
    }
    let postgres: {
      connections: number; visibleLockWaits: number; deadlocks: string; rollbacks: string;
    } | null = null;
    try {
      const [row] = await this.db.$queryRaw<NonNullable<typeof postgres>[]>`
        SELECT numbackends AS connections, deadlocks::text AS deadlocks, xact_rollback::text AS rollbacks,
          (SELECT count(*)::integer FROM pg_stat_activity
           WHERE datname=current_database() AND wait_event_type='Lock') AS "visibleLockWaits"
        FROM pg_stat_database WHERE datname=current_database()`;
      postgres = row ?? null;
    } catch {
      // Observability is best effort. An unavailable view is not a zero gauge.
    }
    const memory = process.memoryUsage();
    const cpu = process.cpuUsage();
    return {
      queue: {state, counts},
      monitoring: {
        http: requestMetrics(),
        traces: requestTraces(),
        coreEvents: coreEventTraces(),
        postgres,
        process: {
          rssBytes: memory.rss, heapUsedBytes: memory.heapUsed,
          cpuUserMicros: cpu.user, cpuSystemMicros: cpu.system,
        },
      },
      scope: 'synthetic-core',
      dependencyOrder: moduleResolution.order,
      modules: moduleResolution.modules,
      featureFlags: {
        liveModelTransport: false,
        genericHttpTransport: false,
        externalDispatch: false,
      },
    };
  }
}
