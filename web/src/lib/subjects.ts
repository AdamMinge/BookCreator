import { api } from './api'
import { isLive, runsFor } from './stepRuns'
import type { BookPayload, CandidateList, JobRun } from './types'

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
 * Where a subject is used, in plain words, and what removing it everywhere does. `usages` are what
 * the server lists ("picture ill-2", "panel pn1", "beat b3"). A character who speaks in a panel
 * cannot go before someone else has those lines (`speaks`). Null when no kind of use is known.
 */
export function inUseNote(name: string, usages: string[]): { text: string; speaks: boolean } | null {
  const kind = (word: string) => usages.filter((u) => u.startsWith(`${word} `)).length
  const pictures = kind('picture')
  const panels = kind('panel')
  const beats = kind('beat')
  const where = [
    ...(pictures > 0 ? [count(pictures, 'picture', 'pictures')] : []),
    ...(panels > 0 ? [`${count(panels, 'panel', 'panels')} where ${name} speaks`] : []),
    ...(beats > 0 ? [count(beats, 'part of the story', 'parts of the story')] : []),
  ]
  if (where.length === 0) return null
  const list = where.length === 1 ? where[0] : `${where.slice(0, -1).join(', ')} and ${where[where.length - 1]}`
  if (panels > 0) {
    return { text: `${name} is in ${list}. Give those lines to someone else in Story, or take them out, then remove ${name}.`, speaks: true }
  }
  return {
    text:
      `${name} is in ${list}. You can take ${name} out of all of them here. The words of the story do not change, ` +
      `so read them once more. Pictures already made with ${name} go out of date.`,
    speaks: false,
  }
}

/**
 * Start making versions of the look of every character (or place and thing) that has none yet and
 * none on the way. They are queued one after another; nothing is chosen. Returns how many were started.
 */
export async function makeMissingLooks(book: BookPayload, type: SubjectType, runs: JobRun[]): Promise<number> {
  let started = 0
  for (const subject of allSubjects(book)) {
    if (subject.type !== type || isApproved(lookStatus(book, subject.id)) || isLive(runsFor(runs, subjectRunTarget(subject)))) continue
    const target = encodeURIComponent(`design/${subject.id}`)
    const made = await api.get<CandidateList>(`/books/${encodeURIComponent(book.spec.id)}/candidates?target=${target}`)
    if (made.candidates.length > 0) continue
    await api.post(`${subjectPath(book.spec.id, subject)}/designs`, {})
    started += 1
  }
  return started
}
