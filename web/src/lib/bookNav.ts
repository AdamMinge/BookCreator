// The book that is open, for the app sidebar to list its steps (FlowForge lists its runs in the same place). Book.svelte
// publishes it while it shows a book and takes it back when it closes.
import { writable } from 'svelte/store'
import type { BookPayload, Step, StepStatus } from './types'

export type BookNav = { id: string; step: Step; book: BookPayload; stepStatus: StepStatus | null }

export const bookNav = writable<BookNav | null>(null)

export function publishBookNav(value: BookNav): void {
  bookNav.set(value)
}

/** Clears the sidebar's book, unless another book has taken its place meanwhile. */
export function clearBookNav(id: string): void {
  bookNav.update((current) => (current?.id === id ? null : current))
}
