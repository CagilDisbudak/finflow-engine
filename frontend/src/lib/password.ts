/** Password policy (docs/api.md): ≥ 10 chars, upper, lower, digit, symbol. / Parola politikası. */
export const PASSWORD_RULES = [
  { id: 'length', test: (p: string) => p.length >= 10 },
  { id: 'upper', test: (p: string) => /[A-Z]/.test(p) },
  { id: 'lower', test: (p: string) => /[a-z]/.test(p) },
  { id: 'digit', test: (p: string) => /\d/.test(p) },
  { id: 'symbol', test: (p: string) => /[^A-Za-z0-9]/.test(p) },
] as const

export type PasswordRuleId = (typeof PASSWORD_RULES)[number]['id']

export function passwordChecks(password: string): Array<{ id: PasswordRuleId; ok: boolean }> {
  return PASSWORD_RULES.map((r) => ({ id: r.id, ok: r.test(password) }))
}

export function isStrongPassword(password: string): boolean {
  return PASSWORD_RULES.every((r) => r.test(password))
}
