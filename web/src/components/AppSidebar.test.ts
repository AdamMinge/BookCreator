import { render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { bookNav } from '../lib/bookNav'
import { makePayload, makeSpec } from '../test-fixtures'
import AppSidebar from './AppSidebar.svelte'

beforeEach(() => {
  localStorage.clear()
  bookNav.set(null)
  window.location.hash = '#/'
})
afterEach(() => bookNav.set(null))

const main = () => screen.getByRole('navigation', { name: 'Main' })

describe('AppSidebar', () => {
  it('has the main navigation with the current screen marked', () => {
    window.location.hash = '#/presets'
    render(AppSidebar)
    const links = within(main()).getAllByRole('link')
    expect(links.map((link) => link.textContent?.trim())).toEqual(['Library', 'Presets', 'Settings'])
    expect(within(main()).getByRole('link', { name: 'Presets' })).toHaveAttribute('aria-current', 'page')
    expect(within(main()).getByRole('link', { name: 'Library' })).not.toHaveAttribute('aria-current')
  })

  it('keeps Library marked inside a book and while making a new one', () => {
    window.location.hash = '#/new'
    render(AppSidebar)
    expect(within(main()).getByRole('link', { name: 'Library' })).toHaveAttribute('aria-current', 'true')
  })

  it("shows the open book's title and its steps", () => {
    bookNav.set({ id: 'moon-rabbit', step: 'story', book: makePayload({ spec: makeSpec({ title: 'Moon Rabbit' }) }), stepStatus: null })
    render(AppSidebar)
    expect(screen.getByText('Moon Rabbit')).toBeInTheDocument()
    const steps = screen.getByRole('navigation', { name: 'Book steps' })
    expect(within(steps).getByRole('link', { name: /Story/ })).toHaveAttribute('aria-current', 'page')
  })

  it('has no steps when no book is open', () => {
    render(AppSidebar)
    expect(screen.queryByRole('navigation', { name: 'Book steps' })).toBeNull()
  })

  it('offers a new book and the theme', () => {
    render(AppSidebar)
    expect(screen.getByRole('link', { name: 'New book' })).toHaveAttribute('href', '#/new')
    expect(screen.getByRole('button', { name: /^Theme:/ })).toBeInTheDocument()
  })

  it('collapses to a rail of icons and remembers it', async () => {
    render(AppSidebar)
    await userEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }))
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument()
    expect(localStorage.getItem('bookcreator.sidebar')).toBe('collapsed')
    // the names are still read aloud
    expect(within(main()).getByRole('link', { name: 'Settings' })).toHaveAttribute('title', 'Settings')
    expect(within(main()).getByText('Settings')).toHaveClass('visually-hidden')
  })

  it('starts collapsed when it was left so', () => {
    localStorage.setItem('bookcreator.sidebar', 'collapsed')
    render(AppSidebar)
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument()
  })
})
