import { describe, expect, it, vi } from 'vitest'
import { createViewSync, settleLater } from './viewSync'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const settle = () => new Promise((r) => setTimeout(r, 0))

/** A screen with one view: each load asks `answers` in turn; what was taken is in `taken`. */
function screenOf(options: { keep?: () => boolean } = {}) {
  const answers: Promise<string>[] = []
  const taken: [string, 'load' | 'action'][] = []
  const failed: unknown[] = []
  const fetch = vi.fn(() => answers.shift() ?? Promise.resolve('server'))
  const sync = createViewSync<string>({
    fetch,
    take: (v, how) => taken.push([v, how]),
    keep: options.keep,
    fail: (e) => failed.push(e),
  })
  /** The next load answers when the returned deferred is resolved. */
  const nextLoad = () => {
    const d = deferred<string>()
    answers.push(d.promise)
    return d
  }
  return { sync, taken, failed, fetch, nextLoad }
}

describe('createViewSync, loads', () => {
  it('takes a load', async () => {
    const { sync, taken } = screenOf()
    await sync.load()
    expect(taken).toEqual([['server', 'load']])
  })

  it('the newer load wins when the older one answers last', async () => {
    const { sync, taken, nextLoad } = screenOf()
    const older = nextLoad()
    const newer = nextLoad()
    const a = sync.load()
    const b = sync.load()
    newer.resolve('newer')
    await b
    older.resolve('older')
    await a
    expect(taken).toEqual([['newer', 'load']])
  })

  it('the newer load wins when the older one answers first', async () => {
    const { sync, taken, nextLoad } = screenOf()
    const older = nextLoad()
    const newer = nextLoad()
    const a = sync.load()
    const b = sync.load()
    older.resolve('older')
    await a
    newer.resolve('newer')
    await b
    expect(taken).toEqual([['newer', 'load']])
  })
})

describe('createViewSync, actions', () => {
  it('drops a load that started before an action answered (the action\'s answer wins over it)', async () => {
    const { sync, taken, nextLoad } = screenOf()
    const older = nextLoad()
    const loading = sync.load()
    nextLoad() // the follow-up load stays out
    const answer = await sync.action(Promise.resolve({ value: 'acted' }), (r) => r.value)
    expect(answer).toEqual({ value: 'acted' })
    older.resolve('older')
    await loading
    expect(taken).toEqual([['acted', 'action']])
  })

  it('keeps a load that started after the action answered', async () => {
    const { sync, taken, nextLoad } = screenOf()
    const follow = nextLoad()
    await sync.action(Promise.resolve('acted'), (r) => r)
    const after = nextLoad()
    const loading = sync.load()
    after.resolve('after')
    await loading
    follow.resolve('follow-up') // the action's own follow-up, older than the load after it
    await settle()
    expect(taken).toEqual([
      ['acted', 'action'],
      ['after', 'load'],
    ])
  })

  it('takes an action\'s answer that arrives after a newer load, then settles on the server\'s truth', async () => {
    const { sync, taken, fetch, nextLoad } = screenOf()
    const action = deferred<string>()
    const acting = sync.action(action.promise, (r) => r)
    const load = nextLoad()
    const loading = sync.load() // started while the action is out
    load.resolve('newer load')
    await loading
    const follow = nextLoad()
    action.resolve('acted') // older than what the load showed, but still taken
    await acting
    expect(fetch).toHaveBeenCalledTimes(2) // the follow-up load is out
    follow.resolve('server truth')
    await settle()
    expect(taken).toEqual([
      ['newer load', 'load'],
      ['acted', 'action'],
      ['server truth', 'load'],
    ])
  })

  it('takes nothing and loads nothing when the action fails', async () => {
    const { sync, taken, fetch } = screenOf()
    await expect(sync.action(Promise.reject(new Error('refused')), (r: string) => r)).rejects.toThrow('refused')
    expect(taken).toEqual([])
    expect(fetch).not.toHaveBeenCalled()
  })

  it('an answer that is already here is taken as an action, and older loads are dropped', async () => {
    const { sync, taken, fetch, nextLoad } = screenOf()
    const older = nextLoad()
    const loading = sync.load()
    sync.took('given')
    older.resolve('older')
    await loading
    expect(taken).toEqual([['given', 'action']])
    expect(fetch).toHaveBeenCalledTimes(1) // no follow-up: whoever had the answer settles
  })
})

describe('createViewSync, text being typed or saved', () => {
  it('a load while text is unsaved is passed as a load, and keeps the save that is out current', async () => {
    let typing = true
    const { sync, taken } = screenOf({ keep: () => typing })
    const save = sync.saving()
    await sync.load()
    expect(taken).toEqual([['server', 'load']])
    expect(save.isCurrent()).toBe(true) // the save's answer is still taken
    typing = false
    await sync.load()
    expect(save.isCurrent()).toBe(false) // a whole view was taken since the save started
  })

  it('an action\'s answer outdates a save that started before it', async () => {
    const { sync, nextLoad } = screenOf()
    nextLoad() // the follow-up load stays out
    const save = sync.saving()
    await sync.action(Promise.resolve('acted'), (r) => r)
    expect(save.isCurrent()).toBe(false)
    expect(sync.saving().isCurrent()).toBe(true)
  })

  it('drops a load that started before a save answered', async () => {
    const { sync, taken, nextLoad } = screenOf({ keep: () => true })
    const save = sync.saving()
    const older = nextLoad()
    const loading = sync.load()
    expect(save.isCurrent()).toBe(true)
    sync.answered() // the save's answer is here, and the screen took its labels
    older.resolve('older than the save')
    await loading
    expect(taken).toEqual([])
    expect(save.isCurrent()).toBe(true) // a save's answer is not a whole view: other saves stay current
  })
})

describe('createViewSync, errors', () => {
  it('shows the error of the newest load', async () => {
    const { sync, failed, nextLoad } = screenOf()
    const load = nextLoad()
    const loading = sync.load()
    load.reject(new Error('down'))
    await loading
    expect(failed).toEqual([new Error('down')])
  })

  it('drops the error of an older load that fails after a newer one succeeded', async () => {
    const { sync, taken, failed, nextLoad } = screenOf()
    const older = nextLoad()
    const newer = nextLoad()
    const a = sync.load()
    const b = sync.load()
    newer.resolve('newer')
    await b
    older.reject(new Error('the old request failed'))
    await a
    expect(failed).toEqual([])
    expect(taken).toEqual([['newer', 'load']])
  })

  it('drops the error of a load that started before an action answered', async () => {
    const { sync, failed, nextLoad } = screenOf()
    const older = nextLoad()
    const loading = sync.load()
    await sync.action(Promise.resolve('acted'), (r) => r)
    older.reject(new Error('old'))
    await loading
    expect(failed).toEqual([])
  })
})

describe('settleLater', () => {
  it('loads once, a moment after the last of a run of answers', () => {
    vi.useFakeTimers()
    try {
      const load = vi.fn()
      const settle = settleLater(load, 250)
      settle()
      vi.advanceTimersByTime(200)
      settle()
      vi.advanceTimersByTime(200)
      expect(load).not.toHaveBeenCalled()
      vi.advanceTimersByTime(60)
      expect(load).toHaveBeenCalledTimes(1)
      settle()
      settle.cancel()
      vi.advanceTimersByTime(1000)
      expect(load).toHaveBeenCalledTimes(1)
    } finally {
      vi.useRealTimers()
    }
  })
})
