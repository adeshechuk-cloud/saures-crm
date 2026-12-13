const fieldTypes = ['text', 'integer', 'boolean'] as const;
type FieldType = typeof fieldTypes[number];
type FieldValue = string | number | boolean | null;

export type CustomFieldDefinition = Readonly<{
  entity: string;
  code: string;
  scope: string;
  type: FieldType;
  required: boolean;
  version: number;
}>;

export function validateCustomField(field: CustomFieldDefinition): void {
  const identifier = /^[a-z][a-z0-9_]{0,47}$/;
  if (![field.entity, field.code, field.scope].every(value => typeof value === 'string' && identifier.test(value))
      || field.code === 'constructor' || field.code === 'prototype'
      || !fieldTypes.includes(field.type) || typeof field.required !== 'boolean'
      || !Number.isSafeInteger(field.version) || field.version < 1) {
    throw new Error('Invalid custom field definition');
  }
}

function accepts(field: CustomFieldDefinition, value: unknown): value is FieldValue {
  if (value === null) return !field.required;
  switch (field.type) {
    case 'text': return typeof value === 'string' && value.length <= 4096;
    case 'integer': return typeof value === 'number' && Number.isSafeInteger(value);
    case 'boolean': return typeof value === 'boolean';
  }
}

export function inspectCustomFieldRevision(
  current: CustomFieldDefinition,
  proposed: CustomFieldDefinition,
  existingValues: Iterable<unknown>,
) {
  validateCustomField(current);
  validateCustomField(proposed);
  if (current.entity !== proposed.entity || current.scope !== proposed.scope || current.code !== proposed.code
      || proposed.version !== current.version + 1) {
    throw new Error('Custom field identity or version conflict');
  }
  let incompatible = 0;
  for (const value of existingValues) {
    if (!accepts(proposed, value)) incompatible++;
  }
  return { compatible: incompatible === 0, incompatible };
}

export function projectCustomFields(
  entity: string,
  scope: string,
  definitions: readonly CustomFieldDefinition[],
  values: Readonly<Record<string, unknown>>,
  readableCodes: ReadonlySet<string>,
): Record<string, FieldValue> {
  const result = Object.create(null) as Record<string, FieldValue>;
  const projected = new Set<string>();
  for (const field of definitions) {
    if (field.entity !== entity || field.scope !== scope || !readableCodes.has(field.code)) continue;
    validateCustomField(field);
    if (projected.has(field.code)) throw new Error('Duplicate active custom field definition');
    projected.add(field.code);
    if (!Object.hasOwn(values, field.code)) continue;
    const value = values[field.code];
    if (accepts(field, value)) result[field.code] = value;
  }
  return result;
}
