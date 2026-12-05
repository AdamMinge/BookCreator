import { writable, type Readable } from 'svelte/store'

export type SaveState = 'saved' | 'saving' | 'unsaved' | 'error'

export interface Autosave {
  state: Readable<SaveState>
  /** The text of the last failure, or null. */
  error: Readable<string | null>
  /** Something was edited: save after a short pause. */
  schedule(): void
  /** Save a waiting edit now (e.g. when leaving the page). */
  flush(): Promise<void>
  /** Forget pending edits and any error: what is on screen was just reloaded from the server. */
  reset(): void
  destroy(): void
}

/**
 * Debounced saving. `fn` does the saving; it may return `false` to say that something stayed
 * unsaved (an invalid field), which leaves the state at "unsaved" without it being an error.
 */
export function createAutosave(fn: () => Promise<boolean | void>, delayMs = 600): Autosave {
  const state = writable<SaveState>('saved')
  const error = writable<string | null>(null)
  let timer: ReturnType<typeof setTimeout> | undefined
  let running: Promise<void> | null = null
  let editedWhileRunning = false

  function wait(): void {
    clearTimeout(timer)
    timer = setTimeout(() => void run(), delayMs)
  }

  async function execute(): Promise<void> {
    timer = undefined
    state.set('saving')
    error.set(null)
    let result: SaveState = 'saved'
    try {
      if ((await fn()) === false) result = 'unsaved'
    } catch (e) {
      result = 'error'
      error.set(e instanceof Error ? e.message : 'Could not save.')
    }
    running = null
    if (editedWhileRunning) {
      editedWhileRunning = false
      state.set('unsaved')
      wait()
    } else {
      state.set(result)
    }
  }

  function run(): Promise<void> {
    running ??= execute()
    return running
  }

  return {
    state: { subscribe: state.subscribe },
    error: { subscribe: error.subscribe },
    schedule() {
      if (running) {
        editedWhileRunning = true
        return
      }
      state.set('unsaved')
      wait()
    },
    async flush() {
      if (timer !== undefined) {
        clearTimeout(timer)
        await run()
      } else if (running) {
        await running
      }
    },
    reset() {
      clearTimeout(timer)
      timer = undefined
      editedWhileRunning = false
      error.set(null)
      state.set(running ? 'saving' : 'saved')
    },
    destroy() {
      clearTimeout(timer)
      timer = undefined
    },
  }
}
