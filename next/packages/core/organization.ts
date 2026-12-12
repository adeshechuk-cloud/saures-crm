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
