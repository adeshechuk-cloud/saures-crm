import { CanActivate, Controller, Get, Header, Injectable, NotFoundException, Param, StreamableFile, UseGuards } from '@nestjs/common';
import { createReadStream } from 'node:fs';
import { dirname, join } from 'node:path';
import { RECENT_TRACE_LIMIT } from './request-evidence';

export const VERSIONED_API = 'api/v1';
export const HEALTH_LIVE = 'health/live';
export const HEALTH_READY = 'ready';
export const CORE_DIAGNOSTICS = 'admin/core';

const okResponse = {
  description: 'Компонент доступен',
  content: {
    'application/json': {
      schema: { type: 'object', required: ['ok'], properties: { ok: { type: 'boolean', enum: [true] } } },
    },
  },
};

const nonnegativeInteger = { type: 'integer', minimum: 0 };
const requestTrace = {
  type: 'object',
  additionalProperties: false,
  required: ['requestId', 'route', 'method', 'statusCode', 'durationMs', 'database'],
  properties: {
    requestId: { type: 'string', format: 'uuid' },
    route: { type: 'string', maxLength: 111 },
    method: { type: 'string', enum: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'OTHER'] },
    statusCode: { type: 'integer', minimum: 100, maximum: 599 },
    durationMs: nonnegativeInteger,
    database: {
      type: 'object',
      additionalProperties: false,
      required: ['operations', 'errors', 'workMicros'],
      properties: { operations: nonnegativeInteger, errors: nonnegativeInteger, workMicros: nonnegativeInteger },
    },
  },
};

const document = {
  openapi: '3.0.3',
  info: {
    title: 'SAURES CRM',
    version: '1.0.0-dev',
    description: 'Контракт синтетической диагностики W1.1.',
  },
  components: { securitySchemes: { pilotBearer: { type: 'http', scheme: 'bearer' } } },
  paths: {
    [`/${VERSIONED_API}/admin/modules`]: {
      get: {
        operationId: 'listModuleFlags', security: [{ pilotBearer: [] }],
        responses: { 200: { description: 'Состояние флагов модулей', content: { 'application/json': { schema: {
          type: 'object', additionalProperties: false, required: ['version','modules'], properties: {
            version: { type: 'integer', minimum: 1 }, modules: { type: 'array', items: {
              type: 'object', additionalProperties: false, required: ['id','enabled','mutable'], properties: {
                id: { type: 'string' }, enabled: { type: 'boolean' }, mutable: { type: 'boolean' },
              },
            } },
          },
        } } } }, 401: { description: 'Требуется активная сессия' }, 403: { description: 'Требуются права администратора' } },
      },
    },
    [`/${VERSIONED_API}/admin/modules/{id}`]: {
      patch: {
        operationId: 'updateModuleFlag', security: [{ pilotBearer: [] }],
        parameters: [{ name: 'id', in: 'path', required: true, schema: { type: 'string', enum: ['database','health','auth','outbox-lifecycle','core-diagnostics'] } }],
        requestBody: { required: true, content: { 'application/json': { schema: {
          type: 'object', additionalProperties: false, required: ['enabled','version','reason'], properties: {
            enabled: { type: 'boolean' }, version: { type: 'integer', minimum: 1 }, reason: { type: 'string', minLength: 1, maxLength: 500 },
          },
        } } } },
        responses: { 200: { description: 'Флаг обновлён; ответ содержит новую версию и запись аудита', content: { 'application/json': { schema: {
          type: 'object', additionalProperties: false, required: ['version','module','auditId'], properties: {
            version: { type: 'integer', minimum: 1 }, module: { type: 'object', required: ['id','enabled'], properties: { id: { type: 'string' }, enabled: { type: 'boolean' } } }, auditId: { type: 'string' },
          },
        } } } }, 400: { description: 'Некорректная команда или зависимость' }, 401: { description: 'Требуется активная сессия' },
          403: { description: 'Недостаточно полномочий или защищённый Auth нельзя отключить' }, 409: { description: 'Версия устарела или изменение конфликтует с зависимостями' } },
      },
    },
    [`/${VERSIONED_API}/${CORE_DIAGNOSTICS}`]: {
      get: {
        operationId: 'coreDiagnostics',
        security: [{ pilotBearer: [] }],
        responses: {
          200: {
            description: 'Диагностика синтетического контура',
            content: {
              'application/json': {
                schema: {
                  type: 'object',
                  required: ['scope', 'dependencyOrder', 'modules', 'featureFlags', 'queue', 'monitoring'],
                  properties: {
                    scope: { type: 'string', enum: ['synthetic-core'] },
                    monitoring: {
                      type: 'object',
                      description: 'Агрегаты процесса, HTTP и PostgreSQL и последние HTTP→DB связи без входных данных',
                      required: ['traces'],
                      properties: {
                        traces: {
                          type: 'object',
                          required: ['limit', 'recent'],
                          properties: {
                            limit: { type: 'integer', enum: [RECENT_TRACE_LIMIT] },
                            recent: { type: 'array', maxItems: RECENT_TRACE_LIMIT, items: requestTrace },
                          },
                        },
                      },
                    },
                    queue: {
                      type: 'object', required: ['state', 'counts'],
                      properties: {
                        state: { type: 'string', enum: ['disabled', 'polling', 'backoff', 'draining'] },
                        counts: {
                          type: 'array', nullable: true, items: {
                            type: 'object', required: ['state', 'events'],
                            properties: { state: { type: 'string' }, events: { type: 'integer', minimum: 0 } },
                          },
                        },
                      },
                    },
                    dependencyOrder: { type: 'array', items: { type: 'string' } },
                    modules: { type: 'array', items: { type: 'object', required: ['id','available','unavailableReasons','unavailableOptionalDependencies'], properties: {
                      id: { type: 'string' }, available: { type: 'boolean' },
                      unavailableReasons: { type: 'array', items: { type: 'string' } },
                      unavailableOptionalDependencies: { type: 'array', items: { type: 'string' } },
                    } } },
                    featureFlags: { type: 'object', additionalProperties: { type: 'boolean', enum: [false] } },
                  },
                },
              },
            },
          },
          401: { description: 'Требуется активная сессия' },
          403: { description: 'Требуются полномочия администратора пилота' },
        },
      },
    },
    [`/${VERSIONED_API}/${HEALTH_LIVE}`]: {
      get: { operationId: 'healthLive', responses: { 200: okResponse } },
    },
    [`/${VERSIONED_API}/${HEALTH_READY}`]: {
      get: {
        operationId: 'healthReady',
        responses: {
          200: okResponse,
          503: {
            description: 'Обязательная база данных недоступна',
            content: {
              'application/json': {
                schema: {
                  type: 'object', required: ['statusCode', 'message'],
                  properties: { statusCode: { type: 'integer', enum: [503] }, message: { type: 'string' } },
                },
              },
            },
          },
        },
      },
    },
  },
};

const swaggerAssets = {
  'swagger-ui.css': 'text/css; charset=utf-8',
  'swagger-ui-bundle.js': 'text/javascript; charset=utf-8',
};
const swaggerDirectory = dirname(require.resolve('swagger-ui-dist/package.json'));

@Injectable()
export class ApiDocumentationGuard implements CanActivate {
  canActivate() {
    if (process.env.SAURES_PILOT_DOCS !== '1') throw new NotFoundException();
    return true;
  }
}

@Controller(VERSIONED_API)
@UseGuards(ApiDocumentationGuard)
export class ApiDocumentationController {
  @Get('openapi.json')
  schema() {
    return document;
  }

  @Get('docs')
  @Header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
  @Header('X-Frame-Options', 'DENY')
  @Header('Content-Type', 'text/html; charset=utf-8')
  page() {
    return `<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>SAURES CRM OpenAPI</title>
<link rel="stylesheet" href="/api/v1/docs/swagger-ui.css"></head>
<body><div id="swagger-ui"></div><script src="/api/v1/docs/swagger-ui-bundle.js"></script>
<script src="/api/v1/docs/init.js"></script></body></html>`;
  }

  @Get('docs/init.js')
  @Header('Content-Type', 'text/javascript; charset=utf-8')
  initializer() {
    return "SwaggerUIBundle({url:'/api/v1/openapi.json',dom_id:'#swagger-ui',validatorUrl:null,supportedSubmitMethods:[],queryConfigEnabled:false});";
  }

  @Get('docs/:asset')
  asset(@Param('asset') asset: string) {
    if (!Object.hasOwn(swaggerAssets, asset)) throw new NotFoundException();
    const name = asset as keyof typeof swaggerAssets;
    return new StreamableFile(createReadStream(join(swaggerDirectory, name)), { type: swaggerAssets[name] });
  }
}
