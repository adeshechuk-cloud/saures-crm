const assert = require('node:assert/strict');
const { test } = require('node:test');
const {
  validateCustomField, inspectCustomFieldRevision, projectCustomFields,
} = require('../dist/core/custom-field-schema.js');

const current = { entity: 'order', scope: 'demo', code: 'category', type: 'text', required: false, version: 1 };

test('field definitions allow bounded names and only supported data types', () => {
  assert.doesNotThrow(() => validateCustomField(current));
  for (const code of ['__proto__', 'constructor', 'has space', 'a'.repeat(49)]) {
    assert.throws(() => validateCustomField({ ...current, code }), /Invalid/);
  }
  assert.throws(() => validateCustomField({ ...current, type: 'script' }), /Invalid/);
});

test('dry run detects lossy type and requiredness changes without converting stored data', () => {
  const source = ['12', null, 3];
  assert.deepEqual(inspectCustomFieldRevision(
    current, { ...current, type: 'integer', required: true, version: 2 }, source,
  ), { compatible: false, incompatible: 2 });
  assert.deepEqual(source, ['12', null, 3]);
  assert.deepEqual(inspectCustomFieldRevision(
    current, { ...current, required: true, version: 2 }, ['retail'],
  ), { compatible: true, incompatible: 0 });
  assert.throws(() => inspectCustomFieldRevision(current, { ...current, scope: 'other', version: 2 }, []), /conflict/);
  assert.throws(() => inspectCustomFieldRevision(current, current, []), /conflict/);
});

test('projection prefers granted fields of the same entity and scope and rejects inherited values', () => {
  const values = Object.assign(Object.create({ inherited: 'excluded' }), {
    category: 'retail', hidden: 'excluded', foreign: 'excluded', wrong_type: 42,
  });
  const definitions = [
    current, { ...current, code: 'hidden' }, { ...current, code: 'foreign', scope: 'other' },
    { ...current, code: 'inherited' }, { ...current, code: 'wrong_type' },
  ];
  const visible = new Set(['category', 'foreign', 'inherited', 'wrong_type']);
  assert.deepEqual({ ...projectCustomFields('order', 'demo', definitions, values, visible) }, { category: 'retail' });
  assert.deepEqual({ ...projectCustomFields('order', 'demo', definitions, values, new Set()) }, {});
  assert.throws(() => projectCustomFields('order', 'demo', [current, { ...current, version: 2 }], values, visible), /Duplicate/);
});
