import { render, screen } from '@testing-library/svelte'
import { describe, expect, it } from 'vitest'
import { makePayload } from '../test-fixtures'
import Sidebar from './Sidebar.svelte'

describe('Sidebar', () => {
  it('lists every step as a link and marks the current one', () => {
    render(Sidebar, { bookId: 'moon-rabbit', step: 'story', book: makePayload() })
    const steps = ['Book settings', 'Characters', 'Story', 'Pages', 'Illustrations', 'Layout', 'Export']
    for (const name of steps) expect(screen.getByRole('link', { name: new RegExp(name) })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Story/ })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: /Pages/ })).toHaveAttribute('href', '#/book/moon-rabbit/pages')
  })

  it('shows a stale count as a badge', () => {
    const book = makePayload({
      statuses: { references: { a: 'stale', b: 'stale', c: 'fresh' }, illustrations: { i1: 'stale' } },
    })
    render(Sidebar, { bookId: 'moon-rabbit', step: 'settings', book })
    expect(screen.getByRole('link', { name: /Characters/ })).toHaveTextContent('2 stale')
    expect(screen.getByRole('link', { name: /Illustrations/ })).toHaveTextContent('1 stale')
    expect(screen.getByRole('link', { name: /Story/ })).not.toHaveTextContent('stale')
  })

  it('tells done, needs attention and not started apart', () => {
    const book = makePayload({
      state: { current: { story: 'r1' } },
      statuses: { references: { a: 'stale' }, illustrations: {} },
    })
    render(Sidebar, { bookId: 'x', step: 'settings', book })
    expect(screen.getByRole('link', { name: /Story/ })).toHaveTextContent('done')
    expect(screen.getByRole('link', { name: /Characters/ })).toHaveTextContent('needs attention')
    expect(screen.getByRole('link', { name: /Pages/ })).toHaveTextContent('not started')
  })
})
