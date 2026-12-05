import { describe, expect, it } from 'vitest'
import { hrefFor, parseRoute } from './stores'

describe('routes', () => {
  it('parses the hash routes', () => {
    expect(parseRoute('')).toEqual({ name: 'library' })
    expect(parseRoute('#/')).toEqual({ name: 'library' })
    expect(parseRoute('#/settings')).toEqual({ name: 'settings' })
    expect(parseRoute('#/new')).toEqual({ name: 'new' })
    expect(parseRoute('#/book/moon-rabbit')).toEqual({ name: 'book', id: 'moon-rabbit', step: null })
    expect(parseRoute('#/book/moon-rabbit/pages')).toEqual({ name: 'book', id: 'moon-rabbit', step: 'pages' })
  })

  it('falls back to the library for anything else, including an unknown step', () => {
    expect(parseRoute('#/nope')).toEqual({ name: 'library' })
    expect(parseRoute('#/book/x/bogus')).toEqual({ name: 'book', id: 'x', step: null })
    expect(parseRoute('#/book/')).toEqual({ name: 'library' })
  })

  it('builds hrefs', () => {
    expect(hrefFor({ name: 'book', id: 'a', step: 'story' })).toBe('#/book/a/story')
    expect(hrefFor({ name: 'library' })).toBe('#/')
  })
})
