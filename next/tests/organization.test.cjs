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

test('transfer batches preserve authors and reject all changes after a preview conflict', () => {
  const { prepareTransferBatch } = require('../dist/core/organization.js');
  const records = [
    Object.freeze({ id: 'task-1', ownerId: 'old', authorId: 'original', version: 2, closed: false }),
    Object.freeze({ id: 'task-2', ownerId: 'old', authorId: 'old', version: 1, closed: true }),
  ];
  const selected = { id: 'task-1', version: 2 };
  assert.deepEqual(prepareTransferBatch(records, [selected], 'old', 'new'), [
    { ...records[0], ownerId: 'new', version: 3 },
  ]);
  for (const conflict of [{ id: 'task-2', version: 1 }, { id: 'missing', version: 1 }]) {
    assert.throws(() => prepareTransferBatch(records, [selected, conflict], 'old', 'new'), /preview conflict/);
  }
  assert.throws(() => prepareTransferBatch(records, [{ ...selected, version: 1 }], 'old', 'new'), /preview conflict/);
  assert.throws(() => prepareTransferBatch(records, [selected, selected], 'old', 'new'), /Duplicate/);
  assert.equal(records[0].ownerId, 'old');
});

test('dictionary revision retains stable identity and produces auditable versions', () => {
  const { reviseDictionaryEntry } = require('../dist/core/organization.js');
  const current = Object.freeze({ id: 'position-1', code: 'engineer', name: 'Engineer', version: 2, active: true });
  const audit = { actorId: 'admin', correlationId: 'request-1' };
  assert.deepEqual(reviseDictionaryEntry(current, 2, { name: ' Senior Engineer ', active: false }, audit), {
    entry: { ...current, name: 'Senior Engineer', active: false, version: 3 },
    audit: { ...audit, action: 'dictionary.revise', entryId: current.id, fromVersion: 2, toVersion: 3 },
  });
  assert.throws(() => reviseDictionaryEntry(current, 1, current, audit), /version conflict/);
  assert.throws(() => reviseDictionaryEntry(current, 2, { ...current, name: ' ' }, audit), /Invalid/);
  assert.throws(() => reviseDictionaryEntry(current, 2, current, { ...audit, actorId: '' }), /Invalid/);
});

test('staff directory preserves position history and projects no unapproved fields', () => {
  const { projectEmployeeDirectory } = require('../dist/core/organization.js');
  const member = {
    id: 'member', displayName: 'Synthetic employee', departmentId: 'child',
    positionId: 'lead', positionVersion: 1, active: true, privateContact: 'hidden',
  };
  const history = [{ id: 'lead', version: 1, name: 'Original title' }, { id: 'lead', version: 2, name: 'New title' }];
  const employees = [member, { ...member, id: 'other' }, { ...member, id: 'archived', active: false }];
  assert.deepEqual(projectEmployeeDirectory(employees, history, new Set(['member', 'archived'])), [
    { id: 'member', displayName: 'Synthetic employee', departmentId: 'child', position: 'Original title' },
  ]);
  assert.deepEqual(projectEmployeeDirectory(employees, [], new Set()), []);
  assert.throws(() => projectEmployeeDirectory(employees, history.slice(1), new Set(['member'])), /Missing/);
  assert.throws(() => projectEmployeeDirectory(employees, [...history, history[0]], new Set(['member'])), /Duplicate/);
});
