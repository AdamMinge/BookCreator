// Ported from FlowForge (web/src/lib/theme.test.ts).
import { get } from 'svelte/store'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const KEY = 'bookcreator.theme'

// The store reads the stored choice when the module loads: each test loads a fresh copy.
async function load() {
  vi.resetModules()
  return import('./theme')
}

beforeEach(() => {
  localStorage.clear()
  delete document.documentElement.dataset.theme
})

describe('theme', () => {
  it('is dark when nothing is stored', async () => {
    const { theme, DEFAULT_THEME } = await load()
    expect(DEFAULT_THEME).toBe('dark')
    expect(get(theme)).toBe('dark')
  })

  it('starts from the stored choice', async () => {
    localStorage.setItem(KEY, 'light')
    const { theme } = await load()
    expect(get(theme)).toBe('light')
  })

  it('ignores a stored value that is not a choice', async () => {
    localStorage.setItem(KEY, 'purple')
    const { theme } = await load()
    expect(get(theme)).toBe('dark')
  })

  it('stores a new choice and applies it to the page', async () => {
    const { theme } = await load()
    theme.set('light')
    expect(localStorage.getItem(KEY)).toBe('light')
    expect(document.documentElement.dataset.theme).toBe('light')
    theme.update(() => 'auto')
    expect(localStorage.getItem(KEY)).toBe('auto')
    expect(document.documentElement.dataset.theme).toBe('auto')
    expect(get(theme)).toBe('auto')
  })

  it('applyTheme sets data-theme on the root element', async () => {
    const { applyTheme } = await load()
    applyTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
  })

  it('still works when storage is unavailable', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    const { theme } = await load()
    expect(get(theme)).toBe('dark')
    theme.set('light')
    expect(document.documentElement.dataset.theme).toBe('light')
  })
})
