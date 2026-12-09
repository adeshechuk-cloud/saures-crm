// SAURES compatibility adapter for the imported primitives.
// Only string classes are accepted. Callers must not supply conflicting utilities.
export function cn(...classes: (string | undefined)[]): string {
  return classes.filter(Boolean).join(' ');
}
