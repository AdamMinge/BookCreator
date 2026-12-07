/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { render, screen } from '@testing-library/svelte'
import { describe, expect, it } from 'vitest'
import { makePayload } from '../test-fixtures'
import Sidebar from './Sidebar.svelte'

describe('Sidebar', () => {
  it('lists every step as a link and marks the current one', () => {
    render(Sidebar, { bookId: 'moon-rabbit', step: 'story', book: makePayload() })
    const steps = ['Book settings', 'Characters', 'Places & things', 'Story', 'Pages', 'Illustrations', 'Layout', 'Export']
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
      state: { current: { story: 'r1' }, step_approvals: { story: 'r1' } },
      statuses: { references: { a: 'stale' }, illustrations: {} },
    })
    render(Sidebar, { bookId: 'x', step: 'settings', book })
    expect(screen.getByRole('link', { name: /Story/ })).toHaveTextContent('done')
    expect(screen.getByRole('link', { name: /Characters/ })).toHaveTextContent('needs attention')
    expect(screen.getByRole('link', { name: /Pages/ })).toHaveTextContent('not started')
  })

  it('gives Layout and Export their own statuses once the server has them', () => {
    const book = makePayload({ state: { current: { story: 'r1', plan: 'p1' } } })
    render(Sidebar, {
      bookId: 'x',
      step: 'settings',
      book,
      stepStatus: { layout: { status: 'attention', errors: 2 }, export: { status: 'done', out_of_date: 0 } },
    })
    expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('needs attention')
    expect(screen.getByRole('link', { name: /Export/ })).toHaveTextContent('done')
  })

  it('counts out-of-date exports as stale, and reads not started before the server answers', () => {
    const book = makePayload()
    const { unmount } = render(Sidebar, { bookId: 'x', step: 'settings', book })
    expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('not started')
    expect(screen.getByRole('link', { name: /Export/ })).toHaveTextContent('not started')
    unmount()
    render(Sidebar, {
      bookId: 'x',
      step: 'settings',
      book,
      stepStatus: { layout: { status: 'todo', errors: 0 }, export: { status: 'attention', out_of_date: 2 } },
    })
    expect(screen.getByRole('link', { name: /Export/ })).toHaveTextContent('needs attention')
    expect(screen.getByRole('link', { name: /Export/ })).toHaveTextContent('2 stale')
  })

  it('says draft, not approved, for a story that has a draft but no approval', () => {
    const book = makePayload({ state: { current: { story: 'r1', plan: 'p1' }, step_approvals: { plan: 'p1' } } })
    render(Sidebar, { bookId: 'x', step: 'settings', book })
    expect(screen.getByRole('link', { name: /Story/ })).toHaveTextContent('draft, not approved')
    expect(screen.getByRole('link', { name: /Pages/ })).toHaveTextContent('done')
  })

  it('shows the step number with a done badge', () => {
    const book = makePayload({ state: { current: { story: 'r1' }, step_approvals: { story: 'r1' } } })
    render(Sidebar, { bookId: 'x', step: 'settings', book })
    const story = screen.getByRole('link', { name: /Story/ })
    expect(story.querySelector('.icon')).toHaveTextContent('4') // the number stays, it is not replaced by a tick
    expect(story.querySelector('.tick')).not.toBeNull()
    const pages = screen.getByRole('link', { name: /Pages/ })
    expect(pages.querySelector('.icon')).toHaveTextContent('5')
    expect(pages.querySelector('.tick')).toBeNull()
  })

  it('marks a draft step so that it can be drawn as a half ring', () => {
    const book = makePayload({ state: { current: { story: 'r1' } } })
    render(Sidebar, { bookId: 'x', step: 'settings', book })
    expect(screen.getByRole('link', { name: /Story/ }).querySelector('.icon')).toHaveClass('draft')
  })

  it('labels stay visible at 1024px', () => {
    render(Sidebar, { bookId: 'x', step: 'settings', book: makePayload() })
    for (const label of document.querySelectorAll('.sidebar .label')) {
      expect(label).not.toHaveClass('visually-hidden')
      expect(label).toBeVisible()
    }
    const source = readFileSync(resolve(process.cwd(), 'src/components/Sidebar.svelte'), 'utf8')
    // jsdom has no media queries, so the stylesheet is read: no rule may hide the labels in a width band
    const media = [...source.matchAll(/@media[^{]*\{([\s\S]*?)\n  \}/g)].map((m) => m[0])
    for (const block of media) {
      const hidesLabel = /\.label\s*\{[^}]*(clip-path|display:\s*none|visibility:\s*hidden)/.test(block)
      const width = /max-width:\s*(\d+)px/.exec(block)?.[1]
      if (hidesLabel) expect(Number(width)).toBeLessThan(1024)
    }
  })
})
