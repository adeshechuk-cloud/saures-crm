export type ModuleDependency = Readonly<{
  id: string;
  minimumVersion: string;
  maximumExclusiveVersion: string;
  required: boolean;
}>;

export type ModuleManifest = Readonly<{
  id: string;
  version: string;
  /** Optional modules can be reported unavailable without blocking Core startup. */
  optional: boolean;
  /** Only explicitly mutable modules may be controlled by a feature flag. */
  mutable: boolean;
  dependencies: readonly ModuleDependency[];
}>;

export type ModuleAvailability = Readonly<{
  id: string;
  available: boolean;
  unavailableReasons: readonly string[];
  unavailableOptionalDependencies: readonly string[];
}>;

export type ModuleFlagState = Readonly<{ version: number; enabled: Readonly<Record<string, boolean>> }>;
export type ModuleFlagSnapshotRow = Readonly<{ module_id: string; enabled: boolean; mutable: boolean }>;
export type ModuleFlagAudit = Readonly<{
  moduleId: string;
  enabled: boolean;
  reason: string;
  fromVersion: number;
  toVersion: number;
}>;

/** Versions are deliberately strict: the manifest accepts numeric SemVer only. */
function versionParts(value: unknown): readonly number[] {
  if (typeof value !== 'string' || !/^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/.test(value)) {
    throw new Error('Invalid Core module version');
  }
  const parts = value.split('.').map(Number);
  if (parts.some(part => !Number.isSafeInteger(part))) throw new Error('Invalid Core module version');
  return parts;
}

function compare(left: readonly number[], right: readonly number[]): number {
  for (let index = 0; index < 3; index++) {
    if (left[index] !== right[index]) return left[index] < right[index] ? -1 : 1;
  }
  return 0;
}

function validateManifest(manifests: readonly ModuleManifest[]): Map<string, ModuleManifest> {
  if (!Array.isArray(manifests)) throw new Error('Invalid Core module manifest');
  const index = new Map<string, ModuleManifest>();
  for (const module of manifests) {
    if (!module || typeof module.id !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(module.id) ||
        typeof module.optional !== 'boolean' || typeof module.mutable !== 'boolean' ||
        !Array.isArray(module.dependencies) || index.has(module.id)) {
      throw new Error('Duplicate or invalid Core module');
    }
    versionParts(module.version);
    index.set(module.id, module);
  }
  for (const module of manifests) {
    const dependencies = new Set<string>();
    for (const dependency of module.dependencies) {
      if (!dependency || typeof dependency.id !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(dependency.id) || dependencies.has(dependency.id) ||
          typeof dependency.required !== 'boolean') {
        throw new Error('Duplicate or invalid Core module dependency');
      }
      dependencies.add(dependency.id);
      const minimum = versionParts(dependency.minimumVersion);
      const maximum = versionParts(dependency.maximumExclusiveVersion);
      if (compare(minimum, maximum) >= 0) throw new Error('Invalid Core module dependency range');
    }
  }
  return index;
}

/** Fail closed when persisted flag rows do not exactly match the manifest. */
export function assertModuleFlagSnapshot(manifests: readonly ModuleManifest[], rows: readonly ModuleFlagSnapshotRow[]): void {
  const index = validateManifest(manifests);
  const seen = new Set<string>();
  if (!Array.isArray(rows) || rows.length !== index.size) throw new Error('Module flag registry is inconsistent');
  for (const row of rows) {
    const module = row && index.get(row.module_id);
    if (!module || seen.has(row.module_id) || module.mutable !== row.mutable || typeof row.enabled !== 'boolean') {
      throw new Error('Module flag registry is inconsistent');
    }
    seen.add(row.module_id);
  }
}

function compatible(module: ModuleManifest, dependency: ModuleDependency): boolean {
  const actual = versionParts(module.version);
  return compare(actual, versionParts(dependency.minimumVersion)) >= 0 &&
    compare(actual, versionParts(dependency.maximumExclusiveVersion)) < 0;
}

/** Resolve required dependencies in order; unavailable optional modules never block Core. */
export function resolveModuleAvailability(manifests: readonly ModuleManifest[]): {
  order: string[];
  modules: ModuleAvailability[];
} {
  const index = validateManifest(manifests);
  const availability = new Map<string, { available: boolean; reasons: string[]; optional: string[] }>();
  for (const module of manifests) availability.set(module.id, { available: true, reasons: [], optional: [] });

  function makeUnavailable(module: ModuleManifest, reason: string): void {
    if (!module.optional) throw new Error(`Required Core module unavailable: ${module.id}`);
    const state = availability.get(module.id)!;
    state.available = false;
    if (!state.reasons.includes(reason)) state.reasons.push(reason);
  }

  // First establish which modules can exist at all using required edges only.
  let changed = true;
  while (changed) {
    changed = false;
    for (const module of manifests) {
      const state = availability.get(module.id)!;
      if (!state.available) continue;
      for (const dependency of module.dependencies) {
        if (!dependency.required) continue;
        const target = index.get(dependency.id);
        if (!target || !compatible(target, dependency) || !availability.get(dependency.id)!.available) {
          makeUnavailable(module, `required-dependency-unavailable:${dependency.id}`);
          changed = true;
          break;
        }
      }
    }

    const visiting: string[] = [];
    const visited = new Set<string>();
    let cycleFound = false;
    function findRequiredCycles(id: string): void {
      if (cycleFound || !availability.get(id)!.available) return;
      const cycleAt = visiting.indexOf(id);
      if (cycleAt >= 0) {
        const cycle = visiting.slice(cycleAt);
        const members = cycle.map(item => index.get(item)!);
        if (!members.every(item => item.optional)) throw new Error('Core module dependency cycle');
        for (const member of members) {
          const state = availability.get(member.id)!;
          if (state.available) { makeUnavailable(member, 'required-dependency-cycle'); changed = true; }
        }
        cycleFound = true;
        return;
      }
      if (visited.has(id)) return;
      visiting.push(id);
      const module = index.get(id)!;
      for (const dependency of module.dependencies) {
        const target = index.get(dependency.id);
        if (dependency.required && target && compatible(target, dependency)) findRequiredCycles(target.id);
        if (cycleFound) break;
      }
      visiting.pop();
      visited.add(id);
    }
    for (const module of manifests) findRequiredCycles(module.id);
  }

  // Add optional ordering edges when possible. A missing, unavailable or cyclic optional
  // edge only disables that optional capability; it never blocks the owning module.
  const orderingDependencies = new Map<string, Set<string>>();
  for (const module of manifests) {
    if (!availability.get(module.id)!.available) continue;
    const required = new Set(module.dependencies.filter(item => item.required).map(item => item.id));
    orderingDependencies.set(module.id, required);
  }
  function reaches(from: string, target: string, seen = new Set<string>()): boolean {
    if (from === target) return true;
    if (seen.has(from)) return false;
    seen.add(from);
    for (const dependency of orderingDependencies.get(from) ?? []) {
      if (reaches(dependency, target, seen)) return true;
    }
    return false;
  }
  for (const module of manifests) {
    const state = availability.get(module.id)!;
    if (!state.available) continue;
    for (const dependency of module.dependencies) {
      if (dependency.required) continue;
      const target = index.get(dependency.id);
      if (!target || !compatible(target, dependency) || !availability.get(dependency.id)!.available ||
          reaches(dependency.id, module.id)) {
        state.optional.push(dependency.id);
        continue;
      }
      orderingDependencies.get(module.id)!.add(dependency.id);
    }
  }

  const order: string[] = [];
  const ordered = new Set<string>();
  function orderAvailable(id: string): void {
    if (ordered.has(id)) return;
    for (const dependency of orderingDependencies.get(id) ?? []) orderAvailable(dependency);
    ordered.add(id);
    order.push(id);
  }
  for (const module of manifests) if (availability.get(module.id)!.available) orderAvailable(module.id);

  return {
    order,
    modules: manifests.map(module => {
      const state = availability.get(module.id)!;
      return { id: module.id, available: state.available,
        unavailableReasons: [...state.reasons], unavailableOptionalDependencies: [...new Set(state.optional)].sort() };
    }),
  };
}

/** Startup order for modules that can load; unavailable optional modules are omitted. */
export function dependencyOrder(manifests: readonly ModuleManifest[]): string[] {
  return resolveModuleAvailability(manifests).order;
}

/** Pure, fail-closed feature-flag planner. Persistence, API and cache refresh belong to the caller. */
export function planModuleFlagChange(
  manifests: readonly ModuleManifest[],
  current: ModuleFlagState,
  moduleId: unknown,
  enabled: unknown,
  expectedVersion: unknown,
  reason: unknown,
  options: Readonly<{ protectedUiActive: boolean }>,
): { state: ModuleFlagState; audit: ModuleFlagAudit } {
  const index = validateManifest(manifests);
  const resolved = resolveModuleAvailability(manifests);
  if (!current || !Number.isSafeInteger(current.version) || current.version < 1 ||
      current.version >= Number.MAX_SAFE_INTEGER || !current.enabled || typeof current.enabled !== 'object') {
    throw new Error('Invalid module flag state');
  }
  const ids = [...index.keys()];
  if (Object.keys(current.enabled).length !== ids.length || ids.some(id => typeof current.enabled[id] !== 'boolean')) {
    throw new Error('Invalid module flag state');
  }
  const availabilityById = new Map(resolved.modules.map(item => [item.id, item.available]));
  for (const module of manifests) {
    // Persisted true on an unavailable optional module is safe: runtime never loads it,
    // and an administrator must still be able to turn that stale flag off.
    if (!current.enabled[module.id] || !availabilityById.get(module.id)) continue;
    for (const dependency of module.dependencies) {
      if (dependency.required && (current.enabled[dependency.id] !== true || !availabilityById.get(dependency.id))) {
        throw new Error(`Enabled module dependency disabled: ${module.id}`);
      }
    }
  }

  if (!options || typeof options.protectedUiActive !== 'boolean') throw new Error('Protected UI state unavailable');
  if (typeof moduleId !== 'string' || typeof enabled !== 'boolean' ||
      typeof reason !== 'string' || !reason.trim() || reason.trim().length > 500 || /[\u0000-\u001f\u007f]/.test(reason) ||
      !Number.isSafeInteger(expectedVersion)) {
    throw new Error('Invalid module flag command');
  }
  if (expectedVersion !== current.version) throw new Error('Module flag version conflict');
  const module = index.get(moduleId);
  if (!module || !module.mutable) throw new Error('Module flag unavailable');
  if (moduleId === 'auth' && !enabled && options.protectedUiActive !== false) {
    throw new Error('Cannot disable Auth while protected UI is active');
  }
  const status = resolved.modules.find(item => item.id === moduleId)!;
  if (enabled && !status.available) throw new Error('Cannot enable unavailable module');
  const nextEnabled = { ...current.enabled, [moduleId]: enabled };
  if (!enabled) {
    for (const dependent of manifests) {
      if (nextEnabled[dependent.id] && availabilityById.get(dependent.id) &&
          dependent.dependencies.some(dep => dep.required && dep.id === moduleId)) {
        throw new Error(`Cannot disable module with active dependent: ${dependent.id}`);
      }
    }
  } else {
    for (const dependency of module.dependencies) {
      if (dependency.required && (nextEnabled[dependency.id] !== true || !availabilityById.get(dependency.id))) {
        throw new Error(`Cannot enable module with disabled dependency: ${dependency.id}`);
      }
    }
  }
  const nextVersion = current.version + 1;
  const cleanReason = reason.trim();
  return {
    state: { version: nextVersion, enabled: nextEnabled },
    audit: { moduleId, enabled, reason: cleanReason, fromVersion: current.version, toVersion: nextVersion },
  };
}

const compatibleCore = (id: string): ModuleDependency => ({
  id, minimumVersion: '1.0.0', maximumExclusiveVersion: '2.0.0', required: true,
});

export const coreModuleManifest: readonly ModuleManifest[] = [
  { id: 'database', version: '1.0.0', optional: false, mutable: false, dependencies: [] },
  { id: 'health', version: '1.0.0', optional: false, mutable: true, dependencies: [compatibleCore('database')] },
  { id: 'auth', version: '1.0.0', optional: false, mutable: true, dependencies: [compatibleCore('database')] },
  { id: 'outbox-lifecycle', version: '1.0.0', optional: false, mutable: false, dependencies: [compatibleCore('database')] },
  { id: 'core-diagnostics', version: '1.0.0', optional: false, mutable: true, dependencies: [
    compatibleCore('database'), compatibleCore('auth'), compatibleCore('outbox-lifecycle'),
  ] },
];
