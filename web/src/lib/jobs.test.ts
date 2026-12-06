import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JobRun } from './types'

vi.mock('./api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

import { api } from './api'
import { jobRequest, mergeRun, watchJobs } from './jobs'

class FakeSocket {
  static all: FakeSocket[] = []
  onopen: (() => void) | null = null
  onmessage: ((m: { data: string }) => void) | null = null
  onclose: (() => void) | null = null
  constructor(public url: string) {
    FakeSocket.all.push(this)
  }
  close() {
    this.onclose?.()
  }
  send(event: object) {
    this.onmessage?.({ data: JSON.stringify(event) })
  }
}

const run = (over: Partial<JobRun> = {}): JobRun => ({
  run_id: 'r1',
  label: 'Pictures',
  state: 'running',
  done: 1,
  total: 3,
  current: 'ill-2',
  error: null,
  seq: 5,
  ...over,
})

beforeEach(() => {
  FakeSocket.all = []
  vi.stubGlobal('WebSocket', FakeSocket)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('mergeRun', () => {
  it('adds new runs, replaces newer news and ignores older news', () => {
    const runs = mergeRun([], run())
    expect(runs).toHaveLength(1)
    expect(mergeRun(runs, run({ done: 2, seq: 6 }))[0].done).toBe(2)
    expect(mergeRun(runs, run({ done: 0, seq: 4 }))[0].done).toBe(1)
    expect(mergeRun(runs, run({ run_id: 'r2' }))).toHaveLength(2)
  })
})

describe('watchJobs', () => {
  it('hydrates from the job list on start and again whenever the socket reconnects', async () => {
    vi.useFakeTimers()
    vi.mocked(api.get).mockResolvedValueOnce({ runs: [run({ state: 'paused', seq: 3 })] })
    const seen: JobRun[][] = []
    const stop = watchJobs('my book', (runs) => seen.push(runs))
    expect(api.get).toHaveBeenCalledWith('/books/my%20book/jobs')
    await vi.waitFor(() => expect(seen.at(-1)?.[0].state).toBe('paused'))

    const socket = FakeSocket.all.at(-1)!
    socket.onopen?.()
    socket.send({ type: 'job', book_id: 'my book', ...run({ state: 'running', done: 2, seq: 4 }) })
    expect(seen.at(-1)?.[0].done).toBe(2)

    // the connection drops; events are missed; on reconnect the list is fetched again
    vi.mocked(api.get).mockResolvedValueOnce({ runs: [run({ state: 'complete', done: 3, seq: 9 })] })
    socket.onclose?.()
    await vi.advanceTimersByTimeAsync(600)
    FakeSocket.all.at(-1)!.onopen?.()
    expect(api.get).toHaveBeenCalledTimes(2)
    await vi.waitFor(() => expect(seen.at(-1)?.[0].state).toBe('complete'))
    stop()
  })

  it('hands every job event to the caller', async () => {
    vi.mocked(api.get).mockResolvedValue({ runs: [] })
    const events: JobRun[] = []
    const stop = watchJobs('b', () => {}, (r) => events.push(r))
    FakeSocket.all.at(-1)!.send({ type: 'job', book_id: 'b', ...run({ state: 'failed' }) })
    FakeSocket.all.at(-1)!.send({ type: 'other', book_id: 'b' })
    expect(events.map((e) => e.state)).toEqual(['failed'])
    stop()
  })
})

describe('jobRequest', () => {
  it('aims every control at the one run whose button was pressed', () => {
    expect(jobRequest('my book', 'pause', 'r1')).toEqual({ path: '/books/my%20book/jobs/pause', body: { run_id: 'r1' } })
    expect(jobRequest('b', 'resume', 'r2')).toEqual({ path: '/books/b/jobs/resume', body: { run_id: 'r2' } })
    expect(jobRequest('b', 'cancel', 'r3')).toEqual({ path: '/books/b/jobs/cancel', body: { run_id: 'r3' } })
    expect(jobRequest('b', 'retry-unknown', 'r 4')).toEqual({ path: '/books/b/jobs/r%204/retry-unknown', body: undefined })
  })
})
