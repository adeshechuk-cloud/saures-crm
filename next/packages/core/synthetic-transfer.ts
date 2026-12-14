import { createHash, randomUUID } from 'node:crypto';
import { prepareTransferBatch, type OwnedRecord } from './organization';

type Domain = 'crm' | 'tasks' | 'projects';
type Context = Readonly<{ actorId: string; scope: string; session: string }>;
type Selection = Readonly<{ id: string; version: number }>;
type Plan = Readonly<{
  previewId: string; domain: Domain; from: string; to: string; items: readonly Selection[];
}>;
type Preview = Readonly<{ actorId: string; scope: string; plan: Plan }>;
type Applied = Readonly<{ status: 'applied'; count: number }>;
type Outcome = Applied | Readonly<{ status: 'conflict'; unresolved: readonly string[] }>;
type Receipt = Readonly<{ fingerprint: string; result: Applied }>;
type Audit = Readonly<{
  action: 'responsibility.transfer'; scope: string; actorId: string; previewId: string;
  from: string; to: string; domain: Domain; count: number; correlationId: string;
}>;
type CompletionEvent = Readonly<{
  kind: 'organization.transfer.completed'; scope: string; domain: Domain; previewId: string; count: number;
  correlationId: string;
}>;
type Tx = Readonly<{
  /** Reload active Auth session and transfer rights. Validate both employees and scope. */
  authorize(context: Context, from: string, to: string): Promise<boolean>;
  /** Domain owner returns the scoped rows. Apply implementations lock them. */
  load(scope: string, ids: readonly string[]): Promise<readonly OwnedRecord[]>;
  savePreview(preview: Preview): Promise<void>;
  loadPreview(scope: string, actorId: string, id: string): Promise<Preview | null>;
  /** Serialize the receipt key in this domain and scope until the transaction ends. */
  lockReceipt(scope: string, actorId: string, key: string): Promise<Receipt | null>;
  /** Atomically persist domain updates, audit and owner-controlled outbox event. */
  commit(records: readonly OwnedRecord[], audit: Audit, event: CompletionEvent): Promise<void>;
  saveReceipt(scope: string, actorId: string, key: string, receipt: Receipt): Promise<void>;
}>;

export type TransferOwner = Readonly<{
  domain: Domain;
  /** Callback work and its writes all use the same transaction, which rolls back on any failure. */
  transaction<T>(work: (tx: Tx) => Promise<T>): Promise<T>;
}>;

function nonempty(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function ownerContext(owner: TransferOwner, context: Context, plan: Plan) {
  if (!['crm', 'tasks', 'projects'].includes(owner.domain) || owner.domain !== plan.domain ||
      !nonempty(context.actorId) || !nonempty(context.scope) || !nonempty(context.session) || !nonempty(plan.previewId) ||
      !nonempty(plan.from) || !nonempty(plan.to) || plan.from === plan.to || plan.items.length === 0 || plan.items.length > 100 ||
      plan.items.some(item => !nonempty(item.id) || !Number.isSafeInteger(item.version) || item.version < 1) ||
      new Set(plan.items.map(item => item.id)).size !== plan.items.length) {
    throw Error('Invalid transfer plan');
  }
}

// A domain adapter must return only the selected records, at most once each.
function checkedRecords(records: readonly OwnedRecord[], plan: Plan): readonly OwnedRecord[] {
  const ids = new Set(plan.items.map(item => item.id));
  const seen = new Set<string>();
  if (!Array.isArray(records) || records.length > ids.size) throw Error('Invalid transfer adapter records');
  for (const record of records) {
    if (!record || !ids.has(record.id) || seen.has(record.id) ||
        !nonempty(record.ownerId) || !nonempty(record.authorId) ||
        typeof record.closed !== 'boolean' || !Number.isSafeInteger(record.version) || record.version < 1) {
      throw Error('Invalid transfer adapter records');
    }
    seen.add(record.id);
  }
  return records;
}

function fingerprint(plan: Plan) {
  const items = [...plan.items].sort((a, b) => a.id < b.id ? -1 : a.id === b.id ? 0 : 1);
  return createHash('sha256').update(JSON.stringify([
    plan.previewId, plan.domain, plan.from, plan.to, items.map(item => [item.id, item.version]),
  ])).digest('hex');
}

function copyPlan(plan: Plan): Plan {
  // Validate the container before mapping, including sparse arrays and oversized input.
  if (!plan || typeof plan !== 'object' || !Array.isArray(plan.items) ||
      plan.items.length === 0 || plan.items.length > 100) {
    throw Error('Invalid transfer plan');
  }
  const items: Selection[] = [];
  for (const item of plan.items) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) {
      throw Error('Invalid transfer plan');
    }
    items.push({ id: item.id, version: item.version });
  }
  return { previewId: plan.previewId, domain: plan.domain, from: plan.from, to: plan.to, items };
}

export async function previewTransfer(owner: TransferOwner, request: Context, selection: Plan) {
  const context = { ...request };
  const plan = copyPlan(selection);
  ownerContext(owner, context, plan);
  return owner.transaction(async tx => {
    if (!await tx.authorize(context, plan.from, plan.to)) throw Error('Transfer unavailable');
    const records = checkedRecords(await tx.load(context.scope, plan.items.map(item => item.id)), plan);
    prepareTransferBatch(records, plan.items, plan.from, plan.to);
    await tx.savePreview({ actorId: context.actorId, scope: context.scope, plan });
    return { count: plan.items.length, plan: copyPlan(plan) };
  });
}

export async function applyTransfer(
  owner: TransferOwner,
  request: Context,
  selection: Plan,
  idempotencyKey: string,
  correlationId: string = randomUUID(),
): Promise<Outcome> {
  if (typeof correlationId !== 'string' ||
      !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(correlationId)) {
    throw Error('Invalid transfer correlation ID');
  }
  // Diagnostic metadata is not part of the idempotency fingerprint. A new
  // HTTP attempt must not replace the first committed event's correlation.
  const correlation = correlationId.toLowerCase();
  const context = { ...request };
  const plan = copyPlan(selection);
  ownerContext(owner, context, plan);
  if (typeof idempotencyKey !== 'string' || !/^[A-Za-z0-9_-]{1,80}$/.test(idempotencyKey)) throw Error('Invalid idempotency key');
  const digest = fingerprint(plan);
  return owner.transaction(async tx => {
    if (!await tx.authorize(context, plan.from, plan.to)) throw Error('Transfer unavailable');
    const preview = await tx.loadPreview(context.scope, context.actorId, plan.previewId);
    if (!preview || preview.scope !== context.scope || preview.actorId !== context.actorId ||
        fingerprint(preview.plan) !== digest) throw Error('Transfer preview mismatch');
    const receipt = await tx.lockReceipt(context.scope, context.actorId, idempotencyKey);
    if (receipt) {
      if (receipt.fingerprint !== digest) throw Error('Transfer idempotency conflict');
      if (receipt.result?.status !== 'applied' || receipt.result.count !== plan.items.length) {
        throw Error('Invalid transfer receipt');
      }
      return { status: 'applied', count: receipt.result.count };
    }

    const records = checkedRecords(await tx.load(context.scope, plan.items.map(item => item.id)), plan);
    const byId = new Map(records.map(record => [record.id, record]));
    const unresolved = plan.items.filter(item => {
      const record = byId.get(item.id);
      return !record || record.closed || record.ownerId !== plan.from || record.version !== item.version;
    }).map(item => item.id);
    if (unresolved.length) return { status: 'conflict', unresolved };

    const changed = prepareTransferBatch(records, plan.items, plan.from, plan.to);
    const audit: Audit = {
      action: 'responsibility.transfer', scope: context.scope, actorId: context.actorId,
      previewId: plan.previewId, from: plan.from, to: plan.to, domain: plan.domain, count: changed.length,
      correlationId: correlation,
    };
    await tx.commit(changed, audit, {
      kind: 'organization.transfer.completed', scope: context.scope, domain: plan.domain,
      previewId: plan.previewId, count: changed.length, correlationId: correlation,
    });
    const result: Applied = { status: 'applied', count: changed.length };
    await tx.saveReceipt(context.scope, context.actorId, idempotencyKey, { fingerprint: digest, result });
    return result;
  });
}
