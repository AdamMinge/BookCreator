// One action button's bookkeeping: working while it runs, and what went wrong. A `.svelte.ts`
// module, so that `working` and `error` are runes that a component's template follows.
import { message } from './errors'

export class Action {
  /** True while any action started with `run` is out. */
  working = $state(false)
  /** What went wrong with the last action, in words; null when nothing did. Writable, for checks a
  screen makes itself (an edit that could not be saved first). */
  error = $state<string | null>(null)
  #running = 0

  /** Run `fn`: its answer, or undefined with `error` set when it failed. */
  async run<R>(fn: () => Promise<R>): Promise<R | undefined> {
    this.error = null
    this.#running += 1
    this.working = true
    try {
      return await fn()
    } catch (e) {
      this.error = message(e)
      return undefined
    } finally {
      this.#running -= 1
      this.working = this.#running > 0
    }
  }
}

export function createAction(): Action {
  return new Action()
}
