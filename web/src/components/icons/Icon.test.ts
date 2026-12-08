import { render, screen } from '@testing-library/svelte'
import { describe, expect, it } from 'vitest'
import Icon from './Icon.svelte'
import { ICON_NAMES } from './icons'

describe('Icon', () => {
  it('draws every icon of the set, BookCreator glyphs included', () => {
    for (const name of ['library', 'palette', 'image', 'users', 'map-pin', 'pen', 'pages', 'layout', 'export', 'activity', 'folder', 'book'])
      expect(ICON_NAMES, name).toContain(name)
    for (const name of ICON_NAMES) {
      const { container, unmount } = render(Icon, { name })
      expect(container.querySelectorAll('svg path').length, name).toBeGreaterThan(0)
      unmount()
    }
  })

  it('is hidden from assistive technology unless it has a title', () => {
    const { container, unmount } = render(Icon, { name: 'check', size: 20 })
    const svg = container.querySelector('svg')!
    expect(svg).toHaveAttribute('aria-hidden', 'true')
    expect(svg).toHaveAttribute('width', '20')
    unmount()

    render(Icon, { name: 'alert', title: 'Check failed' })
    expect(screen.getByRole('img', { name: 'Check failed' })).not.toHaveAttribute('aria-hidden')
  })
})
