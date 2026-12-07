import type { BookPayload } from './types'

// The subjects of a book, found by id, for the cards that work on any of them. Today they are the
// characters; places and things join them through the same seams (Task 9).

/** What kind of subject it is, as its runs (`character:<id>`) and routes (`/characters/<id>`) name it. */
export type SubjectType = 'character'

export interface SubjectInfo {
  id: string
  name: string
  type: SubjectType
}

/** Every subject of the book, characters first. */
export function allSubjects(book: BookPayload): SubjectInfo[] {
  return book.spec.characters.map((c) => ({ id: c.id, name: c.name, type: 'character' as const }))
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
