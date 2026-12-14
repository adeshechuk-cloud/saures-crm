import { transitionSyntheticIncident } from './synthetic-incident';

type Incident = Parameters<typeof transitionSyntheticIncident>[0];
type Transition = Parameters<typeof transitionSyntheticIncident>[2];
type State = Incident['state'];
const states: readonly State[] = ['OPEN', 'TRIAGED', 'CONTAINED', 'RESOLVED', 'REVIEWED'];
const severities = ['low', 'medium', 'high', 'critical'] as const;
type Severity = typeof severities[number];
export type StoredIncident = Incident & Readonly<{ severity: Severity; systems: readonly string[] }>;
type Context = Readonly<{ actorId: string; scope: string; session: string; correlationId: string }>;
type Grants = Readonly<{ actorId: string; scope: string; mayRead: boolean; mayRespond: boolean; mayContain: boolean }>;
type Notice = Readonly<{ incidentId: string; state: State }>;
type Audit = Readonly<{
  incidentId: string; scope: string; actorId: string; correlationId: string;
  action: 'incident.register' | 'incident.transition'; fromVersion: number; toVersion: number;
  fromState: State | null; toState: State;
}>;
type Registration = Readonly<{ id: string; severity: Severity; systems: readonly string[]; eventSha256: string }>;
type Tx = Readonly<{
  /** Security reloads and holds current session/grants through the transaction. */
  authorize(context: Context): Promise<Grants | null>;
  /** Check and hold current evidence ACL in the same scope and transaction. */
  mayReadEvidence(context: Context, digest: string): Promise<boolean>;
  /** Lock the scoped incident for writes. */
  load(scope: string, id: string): Promise<StoredIncident | null>;
  /** Persist incident, audit and redacted notification intent atomically. */
  insert(record: StoredIncident, audit: Audit, notice: Notice): Promise<boolean>;
  /** Compare-and-swap on scope, ID and version; same atomicity as insert. */
  replace(expectedVersion: number, record: StoredIncident, audit: Audit, notice: Notice): Promise<boolean>;
}>;
export type IncidentStore = Readonly<{ transaction<T>(work: (tx: Tx) => Promise<T>): Promise<T> }>;

const identifier = (value: unknown): value is string => typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,80}$/.test(value);
const digest = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
const text = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0 && value.length <= 4096;
const version = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 1;
function contextOf(input: Context): Context {
  if (!input || !identifier(input.actorId) || !identifier(input.scope) || !text(input.session) ||
      typeof input.correlationId !== 'string' || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(input.correlationId)) {
    throw Error('Invalid incident context');
  }
  return { actorId: input.actorId, scope: input.scope, session: input.session, correlationId: input.correlationId.toLowerCase() };
}
function systemsOf(input: readonly string[]): readonly string[] {
  if (!Array.isArray(input) || input.length === 0 || input.length > 32) throw Error('Invalid incident systems');
  const systems = Array.from(input);
  if (!systems.every(identifier) || new Set(systems).size !== systems.length) throw Error('Invalid incident systems');
  return systems;
}
async function grant(tx: Tx, context: Context, write: boolean): Promise<Grants> {
  const access = await tx.authorize(context);
  if (!access || access.actorId !== context.actorId || access.scope !== context.scope ||
      access.mayRead !== true || (write && access.mayRespond !== true)) throw Error('Incident access denied');
  return access;
}
async function evidenceAccess(tx: Tx, context: Context, value: string) {
  if (await tx.mayReadEvidence(context, value) !== true) throw Error('Incident evidence access denied');
}
async function load(tx: Tx, context: Context, id: string): Promise<StoredIncident> {
  const row = await tx.load(context.scope, id);
  if (!row || row.scope !== context.scope || row.id !== id) throw Error('Incident unavailable');
  if (!states.includes(row.state) || !version(row.version) || !severities.includes(row.severity) ||
      !Array.isArray(row.evidence) || !Array.from(row.evidence).every(digest) ||
      new Set(row.evidence).size !== row.evidence.length || row.evidence.length === 0 ||
      (row.state === 'OPEN' ? row.responsePlan !== null : !text(row.responsePlan)) ||
      (row.state === 'RESOLVED' || row.state === 'REVIEWED' ? !text(row.resolution) : row.resolution !== null)) {
    throw Error('Invalid persisted incident');
  }
  return { id: row.id, scope: row.scope, state: row.state, version: row.version, severity: row.severity,
    systems: systemsOf(row.systems), evidence: [...row.evidence], responsePlan: row.responsePlan, resolution: row.resolution };
}
function noticeOf(row: StoredIncident): Notice { return { incidentId: row.id, state: row.state }; }
function auditOf(context: Context, row: StoredIncident, previous: StoredIncident | null): Audit {
  return { incidentId: row.id, scope: context.scope, actorId: context.actorId, correlationId: context.correlationId,
    action: previous === null ? 'incident.register' : 'incident.transition',
    fromVersion: previous?.version ?? 0, toVersion: row.version, fromState: previous?.state ?? null, toState: row.state };
}

export async function registerSyntheticIncident(store: IncidentStore, input: Context, command: Registration) {
  const context = contextOf(input);
  if (!command || !identifier(command.id) || !severities.includes(command.severity) || !digest(command.eventSha256)) {
    throw Error('Invalid incident registration');
  }
  const row: StoredIncident = { id: command.id, scope: context.scope, severity: command.severity,
    systems: systemsOf(command.systems), state: 'OPEN', version: 1, evidence: [command.eventSha256],
    responsePlan: null, resolution: null };
  return store.transaction(async tx => {
    await grant(tx, context, true);
    await evidenceAccess(tx, context, row.evidence[0]);
    if (await tx.insert(row, auditOf(context, row, null), noticeOf(row)) !== true) throw Error('Incident registration conflict');
    return { ...noticeOf(row), version: row.version };
  });
}

export async function readSyntheticIncident(store: IncidentStore, input: Context, id: string): Promise<StoredIncident> {
  const context = contextOf(input);
  if (!identifier(id)) throw Error('Invalid incident ID');
  return store.transaction(async tx => {
    await grant(tx, context, false);
    const row = await load(tx, context, id);
    const evidence: string[] = [];
    for (const hash of row.evidence) if (await tx.mayReadEvidence(context, hash) === true) evidence.push(hash);
    return { ...row, evidence };
  });
}

export async function changeSyntheticIncident(store: IncidentStore, input: Context, id: string, command: Transition) {
  const context = contextOf(input);
  if (!identifier(id) || !command || !version(command.expectedVersion) || !states.includes(command.state) ||
      (command.evidenceSha256 !== undefined && !digest(command.evidenceSha256)) ||
      (command.responsePlan !== undefined && !text(command.responsePlan)) ||
      (command.resolution !== undefined && !text(command.resolution))) throw Error('Invalid incident command');
  const change: Transition = { expectedVersion: command.expectedVersion, state: command.state,
    evidenceSha256: command.evidenceSha256, responsePlan: command.responsePlan, resolution: command.resolution };
  return store.transaction(async tx => {
    const access = await grant(tx, context, true);
    if (change.state === 'CONTAINED' && access.mayContain !== true) throw Error('Incident access denied');
    const row = await load(tx, context, id);
    if (change.evidenceSha256 !== undefined) await evidenceAccess(tx, context, change.evidenceSha256);
    const result = transitionSyntheticIncident(row, { actorId: context.actorId, scope: context.scope,
      mayRespond: true, mayContain: access.mayContain === true }, change);
    const next: StoredIncident = { ...row, ...result.incident };
    if (await tx.replace(row.version, next, auditOf(context, next, row), noticeOf(next)) !== true) {
      throw Error('Incident version conflict');
    }
    return { ...noticeOf(next), version: next.version };
  });
}
