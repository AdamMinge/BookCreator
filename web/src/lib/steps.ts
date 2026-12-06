import type { BookPayload, ItemStatus, Step, StepStatus as ServerStepStatus } from './types'

export type StepStatus = 'done' | 'attention' | 'todo'

export interface StepInfo {
  status: StepStatus
  stale: number
}

const USABLE: ItemStatus[] = ['fresh', 'accepted']

function summarize(statuses: Record<string, ItemStatus>): StepInfo {
  const values = Object.values(statuses)
  const stale = values.filter((s) => s === 'stale').length
  if (stale > 0) return { status: 'attention', stale }
  const ready = values.length > 0 && values.every((s) => USABLE.includes(s))
  return { status: ready ? 'done' : 'todo', stale: 0 }
}

/**
 * What the sidebar shows for each step, from the book the API returned. Layout and Export need the
 * checks and the exports, which the server works out apart from the book (`stepStatus`); until it
 * has answered they read "not started".
 */
export function stepInfo(book: BookPayload, step: Step, stepStatus: ServerStepStatus | null = null): StepInfo {
  const current = book.state.current ?? {}
  switch (step) {
    case 'settings':
      return { status: 'done', stale: 0 }
    case 'characters':
      return summarize(book.statuses.references)
    case 'story':
      return { status: current.story ? 'done' : 'todo', stale: 0 }
    case 'pages':
      return { status: current.plan ? 'done' : 'todo', stale: 0 }
    case 'illustrations':
      return summarize(book.statuses.illustrations)
    case 'layout':
      return { status: stepStatus?.layout.status ?? 'todo', stale: 0 }
    case 'export':
      return { status: stepStatus?.export.status ?? 'todo', stale: stepStatus?.export.out_of_date ?? 0 }
    default:
      return { status: 'todo', stale: 0 }
  }
}

export const STATUS_WORDS: Record<StepStatus, string> = {
  done: 'done',
  attention: 'needs attention',
  todo: 'not started',
}
