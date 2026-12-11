import { Controller, ForbiddenException, Get, Req, UseGuards } from '@nestjs/common';
import { Database } from './db';
import { OutboxLifecycle } from './outbox-lifecycle';
import { AuthGuard, Request } from './auth';
import { CORE_DIAGNOSTICS, VERSIONED_API } from './openapi';

type Manifest = Readonly<{
  id: string;
  dependsOn: readonly string[];
}>;

const modules: readonly Manifest[] = [
  { id: 'database', dependsOn: [] },
  { id: 'health', dependsOn: ['database'] },
  { id: 'auth', dependsOn: ['database'] },
  { id: 'core-diagnostics', dependsOn: ['auth'] },
];

export function dependencyOrder(manifests: readonly Manifest[]): string[] {
  const index = new Map(manifests.map(module => [module.id, module.dependsOn]));
  if (index.size !== manifests.length) throw new Error('Duplicate Core module');
  const visiting = new Set<string>();
  const resolved = new Set<string>();
  function visit(id: string) {
    if (resolved.has(id)) return;
    if (visiting.has(id)) throw new Error('Core module dependency cycle');
    const dependencies = index.get(id);
    if (!dependencies) throw new Error('Missing Core module dependency');
    visiting.add(id);
    dependencies.forEach(visit);
    visiting.delete(id);
    resolved.add(id);
  }
  manifests.forEach(module => visit(module.id));
  return [...resolved];
}

const order = dependencyOrder(modules);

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
    return {
      queue: {state, counts},
      scope: 'synthetic-core',
      dependencyOrder: order,
      featureFlags: {
        liveModelTransport: false,
        genericHttpTransport: false,
        externalDispatch: false,
      },
    };
  }
}
