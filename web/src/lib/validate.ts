// Small checks shared by the forms. Messages are plain language and say how to fix it.

export const WHOLE_NUMBER = 'Enter a whole number, 1 or more.'
export const POSITIVE_NUMBER = 'Enter a number greater than 0.'

export function wholeNumber(text: string, min = 1): number | null {
  const trimmed = text.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const n = Number(trimmed)
  return Number.isSafeInteger(n) && n >= min ? n : null
}

export function positiveNumber(text: string): number | null {
  const trimmed = text.trim().replace(',', '.')
  if (!/^\d+(\.\d+)?$/.test(trimmed)) return null
  const n = Number(trimmed)
  return n > 0 ? n : null
}

export type Errors = Record<string, string>

/** The error for `key`, or for a more specific key under it ("age_range.0" for "age_range"). */
export function errorFor(errors: Errors, key: string): string | undefined {
  if (errors[key]) return errors[key]
  const prefix = `${key}.`
  const found = Object.keys(errors).find((k) => k.startsWith(prefix))
  return found ? errors[found] : undefined
}
