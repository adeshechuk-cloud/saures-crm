import { AsyncLocalStorage } from 'node:async_hooks';
import { randomUUID } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';

const buckets = [10, 50, 100, 250, 500, 1000, 5000];
const methods = new Set(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']);
const routeLimit = 128;
const fallback = 'OTHER';
export const RECENT_TRACE_LIMIT = 64;
type DatabaseWork = { operations: number; errors: number; workMicros: number };
type Trace = {
  requestId: string; route: string; method: string; statusCode: number;
  durationMs: number; database: DatabaseWork;
};
type RequestContext = { requestId: string; work: DatabaseWork; open: boolean };
const context = new AsyncLocalStorage<RequestContext>();

// Only the ID generated at our HTTP boundary is trusted. Never accept a
// caller header as a command correlation ID or use it for authorization.
export function currentRequestCorrelationId(): string | undefined {
  const scope = context.getStore();
  return scope?.open ? scope.requestId : undefined;
}
const recentTraces: Trace[] = [];

// Prisma passes only an operation callback. This layer never receives query
// names, SQL, bind parameters, model names or database error details.
export async function traceDatabaseOperation<T>(operation: () => Promise<T>): Promise<T> {
  const scope = context.getStore();
  if (!scope?.open) return operation();
  const { work } = scope;
  const started = process.hrtime.bigint();
  work.operations++;
  try {
    return await operation();
  } catch (error) {
    work.errors++;
    throw error;
  } finally {
    work.workMicros += Number((process.hrtime.bigint() - started) / 1000n);
  }
}

export function requestTraces() {
  return {
    limit: RECENT_TRACE_LIMIT,
    recent: recentTraces.map(trace => ({ ...trace, database: { ...trace.database } })),
  };
}

const measures = new Map<string, {
  route: string;
  method: string;
  requests: number;
  clientErrors: number;
  serverErrors: number;
  latencyCount: number[];
}>();

function routeMetric(request: IncomingMessage & { route?: { path?: unknown } }) {
  // Express supplies route.path from the registered handler. Neither req.url
  // nor inherited request IDs are suitable for persistent telemetry.
  const path = request.route?.path;
  const method = methods.has(request.method ?? '') ? request.method! : fallback;
  if (typeof path === 'string' && /^\/api\/(pilot|v1)\/[a-zA-Z0-9_:\-/]{1,100}$/.test(path)) {
    const key = method + ' ' + path;
    if (measures.size < routeLimit || measures.has(key)) return { key, route: path, method };
  }
  return { key: fallback, route: fallback, method: fallback };
}

export function requestMetrics() {
  return {
    latencyUpperBoundsMs: [...buckets],
    groupLimit: routeLimit + 1,
    routes: Array.from(measures.values(), measure => ({ ...measure, latencyCount: [...measure.latencyCount] })),
  };
}

export function requestEvidence(request: IncomingMessage, response: ServerResponse, next: () => void) {
  const requestId = randomUUID();
  const started = process.hrtime.bigint();
  const work: DatabaseWork = { operations: 0, errors: 0, workMicros: 0 };
  const scope: RequestContext = { requestId, work, open: true };
  response.setHeader('X-Request-Id', requestId);
  response.once('close', () => { scope.open = false; });
  response.once('finish', () => {
    scope.open = false;
    const durationMs = Number((process.hrtime.bigint() - started) / 1000000n);
    const { key, route, method } = routeMetric(request);
    const measure = measures.get(key) ?? {
      route, method, requests: 0, clientErrors: 0, serverErrors: 0,
      latencyCount: Array.from({ length: buckets.length + 1 }, () => 0),
    };
    const bucket = buckets.findIndex(upper => durationMs <= upper);
    measure.latencyCount[bucket < 0 ? buckets.length : bucket]++;
    measure.requests++;
    if (response.statusCode >= 500) measure.serverErrors++;
    else if (response.statusCode >= 400) measure.clientErrors++;
    measures.set(key, measure);

    const trace = { requestId, route, method, statusCode: response.statusCode, durationMs, database: { ...work } };
    // Keep only completed requests that entered the database client. Metric
    // collection stays available for requests without database work.
    if (work.operations) {
      if (recentTraces.length === RECENT_TRACE_LIMIT) recentTraces.shift();
      recentTraces.push(trace);
    }
    if (process.env.SAURES_PILOT_HTTP_LOG === '1') {
      process.stdout.write(JSON.stringify({ event: 'http.request.completed', ...trace }) + '\n');
    }
  });
  context.run(scope, next);
}
