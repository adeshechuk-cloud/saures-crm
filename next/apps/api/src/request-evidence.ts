import { randomUUID } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';

export function requestEvidence(_request: IncomingMessage, response: ServerResponse, next: () => void) {
  const requestId = randomUUID();
  response.setHeader('X-Request-Id', requestId);
  if (process.env.SAURES_PILOT_HTTP_LOG === '1') {
    const started = process.hrtime.bigint();
    response.once('finish', () => {
      process.stdout.write(JSON.stringify({
        event: 'http.request.completed',
        requestId,
        statusCode: response.statusCode,
        durationMs: Number((process.hrtime.bigint() - started) / 1000000n),
      }) + '\n');
    });
  }
  next();
}
