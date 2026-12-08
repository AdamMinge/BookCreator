import { get } from 'svelte/store'
import { beforeEach, describe, expect, it } from 'vitest'
import { makePayload } from '../test-fixtures'
import { bookNav, clearBookNav, publishBookNav } from './bookNav'

beforeEach(() => bookNav.set(null))

describe('bookNav', () => {
  it('holds the open book for the app sidebar', () => {
    const book = makePayload()
    publishBookNav({ id: 'a', step: 'story', book, stepStatus: null })
    expect(get(bookNav)).toEqual({ id: 'a', step: 'story', book, stepStatus: null })
  })

  it('clears only the book it is asked to clear', () => {
    publishBookNav({ id: 'b', step: 'story', book: makePayload(), stepStatus: null })
    clearBookNav('a') // a book that closed after the next one opened
    expect(get(bookNav)?.id).toBe('b')
    clearBookNav('b')
    expect(get(bookNav)).toBeNull()
  })
})
