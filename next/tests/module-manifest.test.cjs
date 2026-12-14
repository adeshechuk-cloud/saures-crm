const assert = require('node:assert/strict');
const {test} = require('node:test');
const {coreModuleManifest, dependencyOrder} = require('../dist/core/module-manifest.js');

const compatible = id => ({id, minimumVersion: '1.0.0', maximumExclusiveVersion: '2.0.0'});

test('Core module manifest declares one stable topological order', () => {
  assert.deepEqual(dependencyOrder(coreModuleManifest), ['database', 'health', 'auth', 'outbox-lifecycle', 'core-diagnostics']);
});

test('module dependency version bounds are inclusive at minimum and exclusive at maximum', () => {
  const module = version => [{id: 'database', version, dependencies: []},
    {id: 'health', version: '1.0.0', dependencies: [compatible('database')]}];
  assert.deepEqual(dependencyOrder(module('1.0.0')), ['database', 'health']);
  assert.deepEqual(dependencyOrder(module('1.9.9')), ['database', 'health']);
  assert.throws(() => dependencyOrder(module('2.0.0')), /Incompatible/);
  assert.throws(() => dependencyOrder(module('0.9.9')), /Incompatible/);
});

test('invalid versions, ranges and duplicate dependencies fail closed', () => {
  assert.throws(() => dependencyOrder([{id: 'database', version: '1', dependencies: []}]), /version/);
  assert.throws(() => dependencyOrder([{id: 'database', version: '1.0.0', dependencies: [
    {id: 'database', minimumVersion: '2.0.0', maximumExclusiveVersion: '1.0.0'},
  ]}]), /Incompatible/);
  assert.throws(() => dependencyOrder([
    {id: 'database', version: '1.0.0', dependencies: []},
    {id: 'health', version: '1.0.0', dependencies: [compatible('database'), compatible('database')]},
  ]), /Duplicate/);
});
