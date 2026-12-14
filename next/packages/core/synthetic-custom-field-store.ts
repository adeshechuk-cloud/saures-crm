import { validateCustomField, inspectCustomFieldRevision, type CustomFieldDefinition } from './custom-field-schema';

type Identity = Readonly<Pick<CustomFieldDefinition, 'scope' | 'entity' | 'code'>>;
type Context = Readonly<{ actorId: string; scope: string; session: string; correlationId: string }>;
type Grant = Readonly<{ actorId: string; scope: string; mayManage: boolean }>;
type Audit = Identity & Readonly<{ actorId: string; correlationId: string; fromVersion: number; toVersion: number }>;
type Tx = Readonly<{
  /** Reload and hold the current Security grant until transaction completion. */
  authorize(context: Context, identity: Identity): Promise<Grant | null>;
  /** Serialize changes and domain value writes for this identity, including absent definitions. */
  lock(identity: Identity): Promise<void>;
  current(identity: Identity): Promise<CustomFieldDefinition | null>;
  /** Domain-owned complete snapshot: missing values must be represented by null. */
  values(identity: Identity): Promise<Iterable<unknown>>;
  /** Atomically append immutable revision, advance current pointer and record audit. */
  append(expectedVersion: number, definition: CustomFieldDefinition, audit: Audit): Promise<boolean>;
}>;
export type CustomFieldStore = Readonly<{ transaction<T>(work: (tx: Tx) => Promise<T>): Promise<T> }>;

function snapshot(context: Context, proposed: CustomFieldDefinition) {
  if (!context || typeof context.actorId !== 'string' || !context.actorId.trim() ||
      typeof context.session !== 'string' || !context.session.trim() ||
      typeof context.correlationId !== 'string' ||
      !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(context.correlationId) ||
      !proposed || proposed.scope !== context.scope) throw Error('Invalid custom field context');
  const definition: CustomFieldDefinition = { scope: proposed.scope, entity: proposed.entity, code: proposed.code,
    type: proposed.type, required: proposed.required, version: proposed.version };
  validateCustomField(definition);
  return { definition, identity: {scope: definition.scope, entity: definition.entity, code: definition.code},
    context: { actorId: context.actorId, scope: context.scope, session: context.session,
      correlationId: context.correlationId.toLowerCase() } };
}

async function inspect(tx: Tx, context: Context, identity: Identity, definition: CustomFieldDefinition) {
  const grant = await tx.authorize(context, identity);
  if (!grant || grant.actorId !== context.actorId || grant.scope !== context.scope || grant.mayManage !== true) {
    throw Error('Custom field access denied');
  }
  await tx.lock(identity);
  const current = await tx.current(identity);
  if (current) {
    validateCustomField(current);
    if (current.scope !== identity.scope || current.entity !== identity.entity || current.code !== identity.code) {
      throw Error('Invalid persisted custom field identity');
    }
    const report = inspectCustomFieldRevision(current, definition, await tx.values(identity));
    return { ...report, fromVersion: current.version };
  }
  if (definition.version !== 1) throw Error('Custom field identity or version conflict');
  // New required fields must not silently invalidate existing entities.
  const baseline = { ...definition, version: 1, required: false };
  const report = inspectCustomFieldRevision(baseline, { ...definition, version: 2 }, await tx.values(identity));
  return { ...report, fromVersion: 0 };
}

export async function inspectSyntheticCustomField(store: CustomFieldStore, request: Context, proposed: CustomFieldDefinition) {
  const { context, identity, definition } = snapshot(request, proposed);
  return store.transaction(tx => inspect(tx, context, identity, definition));
}

export async function publishSyntheticCustomField(store: CustomFieldStore, request: Context, proposed: CustomFieldDefinition) {
  const { context, identity, definition } = snapshot(request, proposed);
  return store.transaction(async tx => {
    // Recompute compatibility under the same lock as publication; never trust a prior dry-run.
    const report = await inspect(tx, context, identity, definition);
    if (!report.compatible) throw Error('Custom field migration required');
    const audit: Audit = { ...identity, actorId: context.actorId, correlationId: context.correlationId,
      fromVersion: report.fromVersion, toVersion: definition.version };
    if (await tx.append(report.fromVersion, definition, audit) !== true) throw Error('Custom field version conflict');
    return definition;
  });
}
