import { afterEach, describe, expect, it } from 'vitest'
import { focusTarget } from './focus'

afterEach(() => (document.body.innerHTML = ''))

describe('focusTarget', () => {
  it('focuses the element that carries the target', () => {
    document.body.innerHTML = '<div data-focus="page/page-1" tabindex="-1"></div><input data-focus="dedication" />'
    expect(focusTarget('dedication')).toBe(true)
    expect(document.activeElement?.getAttribute('data-focus')).toBe('dedication')
    expect(focusTarget('page/page-1')).toBe(true)
    expect(document.activeElement?.getAttribute('data-focus')).toBe('page/page-1')
  })

  it('says so when there is none', () => {
    document.body.innerHTML = '<div data-focus="a"></div>'
    expect(focusTarget('b')).toBe(false)
    expect(focusTarget(null)).toBe(false)
  })
})
