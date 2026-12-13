const assert = require('node:assert/strict');
const { test } = require('node:test');
const { normalizeRussianTaxIdentity } = require('../dist/core/russian-tax-identity.js');

test('preserves input and keeps branch identity separate from the legal-entity INN', () => {
  const head = normalizeRussianTaxIdentity(' 9901234561 ', ' 9901ab001 ');
  const branch = normalizeRussianTaxIdentity('9901234561', '9901AB002');
  assert.deepEqual(head, {
    country: 'RU', kind: 'legal-entity', originalInn: ' 9901234561 ',
    inn: '9901234561', originalKpp: ' 9901ab001 ', kpp: '9901AB001', rulesVersion: 1,
  });
  assert.equal(head.inn, branch.inn);
  assert.notEqual(head.kpp, branch.kpp);
  assert.equal(normalizeRussianTaxIdentity(head.inn).kpp, null);
});

test('checks both individual check digits and rejects a KPP for a person', () => {
  assert.equal(normalizeRussianTaxIdentity('990123456772').kind, 'person');
  for (const inn of ['990123456773', '990123456782']) {
    assert.equal(normalizeRussianTaxIdentity(inn), null);
  }
  assert.equal(normalizeRussianTaxIdentity('990123456772', '9901AB001'), null);
});

test('rejects invalid tax identifiers without stripping internal characters', () => {
  for (const inn of ['', '0000000000', '9901 234561', '9901234560', '９901234560', '99012345610']) {
    assert.equal(normalizeRussianTaxIdentity(inn), null);
  }
  for (const kpp of ['', '9901-АБ001', '9901ſB001', '9901AB00']) {
    assert.equal(normalizeRussianTaxIdentity('9901234561', kpp), null);
  }
});
