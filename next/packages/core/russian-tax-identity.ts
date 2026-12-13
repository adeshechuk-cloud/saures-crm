const LEGAL_ENTITY_WEIGHTS = [2, 4, 10, 3, 5, 9, 4, 6, 8];
const PERSON_FIRST_WEIGHTS = [7, 2, 4, 10, 3, 5, 9, 4, 6, 8];
const PERSON_SECOND_WEIGHTS = [3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8];

function checkDigit(digits: string, weights: readonly number[]): number {
  return weights.reduce((sum, weight, index) => sum + weight * Number(digits[index]), 0) % 11 % 10;
}

export type RussianTaxIdentity = {
  country: 'RU';
  kind: 'legal-entity' | 'person';
  originalInn: string;
  inn: string;
  originalKpp: string | null;
  kpp: string | null;
  rulesVersion: 1;
};

export function normalizeRussianTaxIdentity(
  originalInn: string,
  originalKpp: string | null = null,
): RussianTaxIdentity | null {
  const inn = originalInn.trim();
  const kpp = originalKpp?.trim() ?? null;
  if (!/^(?:[0-9]{10}|[0-9]{12})$/.test(inn) || /^0+$/.test(inn)) return null;

  if (inn.length === 10) {
    if (checkDigit(inn, LEGAL_ENTITY_WEIGHTS) !== Number(inn[9])) return null;
    if (kpp !== null && !/^[0-9]{4}[0-9A-Za-z]{2}[0-9]{3}$/.test(kpp)) return null;
  } else {
    if (kpp !== null) return null;
    if (checkDigit(inn, PERSON_FIRST_WEIGHTS) !== Number(inn[10])) return null;
    if (checkDigit(inn, PERSON_SECOND_WEIGHTS) !== Number(inn[11])) return null;
  }

  return {
    country: 'RU',
    kind: inn.length === 10 ? 'legal-entity' : 'person',
    originalInn,
    inn,
    originalKpp,
    kpp: kpp?.toUpperCase() ?? null,
    rulesVersion: 1,
  };
}
