// How a screen keeps what it shows in step with the server, when answers arrive out of order.
//
// - The newest load wins: an older load that answers later is dropped.
// - A load that started before an action's answer was taken is dropped (it is older than that
//   answer); a load started after it is kept.
// - An action's answer is always taken, even after a newer load; a load follows it, so the screen
//   settles on what the server knows now.
// - While text is unsaved or being saved (`keep()`), a load updates only labels and status: the
//   screen's `take` keeps the text, and a save that is out stays current (its answer is taken).
// - The error of an outdated load is dropped.

export type How = 'load' | 'action'

export interface ViewSyncOptions<T> {
  /** Ask the server for the view. */
  fetch: () => Promise<T>
  /**
   * Show a view. `how` says where it came from: a load, or the answer to an action (taken whole).
   * For a load while `keep()` is true, the screen takes only the labels and status and keeps the
   * text being typed or saved.
   */
  take: (v: T, how: How) => void
  /** True while text is unsaved or being saved. */
  keep?: () => boolean
  /** The newest load failed. */
  fail?: (e: unknown) => void
}

/** A save that is out. Its answer is out of date once the screen took a whole view since it started. */
export interface SaveToken {
  isCurrent(): boolean
}

export interface ViewSync<T> {
  /** Fetch the view and take it, unless it is outdated by the time it answers. */
  load(): Promise<void>
  /** Wait for an action's answer, take `pick(answer)` whole, then load to settle on the server's truth. */
  action<R>(p: Promise<R>, pick: (r: R) => T): Promise<R>
  /** Take an action's answer that arrived another way (a child's save, an `onbook` payload) whole.
  Loads that started before it are dropped; no load follows. */
  took(v: T): void
  /** A save answered and the screen took its labels itself: loads that started before are dropped. */
  answered(): void
  /** Call when a save starts; check `isCurrent()` when its answer arrives. */
  saving(): SaveToken
}

export function createViewSync<T>(options: ViewSyncOptions<T>): ViewSync<T> {
  const { fetch, take, keep = () => false, fail } = options
  let loads = 0 // the number of the newest load
  let answers = 0 // answers to actions and saves taken so far
  let wholes = 0 // whole views taken so far (loads without text kept, and actions)

  async function load(): Promise<void> {
    const mine = ++loads
    const since = answers
    const outdated = () => mine !== loads || since !== answers
    let next: T
    try {
      next = await fetch()
    } catch (e) {
      if (!outdated()) fail?.(e) // the error of an outdated request is not news
      return
    }
    if (outdated()) return
    if (!keep()) wholes += 1
    take(next, 'load')
  }

  function took(v: T): void {
    answers += 1
    wholes += 1
    take(v, 'action')
  }

  async function action<R>(p: Promise<R>, pick: (r: R) => T): Promise<R> {
    const answer = await p
    took(pick(answer))
    void load() // the answer is what the server knew when it was asked: settle on what it knows now
    return answer
  }

  return {
    load,
    action,
    took,
    answered() {
      answers += 1
    },
    saving() {
      const at = wholes
      return { isCurrent: () => at === wholes }
    },
  }
}

/**
 * Settle on the server a moment after answers stop coming: an answer taken with `took` is what
 * the server knew when it was asked, so a load follows, once, `ms` after the last answer (a run of
 * saves sends one load, not one per save).
 */
export function settleLater(load: () => void, ms = 250): { (): void; cancel(): void } {
  let timer: ReturnType<typeof setTimeout> | undefined
  const schedule = () => {
    clearTimeout(timer)
    timer = setTimeout(load, ms)
  }
  schedule.cancel = () => clearTimeout(timer)
  return schedule
}
