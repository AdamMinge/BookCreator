import { describe, expect, it } from 'vitest'
import { hrefFor, parseRoute } from './stores'

describe('routes', () => {
  it('parses the hash routes', () => {
    expect(parseRoute('')).toEqual({ name: 'library' })
    expect(parseRoute('#/')).toEqual({ name: 'library' })
    expect(parseRoute('#/settings')).toEqual({ name: 'settings' })
    expect(parseRoute('#/new')).toEqual({ name: 'new' })
    expect(parseRoute('#/presets')).toEqual({ name: 'presets' })
    expect(parseRoute('#/book/moon-rabbit')).toEqual({ name: 'book', id: 'moon-rabbit', step: null })
    expect(parseRoute('#/book/moon-rabbit/pages')).toEqual({ name: 'book', id: 'moon-rabbit', step: 'pages' })
  })

  it('falls back to the library for anything else, including an unknown step', () => {
    expect(parseRoute('#/nope')).toEqual({ name: 'library' })
    expect(parseRoute('#/book/x/bogus')).toEqual({ name: 'book', id: 'x', step: null })
    expect(parseRoute('#/book/')).toEqual({ name: 'library' })
  })

  it('reads and builds a focus target for a step', () => {
    expect(parseRoute('#/book/x/illustrations?focus=illustration%2Fill-2')).toEqual({
      name: 'book',
      id: 'x',
      step: 'illustrations',
      focus: 'illustration/ill-2',
    })
    expect(hrefFor({ name: 'book', id: 'x', step: 'pages', focus: 'page/page-3' })).toBe('#/book/x/pages?focus=page%2Fpage-3')
    expect(parseRoute('#/book/x/layout?other=1')).toEqual({ name: 'book', id: 'x', step: 'layout' })
    expect(parseRoute('#/book/x?focus=a')).toEqual({ name: 'book', id: 'x', step: null })
    expect(parseRoute(hrefFor({ name: 'book', id: 'a b', step: 'layout', focus: 'page/p?1&2' }))).toEqual({
      name: 'book',
      id: 'a b',
      step: 'layout',
      focus: 'page/p?1&2',
    })
  })

  it('reads and builds a section of Settings', () => {
    expect(parseRoute('#/settings?section=local-ai')).toEqual({ name: 'settings', section: 'local-ai' })
    expect(hrefFor({ name: 'settings', section: 'local-ai' })).toBe('#/settings?section=local-ai')
    expect(hrefFor({ name: 'settings' })).toBe('#/settings')
  })

  it('builds hrefs', () => {
    expect(hrefFor({ name: 'presets' })).toBe('#/presets')
    expect(hrefFor({ name: 'book', id: 'a', step: 'story' })).toBe('#/book/a/story')
    expect(hrefFor({ name: 'library' })).toBe('#/')
  })
})
