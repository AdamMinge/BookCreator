/** What to tell the author about a failure: the error's own words, or something plain. */
export function message(e: unknown, fallback = 'That did not work.'): string {
  return e instanceof Error ? e.message : fallback
}
