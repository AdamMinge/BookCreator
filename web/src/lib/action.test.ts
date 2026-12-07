import { describe, expect, it } from 'vitest'
import { createAction } from './action.svelte'

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

describe('createAction', () => {
  it('is working while the action runs, and gives back its answer', async () => {
    const act = createAction()
    const answer = deferred<number>()
    const running = act.run(() => answer.promise)
    expect(act.working).toBe(true)
    answer.resolve(7)
    expect(await running).toBe(7)
    expect(act.working).toBe(false)
    expect(act.error).toBeNull()
  })

  it('shows what went wrong, and gives back nothing', async () => {
    const act = createAction()
    expect(await act.run(() => Promise.reject(new Error('That name is taken.')))).toBeUndefined()
    expect(act.error).toBe('That name is taken.')
    expect(act.working).toBe(false)
  })

  it('clears the last error when the next action starts', async () => {
    const act = createAction()
    await act.run(() => Promise.reject(new Error('no')))
    const answer = deferred<void>()
    const running = act.run(() => answer.promise)
    expect(act.error).toBeNull()
    answer.resolve()
    await running
  })

  it('stays working until the last of two overlapping actions is done', async () => {
    const act = createAction()
    const first = deferred<void>()
    const second = deferred<void>()
    const a = act.run(() => first.promise)
    const b = act.run(() => second.promise)
    first.resolve()
    await a
    expect(act.working).toBe(true)
    second.resolve()
    await b
    expect(act.working).toBe(false)
  })

  it('takes an error set from outside (a check before the action)', () => {
    const act = createAction()
    act.error = 'Your last edit could not be saved.'
    expect(act.error).toBe('Your last edit could not be saved.')
  })
})
