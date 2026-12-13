// Process-local synthetic diagnostics. Never store payloads, worker identities,
// error messages, aggregate IDs or client-supplied labels.
export const CORE_EVENT_TRACE_LIMIT = 64;
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const outcomes = ['committed', 'retry-transition-committed', 'lease-not-applied', 'retry-transition-failed'] as const;
export type CoreEventOutcome = typeof outcomes[number];
type Envelope = {
  event_id: string;
  correlation_id: string;
  causation_id: string | null;
  lease_generation: bigint;
};
type Trace = {
  eventId: string;
  correlationId: string;
  causationId: string | null;
  leaseGeneration: string;
  outcome: CoreEventOutcome;
};
const recent: Trace[] = [];

export function recordCoreEventTrace(event: Envelope, outcome: CoreEventOutcome): void {
  if (typeof event.event_id !== 'string' || !uuid.test(event.event_id) ||
      typeof event.correlation_id !== 'string' || !uuid.test(event.correlation_id) ||
      (event.causation_id !== null && (typeof event.causation_id !== 'string' || !uuid.test(event.causation_id))) ||
      typeof event.lease_generation !== 'bigint' || event.lease_generation < 0n ||
      event.lease_generation > 9223372036854775807n || !outcomes.includes(outcome)) return;
  if (recent.length === CORE_EVENT_TRACE_LIMIT) recent.shift();
  recent.push({
    eventId: event.event_id, correlationId: event.correlation_id,
    causationId: event.causation_id, leaseGeneration: String(event.lease_generation), outcome,
  });
}

export function coreEventTraces() {
  return { scope: 'process-local' as const, limit: CORE_EVENT_TRACE_LIMIT,
    recent: recent.map(trace => ({ ...trace })) };
}
