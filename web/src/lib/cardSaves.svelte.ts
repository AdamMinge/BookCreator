// How a subject's card (a character, a place or a thing) saves what the author types. A
// `.svelte.ts` module, so that the state it reports is a rune the card's template follows.
import { api } from './api'
import type { SaveState } from './autosave'
import { message as errorMessage } from './errors'
import type { BookPayload } from './types'

/**
 * Every save of the card goes through one chain, one after another: a save never overtakes an
 * earlier one, and `flush` can wait for all of them. A field edit whose save failed is remembered
 * with the value the author typed; a later save of another field does not make it saved, the card
 * reads "Could not save" until that field saves, and `flush` sends it again before anything is
 * made from the card.
 */
export class CardSaves {
  #state = $state<SaveState>('saved')
  #error = $state<string | null>(null)
  #failed = $state<Record<string, unknown>>({})
  #failedWhy = $state<string | null>(null)
  #last = $state<unknown>(null)
  #chain: Promise<unknown> = Promise.resolve()
  readonly #url: () => string
  readonly #onbook: (payload: BookPayload) => void

  /** `url` is the card's route (`/books/x/places/garden`), `onbook` takes the book an answer carries. */
  constructor(url: () => string, onbook: (payload: BookPayload) => void) {
    this.#url = url
    this.#onbook = onbook
  }

  get #unsaved(): boolean {
    return Object.keys(this.#failed).length > 0
  }

  /** What the card's save indicator shows: an edit that did not save keeps it at "error". */
  get state(): SaveState {
    return this.#state === 'saving' || !this.#unsaved ? this.#state : 'error'
  }

  /** Why, in words, when `state` is "error". */
  get error(): string | null {
    return this.#state === 'error' ? this.#error : this.#unsaved ? this.#failedWhy : null
  }

  /** The error of the last thing sent that failed (an `ApiError` with its code, say); null when it worked. */
  get lastFailure(): unknown {
    return this.#last
  }

  #queue<T>(work: () => Promise<T>): Promise<T | undefined> {
    const next = this.#chain.then(async () => {
      this.#state = 'saving'
      this.#error = null
      this.#last = null
      try {
        const result = await work()
        this.#state = 'saved'
        return result
      } catch (e) {
        this.#state = 'error'
        this.#error = errorMessage(e)
        this.#last = e
        return undefined
      }
    })
    this.#chain = next
    return next
  }

  async #settled(): Promise<void> {
    let tail: Promise<unknown>
    do {
      tail = this.#chain
      await tail
    } while (tail !== this.#chain) // a save queued meanwhile is waited for too
  }

  /** Wait until every save of the card has landed, sending failed field edits again. Throws, with
  the reason, if one still fails: nothing is made or approved from an edit the server does not have. */
  flush = async (): Promise<void> => {
    await this.#settled()
    if (this.#unsaved) {
      await this.save({ ...this.#failed })
      await this.#settled()
    }
    if (this.#unsaved) throw new Error(`Your last edit could not be saved: ${this.#failedWhy ?? 'unknown problem'}`)
  }

  /** Send `request`; its answer is the book as the server now has it. */
  send = (request: () => Promise<BookPayload>): Promise<BookPayload | undefined> =>
    this.#queue(async () => {
      const payload = await request()
      this.#onbook(payload)
      return payload
    })

  /** Save some fields of the card. A field that fails is remembered until it saves. */
  save = (fields: Record<string, unknown>): Promise<BookPayload | undefined> =>
    this.#queue(async () => {
      try {
        const payload = await api.put<BookPayload>(this.#url(), fields)
        this.#onbook(payload)
        this.#failed = Object.fromEntries(Object.entries(this.#failed).filter(([key]) => !(key in fields)))
        return payload
      } catch (e) {
        this.#failed = { ...this.#failed, ...fields }
        this.#failedWhy = errorMessage(e)
        throw e
      }
    })

  /** An edit the card refuses itself is not saved; an earlier failed edit of the same fields is
  then forgotten too, so that `flush` never sends a value the author has since changed. */
  refused = (keys: string[]): void => {
    this.#failed = Object.fromEntries(Object.entries(this.#failed).filter(([key]) => !keys.includes(key)))
  }
}
