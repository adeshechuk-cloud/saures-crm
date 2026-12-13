import { allowed, type Actor } from './index';
import { nextAdministrationVersion } from './organization';

type RuntimeSetting = 'maintenance' | 'syntheticAuditDashboard';
type Settings = Readonly<Record<RuntimeSetting, boolean> & { version: number }>;
type Context = Readonly<{ actor: Actor; correlationId: string }>;

type SettingsAudit = Readonly<{
  action: RuntimeSetting;
  actorId: string;
  correlationId: string;
  fromVersion: number;
  toVersion: number;
  value: boolean;
}>;

type SettingsTransaction = Readonly<{
  /** Locks/reloads the existing Auth actor inside the write transaction and checks revocation. */
  authorize(context: Context): Promise<Actor | null>;
  load(): Promise<Settings>;
  /** Commits settings only if expectedVersion matches. History and audit are part of the same transaction. */
  commit(expectedVersion: number, next: Settings, audit: SettingsAudit): Promise<boolean>;
}>;

export type SettingsStore = Readonly<{
  transaction(work: (store: SettingsTransaction) => Promise<Settings>): Promise<Settings>;
}>;

export async function changeSyntheticSetting(
  store: SettingsStore,
  context: Context,
  expectedVersion: number,
  setting: unknown,
  value: unknown,
): Promise<Settings> {
  return store.transaction(async tx => {
    const actor = await tx.authorize(context);
    if (!actor || actor.id !== context.actor.id || !allowed(actor.role, 'catalog')) {
      throw Error('Setting unavailable');
    }
    if ((setting !== 'maintenance' && setting !== 'syntheticAuditDashboard') ||
        typeof value !== 'boolean' || !context.correlationId) throw Error('Invalid synthetic setting');
    const current = await tx.load();
    const version = nextAdministrationVersion(current.version, expectedVersion);
    const next: Settings = { ...current, [setting]: value, version };
    const audit: SettingsAudit = {
      action: setting,
      actorId: String(actor.id),
      correlationId: context.correlationId,
      fromVersion: current.version,
      toVersion: version,
      value,
    };
    if (!await tx.commit(expectedVersion, next, audit)) throw Error('Administration version conflict');
    return next;
  });
}

/** Keep the synthetic inspection path live during maintenance. Domain changes require exit. */
export function syntheticMaintenanceAdmits(
  maintenance: boolean,
  action: 'inspection' | 'maintenance-control' | 'domain-write',
): boolean {
  return action === 'inspection' || action === 'maintenance-control' ||
    (action === 'domain-write' && !maintenance);
}
