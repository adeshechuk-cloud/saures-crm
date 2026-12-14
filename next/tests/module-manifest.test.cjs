const assert = require('node:assert/strict');
const {test} = require('node:test');
const {coreModuleManifest, dependencyOrder, planModuleFlagChange, resolveModuleAvailability} =
  require('../dist/core/module-manifest.js');

const dependency = (id, required = true, minimumVersion = '1.0.0', maximumExclusiveVersion = '2.0.0') =>
  ({id, minimumVersion, maximumExclusiveVersion, required});
const makeModule = (id, dependencies = [], {optional = false, mutable = true, version = '1.0.0'} = {}) =>
  ({id, version, optional, mutable, dependencies});

function flags(manifests, enabledIds, version = 1) {
  return {version, enabled: Object.fromEntries(manifests.map(item => [item.id, enabledIds.includes(item.id)]))};
}

test('Core module manifest declares one stable topological order', () => {
  assert.deepEqual(dependencyOrder(coreModuleManifest), ['database', 'health', 'auth', 'outbox-lifecycle', 'core-diagnostics']);
});

test('module dependency version bounds are inclusive at minimum and exclusive at maximum', () => {
  const manifests = version => [makeModule('database', [], {version}), makeModule('health', [dependency('database')])];
  assert.deepEqual(dependencyOrder(manifests('1.0.0')), ['database', 'health']);
  assert.deepEqual(dependencyOrder(manifests('1.9.9')), ['database', 'health']);
  assert.throws(() => dependencyOrder(manifests('2.0.0')), /Required Core module unavailable/);
  assert.throws(() => dependencyOrder(manifests('0.9.9')), /Required Core module unavailable/);
});

test('a missing required dependency blocks a required module but makes an optional module unavailable', () => {
  assert.throws(() => resolveModuleAvailability([makeModule('api', [dependency('missing')])]), /Required Core module unavailable/);
  const resolved = resolveModuleAvailability([makeModule('reports', [dependency('report-data')], {optional: true})]);
  assert.deepEqual(resolved.order, []);
  assert.deepEqual(resolved.modules, [{id: 'reports', available: false,
    unavailableReasons: ['required-dependency-unavailable:report-data'], unavailableOptionalDependencies: []}]);
});

test('an optional missing dependency does not block the module and is reported unavailable', () => {
  const resolved = resolveModuleAvailability([makeModule('crm', [dependency('analytics', false)])]);
  assert.deepEqual(resolved.order, ['crm']);
  assert.deepEqual(resolved.modules[0], {id: 'crm', available: true, unavailableReasons: [],
    unavailableOptionalDependencies: ['analytics']});
  const ordered = resolveModuleAvailability([
    makeModule('crm', [dependency('metrics', false)]), makeModule('metrics'),
  ]);
  assert.deepEqual(ordered.order, ['metrics', 'crm']);
});

test('required dependency cycles block startup while an optional-only cycle is unavailable', () => {
  assert.throws(() => dependencyOrder([makeModule('one', [dependency('two')]), makeModule('two', [dependency('one')])]), /cycle/);
  const optionalCycle = resolveModuleAvailability([
    makeModule('one', [dependency('two')], {optional: true}),
    makeModule('two', [dependency('one')], {optional: true}),
  ]);
  assert.deepEqual(optionalCycle.order, []);
  assert(optionalCycle.modules.every(item => !item.available && item.unavailableReasons.includes('required-dependency-cycle')));
});

test('an optional dependency cycle is broken without disabling either module', () => {
  const resolved = resolveModuleAvailability([
    makeModule('crm', [dependency('metrics', false)]),
    makeModule('metrics', [dependency('crm', false)]),
  ]);
  assert.deepEqual(resolved.order, ['metrics', 'crm']);
  assert(resolved.modules.every(item => item.available));
  assert.deepEqual(resolved.modules.find(item => item.id === 'metrics').unavailableOptionalDependencies, ['crm']);
});

test('invalid versions, ranges and duplicate dependencies fail closed', () => {
  assert.throws(() => resolveModuleAvailability([makeModule('database', [], {version: '1'})]), /version/);
  assert.throws(() => resolveModuleAvailability([makeModule('database', [dependency('database', true, '2.0.0', '1.0.0')])]), /range/);
  assert.throws(() => resolveModuleAvailability([makeModule('database', [dependency('database'), dependency('database')])]), /Duplicate/);
});

test('flag changes are versioned, audited and cannot strand active dependents', () => {
  const manifests = [makeModule('database', [], {mutable: false}),
    makeModule('auth', [dependency('database')]),
    makeModule('workbench', [dependency('auth')], {optional: true}),
    makeModule('reports', [dependency('workbench')], {optional: true})];
  const current = flags(manifests, ['database', 'auth', 'workbench', 'reports']);
  assert.throws(() => planModuleFlagChange(manifests, current, 'workbench', false, 1, 'planned disable', {protectedUiActive: false}), /active dependent/);
  const changed = planModuleFlagChange(manifests, current, 'reports', false, 1, 'maintenance window', {protectedUiActive: false});
  assert.deepEqual(changed.state, {version: 2, enabled: {database: true, auth: true, workbench: true, reports: false}});
  assert.deepEqual(changed.audit, {moduleId: 'reports', enabled: false, reason: 'maintenance window', fromVersion: 1, toVersion: 2});
  assert.throws(() => planModuleFlagChange(manifests, current, 'reports', false, 2, 'stale', {protectedUiActive: false}), /version conflict/);
  assert.throws(() => planModuleFlagChange(manifests, current, 'database', false, 1, 'disable', {protectedUiActive: false}), /unavailable/);
});

test('an administrator can turn off a stale flag for an unavailable optional module', () => {
  const manifests = [makeModule('database', [], {mutable: false}),
    makeModule('reports', [dependency('report-data')], {optional: true})];
  const current = flags(manifests, ['database', 'reports']);
  const changed = planModuleFlagChange(manifests, current, 'reports', false, 1, 'disable unavailable module',
    {protectedUiActive: false});
  assert.equal(changed.state.enabled.reports, false);
  assert.throws(() => planModuleFlagChange(manifests, current, 'reports', true, 1, 'enable unavailable module',
    {protectedUiActive: false}), /unavailable/);
});

test('flag changes require dependencies, reason and protect Auth while protected UI is active', () => {
  const manifests = [makeModule('database', [], {mutable: false}), makeModule('auth', [dependency('database')]),
    makeModule('core-ui', [dependency('auth')], {optional: true})];
  assert.throws(() => planModuleFlagChange(manifests, flags(manifests, ['database']), 'core-ui', true, 1, 'enable', {protectedUiActive: true}), /disabled dependency/);
  assert.throws(() => planModuleFlagChange(manifests, flags(manifests, ['database', 'auth']), 'auth', false, 1, 'disable',
    {protectedUiActive: true}), /protected UI/);
  assert.throws(() => planModuleFlagChange(manifests, flags(manifests, ['database', 'auth']), 'auth', false, 1, 'disable'),
    /Protected UI state unavailable/);
  assert.throws(() => planModuleFlagChange(manifests, flags(manifests, ['database', 'auth']), 'auth', false, 1, '   ', {protectedUiActive: false}), /Invalid/);
});
