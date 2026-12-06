import { describe, expect, it } from 'vitest'
import { UndoStack } from './undo'

describe('UndoStack', () => {
  it('starts empty', () => {
    const stack = new UndoStack<string>()
    expect(stack.canUndo).toBe(false)
    expect(stack.canRedo).toBe(false)
    expect(stack.undo()).toBeUndefined()
    expect(stack.redo()).toBeUndefined()
  })

  it('undoes the newest entry first, then the one before', () => {
    const stack = new UndoStack<string>()
    stack.push('a')
    stack.push('b')
    stack.push('c')
    expect(stack.canUndo).toBe(true)
    expect(stack.undo()).toBe('c')
    expect(stack.undo()).toBe('b')
    expect(stack.undo()).toBe('a')
    expect(stack.canUndo).toBe(false)
    expect(stack.undo()).toBeUndefined()
  })

  it('redoes in the order that was undone', () => {
    const stack = new UndoStack<string>()
    stack.push('a')
    stack.push('b')
    stack.undo()
    stack.undo()
    expect(stack.canRedo).toBe(true)
    expect(stack.redo()).toBe('a')
    expect(stack.redo()).toBe('b')
    expect(stack.canRedo).toBe(false)
    expect(stack.redo()).toBeUndefined()
    expect(stack.undo()).toBe('b') // and it can be undone again
  })

  it('a new entry after an undo drops what could have been redone', () => {
    const stack = new UndoStack<string>()
    stack.push('a')
    stack.push('b')
    stack.undo()
    stack.push('c')
    expect(stack.canRedo).toBe(false)
    expect(stack.undo()).toBe('c')
    expect(stack.undo()).toBe('a')
    expect(stack.undo()).toBeUndefined()
  })

  it('keeps at most 100 entries, dropping the oldest', () => {
    const stack = new UndoStack<number>()
    for (let n = 1; n <= 130; n++) stack.push(n)
    expect(stack.size).toBe(100)
    const seen: number[] = []
    for (let e = stack.undo(); e !== undefined; e = stack.undo()) seen.push(e)
    expect(seen).toHaveLength(100)
    expect(seen[0]).toBe(130)
    expect(seen[99]).toBe(31)
  })

  it('an undo that could not be applied can be taken back, so the entry is not lost', () => {
    const stack = new UndoStack<string>()
    stack.push('a')
    expect(stack.undo()).toBe('a')
    stack.redo() // the PUT failed: put the pointer back
    expect(stack.canUndo).toBe(true)
    expect(stack.undo()).toBe('a')
  })

  it('clear forgets everything', () => {
    const stack = new UndoStack<string>()
    stack.push('a')
    stack.clear()
    expect(stack.canUndo).toBe(false)
    expect(stack.size).toBe(0)
  })
})
