/** The limit of one session: older edits are forgotten. */
export const UNDO_LIMIT = 100

/**
 * An undo/redo history. `push` records a change; `undo` hands back the newest change that is still
 * done (the caller then restores its "before"), `redo` the newest undone one (the caller applies
 * its "after"). A new change after an undo drops what could have been redone.
 *
 * `undo` and `redo` move first and the caller applies afterwards. If applying fails, the opposite
 * call puts the entry back where it was.
 */
export class UndoStack<T> {
  private entries: T[] = []
  /** How many entries are in effect; the ones after it can be redone. */
  private at = 0

  get canUndo(): boolean {
    return this.at > 0
  }

  get canRedo(): boolean {
    return this.at < this.entries.length
  }

  get size(): number {
    return this.entries.length
  }

  push(entry: T): void {
    this.entries = [...this.entries.slice(0, this.at), entry]
    if (this.entries.length > UNDO_LIMIT) this.entries = this.entries.slice(-UNDO_LIMIT)
    this.at = this.entries.length
  }

  undo(): T | undefined {
    if (!this.canUndo) return undefined
    this.at -= 1
    return this.entries[this.at]
  }

  redo(): T | undefined {
    if (!this.canRedo) return undefined
    const entry = this.entries[this.at]
    this.at += 1
    return entry
  }

  clear(): void {
    this.entries = []
    this.at = 0
  }
}
