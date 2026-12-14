export type ModuleDependency = Readonly<{
  id: string;
  minimumVersion: string;
  maximumExclusiveVersion: string;
}>;

export type ModuleManifest = Readonly<{
  id: string;
  version: string;
  dependencies: readonly ModuleDependency[];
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

export function dependencyOrder(manifests: readonly ModuleManifest[]): string[] {
  if (!Array.isArray(manifests)) throw new Error('Invalid Core module manifest');
  const index = new Map<string, ModuleManifest>();
  for (const module of manifests) {
    if (!module || typeof module.id !== 'string' || !/^[a-z][a-z0-9-]{0,47}$/.test(module.id) ||
        !Array.isArray(module.dependencies) || index.has(module.id)) {
      throw new Error('Duplicate or invalid Core module');
    }
    versionParts(module.version);
    index.set(module.id, module);
  }

  const visiting = new Set<string>();
  const resolved = new Set<string>();
  const order: string[] = [];
  function visit(id: string) {
    if (resolved.has(id)) return;
    if (visiting.has(id)) throw new Error('Core module dependency cycle');
    const module = index.get(id);
    if (!module) throw new Error('Missing Core module dependency');
    visiting.add(id);
    const dependencies = new Set<string>();
    for (const dependency of module.dependencies) {
      if (!dependency || typeof dependency.id !== 'string' || dependencies.has(dependency.id)) {
        throw new Error('Duplicate or invalid Core module dependency');
      }
      dependencies.add(dependency.id);
      const target = index.get(dependency.id);
      if (!target) throw new Error('Missing Core module dependency');
      const minimum = versionParts(dependency.minimumVersion);
      const maximum = versionParts(dependency.maximumExclusiveVersion);
      const actual = versionParts(target.version);
      if (compare(minimum, maximum) >= 0 || compare(actual, minimum) < 0 || compare(actual, maximum) >= 0) {
        throw new Error('Incompatible Core module dependency version');
      }
      visit(dependency.id);
    }
    visiting.delete(id);
    resolved.add(id);
    order.push(id);
  }

  manifests.forEach(module => visit(module.id));
  return order;
}

const compatibleCore = (id: string): ModuleDependency => ({
  id, minimumVersion: '1.0.0', maximumExclusiveVersion: '2.0.0',
});

export const coreModuleManifest: readonly ModuleManifest[] = [
  { id: 'database', version: '1.0.0', dependencies: [] },
  { id: 'health', version: '1.0.0', dependencies: [compatibleCore('database')] },
  { id: 'auth', version: '1.0.0', dependencies: [compatibleCore('database')] },
  { id: 'outbox-lifecycle', version: '1.0.0', dependencies: [compatibleCore('database')] },
  { id: 'core-diagnostics', version: '1.0.0', dependencies: [
    compatibleCore('database'), compatibleCore('auth'), compatibleCore('outbox-lifecycle'),
  ] },
];
