import type { BookPayload, ItemStatus, Step, StepStatus as ServerStepStatus } from './types'
import { STEPS, navigate } from './stores'

/**
 * `done` means finished and checked (approved, for Story and Pages), `draft` means there is
 * something but it is not approved, `attention` means something needs the author, `todo` is not
 * started and `optional` is a step that may be skipped (no step uses it yet).
 */
export type StepStatus = 'done' | 'draft' | 'attention' | 'todo' | 'optional'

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

/** Done only while the current revision is the approved one; a draft that was never approved, or was changed since, is a draft. */
function approval(book: BookPayload, kind: 'story' | 'plan'): StepStatus {
  const current = book.state.current?.[kind]
  if (!current) return 'todo'
  return book.state.step_approvals?.[kind] === current ? 'done' : 'draft'
}

/**
 * What the sidebar shows for each step, from the book the API returned. Layout and Export need the
 * checks and the exports, which the server works out apart from the book (`stepStatus`); until it
 * has answered they read "not started".
 */
export function stepInfo(book: BookPayload, step: Step, stepStatus: ServerStepStatus | null = null): StepInfo {
  switch (step) {
    case 'settings':
      return { status: 'done', stale: 0 }
    case 'characters':
      return summarize(book.statuses.references)
    case 'story':
      return { status: approval(book, 'story'), stale: 0 }
    case 'pages':
      return { status: approval(book, 'plan'), stale: 0 }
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
  draft: 'draft, not approved',
  attention: 'needs attention',
  todo: 'not started',
  optional: 'optional',
}

/** The footer's primary once a step is done: "Continue to Pages →", which goes there. */
export function continueTo(bookId: string, from: Step): { label: string; onclick: () => void } {
  const at = STEPS.findIndex((s) => s.id === from)
  const next = STEPS[Math.min(at + 1, STEPS.length - 1)]
  return {
    label: `Continue to ${next.label} →`,
    onclick: () => navigate({ name: 'book', id: bookId, step: next.id }),
  }
}
