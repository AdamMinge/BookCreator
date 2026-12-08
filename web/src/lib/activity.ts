// What the activity drawer and the bar know about runs: which filter a run is in, how long it took
// in words, and where an item's picture is.

import type { CardHolder, RunItem, JobRun } from './types'
import { hrefFor } from './stores'

/** Below this width the drawer covers the step instead of sitting beside it. */
export const OVERLAY_QUERY = '(max-width: 1250px)'

export type FilterId = 'running' | 'needs' | 'finished' | 'all'

export const FILTERS: { id: FilterId; label: string }[] = [
  { id: 'running', label: 'Running' },
  { id: 'needs', label: 'Needs you' },
  { id: 'finished', label: 'Finished' },
  { id: 'all', label: 'All' },
]

/** Waiting, running, or paused: work that is not over. */
export const isGoing = (run: JobRun) => ['pending', 'running', 'paused'].includes(run.state)
/** Making now or about to: the time of such a run is still counting. */
export const isLive = (run: JobRun) => run.state === 'pending' || run.state === 'running'
export const isFinal = (run: JobRun) => !isGoing(run)
/** Finished work with items of unknown outcome: the author decides what to do with them. */
export const hasUnclear = (run: JobRun) => (run.unknown ?? 0) > 0 && !isLive(run)
/** A failed run, or one with items that may or may not have been made. */
export const needsYou = (run: JobRun) => run.state === 'failed' || run.state === 'unknown' || hasUnclear(run)

/** The filter a run is in, besides All: going, needing the author, or over. */
export function groupOf(run: JobRun): Exclude<FilterId, 'all'> {
  if (needsYou(run) && !isGoing(run)) return 'needs'
  return isGoing(run) ? 'running' : 'finished'
}

export const inFilter = (filter: FilterId, run: JobRun) => filter === 'all' || groupOf(run) === filter

export function countRuns(runs: JobRun[]): Record<FilterId, number> {
  const counts: Record<FilterId, number> = { running: 0, needs: 0, finished: 0, all: runs.length }
  for (const run of runs) counts[groupOf(run)] += 1
  return counts
}

/** The number on the header button: what is going plus what needs the author. */
export function attentionCount(runs: JobRun[]): number {
  const counts = countRuns(runs)
  return counts.running + counts.needs
}

/** Where the drawer starts: on what is going, else on what needs the author, else on everything. */
export function firstFilter(runs: JobRun[]): FilterId {
  const counts = countRuns(runs)
  return counts.running > 0 ? 'running' : counts.needs > 0 ? 'needs' : 'all'
}

const two = (n: number) => String(n).padStart(2, '0')

/** The local time, "09:05". Empty for a run or event without one (an old log). */
export function formatTime(iso: string | null | undefined): string {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return `${two(date.getHours())}:${two(date.getMinutes())}`
}

/** "40 s", "4 min", "1 h 5 min": whole units, rounded down. */
export function formatDuration(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000))
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} min`
  const rest = minutes % 60
  return rest === 0 ? `${Math.floor(minutes / 60)} h` : `${Math.floor(minutes / 60)} h ${rest} min`
}

/** How long the run took (or has been going). Null when it cannot be known: a finished run of an
 * old log has no end time. */
export function durationOf(run: JobRun, now: number): string | null {
  if (!run.created_at) return null
  const start = Date.parse(run.created_at)
  if (Number.isNaN(start)) return null
  if (run.ended_at) return formatDuration(Date.parse(run.ended_at) - start)
  return isGoing(run) ? formatDuration(now - start) : null
}

/** The key the step looks for to focus a card or a picture (`data-focus`). */
const FOCUS: Record<NonNullable<RunItem['open']>['step'], string> = {
  illustrations: 'illustration',
  characters: 'character',
  places: 'place',
}

/** The address of an item's picture: its picture in Illustrations, or the card of its character
 * or place. */
export function openHref(bookId: string, open: NonNullable<RunItem['open']>): string {
  return hrefFor({ name: 'book', id: bookId, step: open.step, focus: `${FOCUS[open.step]}/${open.id}` })
}

export const ITEM_WORDS: Record<RunItem['state'], string> = {
  complete: 'Made',
  failed: 'Failed',
  unknown: 'May or may not have been made',
  pending: 'Waiting',
  running: 'Making now',
  cancelled: 'Cancelled',
}

export const RUN_WORDS: Record<JobRun['state'], string> = {
  pending: 'Waiting',
  running: 'Running',
  paused: 'Paused',
  cancelled: 'Cancelled',
  complete: 'Finished',
  failed: 'Failed',
  unknown: 'Needs your review',
}

/** The one word for a run's state, in the bar and in the drawer: a run with items that may not have
 * been made needs review, whether it finished or was cancelled. */
export const runWord = (run: JobRun): string =>
  hasUnclear(run) && run.state !== 'unknown' ? RUN_WORDS.unknown : (RUN_WORDS[run.state] ?? run.state)

/** What a run waiting for the graphics card says, from what holds the card (the server says
 * which: `progress.waiting`). */
export const waitWords = (holder: CardHolder): string =>
  holder === 'story' ? 'Waiting for the story to finish' : 'Waiting for the pictures to finish'

/** What a live run waits for while the graphics card is someone else's: the pictures or the
 * story that hold it (of any book). Null when it does not wait. */
export function waitNote(run: JobRun): string | null {
  const holder = isLive(run) ? run.progress?.waiting : undefined
  return holder ? waitWords(holder) : null
}

/** How a run's word is coloured: for the author's attention, done, or plain. */
export const runTone = (run: JobRun): 'attention' | 'done' | '' => (needsYou(run) ? 'attention' : run.state === 'complete' ? 'done' : '')

/** What the author should know before trying again: some pictures may be made twice. */
export const unclearNote = (run: JobRun): string =>
  `${run.unknown ?? 0} may or may not have been made. Trying again may make some of them twice.`

/** What the bar says for a moment when a run that was going ends. */
export function endNotice(run: JobRun): string | null {
  switch (run.state) {
    case 'complete':
      return `${run.label} finished`
    case 'cancelled':
      return `${run.label} cancelled`
    case 'failed':
      return `${run.label} failed`
    case 'unknown':
      return `${run.label} finished; some of it needs your review`
    default:
      return null
  }
}

export const OPEN_KEY = 'bookcreator.activity.open'

/** Whether the drawer was left open (the author's choice is kept between visits). */
export function readOpen(): boolean {
  try {
    return window.localStorage.getItem(OPEN_KEY) === 'true'
  } catch {
    return false // storage can be refused: the drawer is simply closed
  }
}

export function writeOpen(open: boolean): void {
  try {
    window.localStorage.setItem(OPEN_KEY, String(open))
  } catch {
    // not kept: it is only a convenience
  }
}
