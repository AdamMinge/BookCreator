// The job runs of one book: fetched from the API, then kept current by the event socket.

import { api } from './api'
import { onReconnect, subscribe } from './events'
import type { JobAction, JobRun, JobSnapshot } from './types'

/** Put `run` into `runs`, unless what we have is newer (a higher `seq`). */
export function mergeRun(runs: JobRun[], run: JobRun): JobRun[] {
  const i = runs.findIndex((r) => r.run_id === run.run_id)
  if (i < 0) return [...runs, run]
  if ((runs[i].seq ?? 0) > (run.seq ?? 0)) return runs
  const next = runs.slice()
  next[i] = run
  return next
}

/**
 * Follow a book's job runs. The list is fetched at once and again after every reconnect of the
 * event socket (events sent while it was down are lost), and every job event updates it.
 */
export function watchJobs(
  bookId: string,
  onRuns: (runs: JobRun[]) => void,
  onEvent?: (run: JobRun) => void,
): () => void {
  let runs: JobRun[] = []
  let stopped = false
  const set = (next: JobRun[]) => {
    runs = next
    onRuns(runs)
  }

  async function hydrate(): Promise<void> {
    try {
      const snapshot = await api.get<JobSnapshot>(`/books/${encodeURIComponent(bookId)}/jobs`)
      if (stopped) return
      set(snapshot.runs.reduce(mergeRun, runs))
    } catch {
      // the events keep coming; the next reconnect fetches again
    }
  }

  // Listen first, then fetch: nothing that happens in between is missed.
  const off = subscribe(bookId, (event) => {
    if (event.type !== 'job') return
    const run = event as unknown as JobRun
    set(mergeRun(runs, run))
    onEvent?.(run)
  })
  const offReconnect = onReconnect(() => void hydrate())
  void hydrate()
  return () => {
    stopped = true
    off()
    offReconnect()
  }
}

/** The API call for a run's button: it acts on that run only, never on the book's other runs. */
export function jobRequest(
  bookId: string,
  action: JobAction,
  runId: string,
): { path: string; body: { run_id: string } | undefined } {
  const book = `/books/${encodeURIComponent(bookId)}/jobs`
  if (action === 'retry-unknown') {
    return { path: `${book}/${encodeURIComponent(runId)}/retry-unknown`, body: undefined }
  }
  return { path: `${book}/${action}`, body: { run_id: runId } }
}
