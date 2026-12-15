import { allowed, tokenHash, type Actor } from './index';
import { nextAdministrationVersion } from './organization';

const permissions = ['security.roles.manage', 'orders.read', 'orders.export', 'documents.read'] as const;
type Permission = typeof permissions[number];
type RolePolicy = Readonly<{ id: string; scope: string; permissions: readonly Permission[] }>;
type Principal = Readonly<{ id: string; active: boolean; role: Actor['role'] }>;
type Policy = Readonly<{
  /** Covers assignment and active-principal changes as well as role edits. */
  version: number;
  roles: readonly RolePolicy[];
  principals: readonly Principal[];
  assignments: readonly Readonly<{ principalId: string; roleId: string; scope: string }>[];
}>;
type Revision = Readonly<{
  roleId: string;
  scope: string;
  expectedVersion: number;
  permissions: readonly unknown[];
}>;
type Context = Readonly<{ actor: Actor; correlationId: string }>;
type Audit = Readonly<{
  action: 'security.role.revise';
  actorId: string;
  correlationId: string;
  roleId: string;
  scope: string;
  expectedVersion: number;
  newVersion: number;
  granted: readonly Permission[];
  removed: readonly Permission[];
  affectedPrincipals: number;
  previewHash: string;
}>;
type PolicyTransaction = Readonly<{
  /** Rechecks the current Auth session inside this transaction. */
  authorize(context: Context): Promise<Actor | null>;
  load(): Promise<Policy>;
  /** CAS appends audit atomically. Policy revision is the permission-cache epoch. */
  commit(expectedVersion: number, next: Policy, audit: Audit): Promise<boolean>;
}>;

export type RolePolicyStore = Readonly<{
  transaction<T>(run: (tx: PolicyTransaction) => Promise<T>): Promise<T>;
}>;

function uniqueRolesInScope(policy: Policy, scope: string): boolean {
  const ids = policy.roles.filter(role => role.scope === scope).map(role => role.id);
  return new Set(ids).size === ids.length;
}

function effectivePermissions(policy: Policy, actorId: string, scope: string): Set<Permission> {
  if (!policy.principals.some(principal => principal.id === actorId && principal.active)) return new Set();
  const assigned = new Set(policy.assignments.filter(grant => grant.principalId === actorId && grant.scope === scope).map(grant => grant.roleId));
  return new Set(policy.roles.filter(role => role.scope === scope && assigned.has(role.id))
    .flatMap(role => role.permissions));
}

export function syntheticPermissionAllowed(
  policy: Policy, actor: Actor, scope: string, permission: string, cacheVersion: number,
): boolean {
  if (cacheVersion !== policy.version || !scope || !permissions.some(item => item === permission)) return false;
  if (!uniqueRolesInScope(policy, scope)) return false;
  return effectivePermissions(policy, String(actor.id), scope).has(permission as Permission);
}

function mayManage(policy: Policy, actorId: string, scope: string) {
  return policy.principals.some(principal =>
    principal.id === actorId && principal.active && allowed(principal.role, 'catalog')) &&
    effectivePermissions(policy, actorId, scope).has('security.roles.manage');
}

function validatePermissions(value: readonly unknown[]): Permission[] {
  if (!Array.isArray(value) || value.length > permissions.length) throw Error('Invalid permission set');
  const entries = [...value];
  if (entries.some(item => !permissions.some(permission => permission === item)) ||
      new Set(entries).size !== entries.length) throw Error('Invalid permission set');
  return entries.sort() as Permission[];
}

async function plan(tx: PolicyTransaction, context: Context, revision: Revision) {
  const actor = await tx.authorize(context);
  if (!actor || actor.id !== context.actor.id || !allowed(actor.role, 'catalog') || !context.correlationId) {
    throw Error('Role unavailable');
  }
  const policy = await tx.load();
  const actorId = String(actor.id);
  if (!uniqueRolesInScope(policy, revision.scope)) throw Error('Role unavailable');
  const role = policy.roles.find(item => item.id === revision.roleId && item.scope === revision.scope);
  if (!role || !role.scope || !mayManage(policy, actorId, role.scope)) throw Error('Role unavailable');

  const newVersion = nextAdministrationVersion(policy.version, revision.expectedVersion);
  const proposed = validatePermissions(revision.permissions);
  const granted = proposed.filter(permission => !role.permissions.includes(permission));
  const removed = role.permissions.filter(permission => !proposed.includes(permission)).sort();
  const next: Policy = {
    ...policy,
    version: newVersion,
    roles: policy.roles.map(item => item === role ? {...item, permissions: proposed} : item),
  };
  const previousOwnRights = effectivePermissions(policy, actorId, role.scope);
  if ([...effectivePermissions(next, actorId, role.scope)].some(permission => !previousOwnRights.has(permission))) {
    throw Error('Cannot increase your own permissions');
  }
  if (!next.principals.some(principal => mayManage(next, principal.id, role.scope))) {
    throw Error('Cannot remove the last active administrator for this scope');
  }
  const assignedIds = new Set(policy.assignments.filter(grant => grant.roleId === role.id && grant.scope === role.scope)
    .map(grant => grant.principalId));
  const affectedPrincipals = [...assignedIds].filter(id => {
    const before = effectivePermissions(policy, id, role.scope);
    const after = effectivePermissions(next, id, role.scope);
    return before.size !== after.size || [...before].some(permission => !after.has(permission));
  }).length;
  const previewHash = tokenHash(JSON.stringify([
    actorId, role.id, role.scope, policy.version, proposed, granted, removed, affectedPrincipals,
  ]));
  const audit: Audit = {
    action: 'security.role.revise', actorId, correlationId: context.correlationId,
    roleId: role.id, scope: role.scope, expectedVersion: policy.version, newVersion,
    granted, removed, affectedPrincipals, previewHash,
  };
  return { next, audit };
}

export async function previewSyntheticRoleChange(store: RolePolicyStore, context: Context, revision: Revision) {
  return store.transaction(async tx => (await plan(tx, context, revision)).audit);
}

export async function applySyntheticRoleChange(
  store: RolePolicyStore, context: Context, revision: Revision, expectedPreviewHash: string,
) {
  return store.transaction(async tx => {
    const {next, audit} = await plan(tx, context, revision);
    if (audit.previewHash !== expectedPreviewHash ||
        !await tx.commit(audit.expectedVersion, next, audit)) throw Error('Role preview conflict');
    return audit;
  });
}
