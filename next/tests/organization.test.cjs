const assert = require('node:assert/strict');
const { test } = require('node:test');
const {
  validateDepartmentTree,
  validateManagerAppointment,
  nextAdministrationVersion,
} = require('../dist/core/organization.js');

const root = { id: 'root', parentId: null, active: true };
const child = { id: 'child', parentId: 'root', active: true };
const member = { employeeId: 'employee', departmentId: 'child', active: true };
const first = { employeeId: 'previous', departmentId: 'child', from: 1, until: 10 };
const next = { employeeId: 'employee', departmentId: 'child', from: 10, until: null };

test('department tree rejects missing parents, inactive ancestors and cycles', () => {
  validateDepartmentTree([root, child]);
  assert.throws(() => validateDepartmentTree([child]), /Unknown parent/);
  assert.throws(() => validateDepartmentTree([{ ...root, parentId: 'child' }, child]), /Cyclic/);
  assert.throws(() => validateDepartmentTree([{ ...root, active: false }, child]), /inactive ancestor/);
  assert.throws(() => validateDepartmentTree([root, root]), /Duplicate/);
});

test('manager appointments require membership and use non-overlapping half-open periods', () => {
  validateManagerAppointment(next, [root, child], [member], [first]);
  const overlap = { ...next, from: 9 };
  assert.throws(() => validateManagerAppointment(overlap, [child], [member], [first]), /Overlapping/);
  assert.throws(() => validateManagerAppointment(next, [child], [{ ...member, active: false }], []), /membership/);
  assert.throws(() => validateManagerAppointment({ ...next, until: 10 }, [child], [member], []), /period/);
  assert.throws(() => validateManagerAppointment(next, [root], [member], []), /active department/);
  assert.throws(() => validateManagerAppointment(next, [child], [member], [next]), /Overlapping/);
});

test('administration versions reject stale publication and overflow', () => {
  assert.equal(nextAdministrationVersion(1, 1), 2);
  assert.throws(() => nextAdministrationVersion(2, 1), /version conflict/);
  assert.throws(() => nextAdministrationVersion(0, 0), /version conflict/);
  assert.throws(() => nextAdministrationVersion(Number.MAX_SAFE_INTEGER, Number.MAX_SAFE_INTEGER), /version conflict/);
});
