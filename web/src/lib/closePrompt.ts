import { writable } from 'svelte/store'

export type CloseChoice = 'finish' | 'cancel' | 'stay'

export interface CloseRequest {
  choose(choice: CloseChoice): void
}

declare global {
  interface Window {
    /** Called by the launcher when the window is closed while work is running. */
    bookcreatorBeforeClose?: () => Promise<CloseChoice>
  }
}

export const closeRequest = writable<CloseRequest | null>(null)

let pending: ((choice: CloseChoice) => void) | null = null

export function installCloseHook(target: Window): void {
  target.bookcreatorBeforeClose = () =>
    new Promise<CloseChoice>((resolve) => {
      pending?.('stay') // a second question replaces the first
      const answer = (choice: CloseChoice) => {
        if (pending !== answer) return
        pending = null
        closeRequest.set(null)
        resolve(choice)
      }
      pending = answer
      closeRequest.set({ choose: answer })
    })
}
