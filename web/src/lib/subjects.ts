import type { BookPayload } from './types'

// The subjects of a book, found by id, for the cards that work on any of them: the characters, and
// the places and things, which share one id space.

/** What kind of subject it is, as its runs (`character:<id>`) and routes (`/characters/<id>`) name it. */
export type SubjectType = 'character' | 'place'

export interface SubjectInfo {
  id: string
  name: string
  type: SubjectType
}

/** Every subject of the book, characters first. */
export function allSubjects(book: BookPayload): SubjectInfo[] {
  return [
    ...book.spec.characters.map((c) => ({ id: c.id, name: c.name, type: 'character' as const })),
    ...(book.spec.places ?? []).map((p) => ({ id: p.id, name: p.name, type: 'place' as const })),
  ]
}

export function findSubject(book: BookPayload, id: string): SubjectInfo | null {
  return allSubjects(book).find((s) => s.id === id) ?? null
}

/** The API path of a subject, under its book. */
export const subjectPath = (bookId: string, subject: Pick<SubjectInfo, 'id' | 'type'>) =>
  `/books/${encodeURIComponent(bookId)}/${subject.type}s/${encodeURIComponent(subject.id)}`

/** Its runs' target. */
export const subjectRunTarget = (subject: Pick<SubjectInfo, 'id' | 'type'>) => `${subject.type}:${subject.id}`

/** The status of a subject's approved look. */
export const lookStatus = (book: BookPayload, id: string) => book.statuses.references[id]

/** Approved (fresh, or accepted as it is): its look is what the pictures are drawn from. */
export const isApproved = (status: string | undefined) => status === 'fresh' || status === 'accepted'

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/**
 * Why a subject cannot be removed, in plain words, and what to do about it. `usages` are what the
 * server lists ("picture ill-2", "panel pn1", "beat b3"); a story beat can only be changed by writing
 * the story again, a picture by taking the subject out of it.
 */
export function inUseNote(name: string, type: SubjectType, usages: string[]): string | null {
  const kind = (word: string) => usages.filter((u) => u.startsWith(`${word} `)).length
  const pictures = kind('picture')
  const panels = kind('panel')
  const beats = kind('beat')
  const where = [
    ...(pictures > 0 ? [count(pictures, 'picture', 'pictures')] : []),
    ...(panels > 0 ? [`${count(panels, 'comic panel', 'comic panels')} where ${name} speaks`] : []),
    ...(beats > 0 ? [count(beats, 'story beat', 'story beats')] : []),
  ]
  if (where.length === 0) return null // not a kind of use this knows: the server's own words say it
  const list = where.length === 1 ? where[0] : `${where.slice(0, -1).join(', ')} and ${where[where.length - 1]}`
  const fixes = [
    ...(pictures > 0
      ? [type === 'place' ? 'Untick it under Use in scenes below.' : 'Take it out of those pictures in Illustrations.']
      : []),
    ...(panels > 0 ? ['Change who speaks in Pages.'] : []),
    ...(beats > 0
      ? [`A story beat names it, and only the story can change that. Write the story again in Story, without ${name}.`]
      : []),
  ]
  return `${name} is in ${list}, so it cannot be removed yet. ${fixes.join(' ')} Then remove it.`
}
