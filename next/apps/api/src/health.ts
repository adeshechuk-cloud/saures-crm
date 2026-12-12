import { Controller, Get, Injectable, ServiceUnavailableException } from '@nestjs/common';
import { OutboxLifecycle } from './outbox-lifecycle';
import { Database } from './db';
import { HEALTH_LIVE, HEALTH_READY, VERSIONED_API } from './openapi';

const healthResponse = { ok: true } as const;

@Injectable()
export class HealthService {
  constructor(private readonly db: Database, private readonly outbox: OutboxLifecycle) {}

  live() {
    return healthResponse;
  }

  async ready() {
    if (this.outbox.draining) throw new ServiceUnavailableException('Приложение завершает работу');
    try {
      const mode = await this.db.meta.findUnique({ where: { key: 'mode' }, select: { value: true } });
      if (mode?.value === 'demo') {
        await this.outbox.verifyReady();
        if (!this.outbox.draining) return healthResponse;
      }
    } catch {
      // Keep database diagnostics out of the unauthenticated response.
    }
    throw new ServiceUnavailableException('База данных недоступна');
  }
}

@Controller(VERSIONED_API)
export class PlatformHealthController {
  constructor(private readonly health: HealthService) {}

  @Get(HEALTH_LIVE)
  live() {
    return this.health.live();
  }

  @Get(HEALTH_READY)
  ready() {
    return this.health.ready();
  }
}

@Controller('api/pilot')
export class PilotHealthController {
  constructor(private readonly health: HealthService) {}

  @Get('health')
  live() {
    return this.health.live();
  }

  @Get(HEALTH_READY)
  ready() {
    return this.health.ready();
  }
}
