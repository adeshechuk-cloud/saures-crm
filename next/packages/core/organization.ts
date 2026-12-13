/** Pure rules for the synthetic W1.3 prototype. Auth and Security own grants. */
type Department = Readonly<{
  id: string;
  parentId: string | null;
  active: boolean;
}>;

type Membership = Readonly<{
  employeeId: string;
  departmentId: string;
  active: boolean;
}>;

type Appointment = Readonly<{
  departmentId: string;
  employeeId: string;
  from: number;
  until: number | null;
}>;

export function validateDepartmentTree(departments: readonly Department[]): void {
  const byId = new Map(departments.map(department => [department.id, department]));
  if (byId.size !== departments.length || byId.has('')) throw Error('Duplicate or empty department ID');
  const settled = new Set<string>();
  for (const department of departments) {
    const visited = new Set<string>();
    let current: Department | undefined = department;
    while (current && !settled.has(current.id)) {
      if (visited.has(current.id)) throw Error('Cyclic department tree');
      visited.add(current.id);
      if (current.parentId === null) break;
      const parent = byId.get(current.parentId);
      if (!parent) throw Error('Unknown parent department');
      if (current.active && !parent.active) throw Error('Active department has inactive ancestor');
      current = parent;
    }
    for (const id of visited) settled.add(id);
  }
}

export function validateManagerAppointment(
  candidate: Appointment,
  departments: readonly Department[],
  members: readonly Membership[],
  existing: readonly Appointment[],
): void {
  const { departmentId, employeeId, from, until } = candidate;
  if (!Number.isSafeInteger(from) || (until !== null && (!Number.isSafeInteger(until) || until <= from))) {
    throw Error('Invalid manager appointment period');
  }
  if (!departments.some(item => item.id === departmentId && item.active)) {
    throw Error('Manager requires an active department');
  }
  if (!employeeId || !members.some(member => member.employeeId === employeeId &&
      member.departmentId === departmentId && member.active)) {
    throw Error('Manager requires active department membership');
  }
  if (existing.some(item => item.departmentId === departmentId &&
      from < (item.until ?? Infinity) && item.from < (until ?? Infinity))) {
    throw Error('Overlapping manager appointments');
  }
}

export function nextAdministrationVersion(current: number, expected: number): number {
  if (!Number.isSafeInteger(current) || current < 1 || current === Number.MAX_SAFE_INTEGER ||
      current !== expected) {
    throw Error('Administration version conflict');
  }
  return current + 1;
}

export type OwnedRecord = Readonly<{
  id: string;
  ownerId: string;
  authorId: string;
  version: number;
  closed: boolean;
}>;

/** Builds one atomic batch for a single domain owner from its scoped snapshot. */
export function prepareTransferBatch(
  records: readonly OwnedRecord[],
  preview: readonly { id: string; version: number }[],
  from: string,
  to: string,
): readonly OwnedRecord[] {
  if (!from || !to || from === to || preview.length === 0) throw Error('Invalid transfer batch');
  const byId = new Map(records.map(record => [record.id, record]));
  if (byId.size !== records.length || new Set(preview.map(item => item.id)).size !== preview.length) {
    throw Error('Duplicate transfer record');
  }
  return preview.map(item => {
    const record = byId.get(item.id);
    if (!record || record.ownerId !== from || record.closed || record.version !== item.version) {
      throw Error('Transfer preview conflict');
    }
    return { ...record, ownerId: to, version: nextAdministrationVersion(record.version, item.version) };
  });
}

type DictionaryEntry = Readonly<{
  id: string;
  code: string;
  name: string;
  version: number;
  active: boolean;
}>;

export function reviseDictionaryEntry(
  current: DictionaryEntry,
  expected: number,
  update: Readonly<Pick<DictionaryEntry, 'name' | 'active'>>,
  audit: Readonly<{ actorId: string; correlationId: string }>,
) {
  const version = nextAdministrationVersion(current.version, expected);
  const name = update.name.trim();
  if (!name || !audit.actorId || !audit.correlationId) throw Error('Invalid dictionary revision');
  return {
    entry: { ...current, name, active: update.active, version },
    audit: {
      action: 'dictionary.revise',
      entryId: current.id,
      actorId: audit.actorId,
      correlationId: audit.correlationId,
      fromVersion: current.version,
      toVersion: version,
    },
  };
}

type DirectoryEmployee = Readonly<{
  id: string;
  displayName: string;
  departmentId: string;
  positionId: string;
  positionVersion: number;
  active: boolean;
}>;

/** Projects only employee IDs and position revisions authorized by the caller's Security boundary. */
export function projectEmployeeDirectory(
  employees: readonly DirectoryEmployee[],
  positionHistory: readonly Pick<DictionaryEntry, 'id' | 'version' | 'name'>[],
  visibleIds: ReadonlySet<string>,
) {
  const positions = new Map<string, string>();
  for (const position of positionHistory) {
    const key = JSON.stringify([position.id, position.version]);
    if (positions.has(key)) throw Error('Duplicate position revision');
    positions.set(key, position.name);
  }
  return employees.filter(employee => employee.active && visibleIds.has(employee.id)).map(employee => {
    const position = positions.get(JSON.stringify([employee.positionId, employee.positionVersion]));
    if (position === undefined) throw Error('Missing employee position revision');
    return { id: employee.id, displayName: employee.displayName, departmentId: employee.departmentId, position };
  });
}
