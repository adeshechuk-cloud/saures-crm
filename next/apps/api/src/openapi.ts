import { Controller, Get, Header, NotFoundException, Param, StreamableFile } from '@nestjs/common';
import { createReadStream } from 'node:fs';
import { dirname, join } from 'node:path';

export const VERSIONED_API = 'api/v1';
export const HEALTH_LIVE = 'health/live';
export const HEALTH_READY = 'ready';

const okResponse = {
  description: 'Компонент доступен',
  content: {
    'application/json': {
      schema: { type: 'object', required: ['ok'], properties: { ok: { type: 'boolean', enum: [true] } } },
    },
  },
};

const document = {
  openapi: '3.0.3',
  info: {
    title: 'SAURES CRM',
    version: '1.0.0-dev',
    description: 'Контракт W1.1 для маршрутов состояния платформы.',
  },
  paths: {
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

@Controller(VERSIONED_API)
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
