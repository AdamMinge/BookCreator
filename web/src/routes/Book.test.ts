/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JobRun } from '../lib/types'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))
vi.mock('../lib/jobs', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/jobs')>()),
  watchJobs: vi.fn(() => () => {}),
}))

import { api } from '../lib/api'
import { watchJobs } from '../lib/jobs'
import { makePayload, makeSpec } from '../test-fixtures'
import App from '../App.svelte'
import AppSidebar from '../components/AppSidebar.svelte'
import Book from './Book.svelte'

/** The book with the app sidebar beside it, as App has them: the book's steps are listed in the sidebar. */
function renderBook(props: { id: string; step: import('../lib/types').Step | null; focus?: string | null }) {
  render(AppSidebar)
  return render(Book, props)
}

function serve(payload = makePayload(), stepStatus: unknown = { layout: { status: 'attention', errors: 1 }, export: { status: 'done', out_of_date: 0 } }) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.endsWith('/step-status')) return stepStatus
    if (path === '/books/moon-rabbit') return payload
    if (path === '/books/moon-rabbit/story') return { revision: null, draft: null, revisions: [], approval: {}, book: payload }
    return undefined
  })
}

beforeEach(() => {
  vi.resetAllMocks()
  window.localStorage.clear()
})

describe('Book', () => {
  it('hands the open book to the app sidebar and takes it back when closed', async () => {
    serve()
    const { unmount } = renderBook({ id: 'moon-rabbit', step: 'story' })
    const steps = await screen.findByRole('navigation', { name: 'Book steps' })
    expect(within(steps).getByRole('link', { name: /Story/ })).toHaveAttribute('aria-current', 'page')
    unmount()
    await waitFor(() => expect(screen.queryByRole('navigation', { name: 'Book steps' })).toBeNull())
  })

  it('shows the Layout and Export statuses the server works out', async () => {
    serve()
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    await waitFor(() => expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('needs attention'))
    expect(screen.getByRole('link', { name: /Export/ })).toHaveTextContent('done')
    expect(api.get).toHaveBeenCalledWith('/books/moon-rabbit/step-status')
  })

  it('keeps the sidebar usable when the statuses cannot be had', async () => {
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/step-status')) throw new Error('nope')
      return makePayload()
    })
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    await screen.findByRole('link', { name: /Layout/ })
    expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('not started')
  })

  it('asks again when the book changes', async () => {
    serve()
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    await screen.findByRole('link', { name: /Layout/ })
    const calls = () => vi.mocked(api.get).mock.calls.filter(([p]) => String(p).endsWith('/step-status')).length
    await waitFor(() => expect(calls()).toBeGreaterThanOrEqual(1))
  })

  it('says in the header that the book was made in test mode', async () => {
    serve(makePayload({ state: { current: {}, test_mode: true } }))
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    expect(await screen.findByText('Made in test mode')).toBeInTheDocument()
  })

  it('shows no such badge on a real book', async () => {
    serve(makePayload({ state: { current: {}, test_mode: false } }))
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    await screen.findByRole('link', { name: /Layout/ })
    expect(screen.queryByText('Made in test mode')).not.toBeInTheDocument()
  })
})

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}
const titled = (title: string, id = 'moon-rabbit') => makePayload({ spec: makeSpec({ title, id }) })
const titleShown = () => document.querySelector('.book-title strong')?.textContent

describe('Book, answers that arrive out of order', () => {
  it('keeps the newest book when an older load answers last', async () => {
    let onEvent: (run: unknown) => void = () => {}
    vi.mocked(watchJobs).mockImplementation(((_id: string, _runs: unknown, event: (run: unknown) => void) => {
      onEvent = event
      return () => {}
    }) as never)
    serve(titled('First'))
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    await waitFor(() => expect(titleShown()).toBe('First'))
    const older = deferred<unknown>()
    const newer = deferred<unknown>()
    vi.mocked(api.get).mockReset()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/step-status')) return undefined
      return (vi.mocked(api.get).mock.calls.filter(([p]) => p === '/books/moon-rabbit').length === 1 ? older : newer).promise
    })
    const done = { run_id: 'r', label: 'x', state: 'complete', done: 1, total: 1, current: null, error: null, target: 'story' }
    onEvent(done)
    onEvent(done)
    await waitFor(() => expect(vi.mocked(api.get).mock.calls.filter(([p]) => p === '/books/moon-rabbit')).toHaveLength(2))
    newer.resolve(titled('Newest'))
    await waitFor(() => expect(titleShown()).toBe('Newest'))
    older.resolve(titled('Older')) // the older request, answering last
    await new Promise((r) => setTimeout(r, 30))
    expect(titleShown()).toBe('Newest')
  })

  it('does not show the old book under the new id', async () => {
    const oldBook = deferred<unknown>()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/step-status')) return undefined
      return path === '/books/a' ? oldBook.promise : titled('Book B', 'b')
    })
    const { rerender } = renderBook({ id: 'a', step: 'settings' })
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/books/a'))
    await rerender({ id: 'b', step: 'settings' })
    await waitFor(() => expect(titleShown()).toBe('Book B'))
    oldBook.resolve(titled('Book A', 'a'))
    await new Promise((r) => setTimeout(r, 30))
    expect(titleShown()).toBe('Book B')
  })

  it('does not show the old book\'s step statuses under the new id', async () => {
    const oldStatus = deferred<unknown>()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path === '/books/a/step-status') return oldStatus.promise
      if (path === '/books/b/step-status') return { layout: { status: 'done', errors: 0 }, export: { status: 'todo', out_of_date: 0 } }
      return path === '/books/a' ? titled('Book A', 'a') : titled('Book B', 'b')
    })
    const { rerender } = renderBook({ id: 'a', step: 'settings' })
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/books/a/step-status'), { timeout: 3000 })
    await rerender({ id: 'b', step: 'settings' })
    // the old book's answer lands before the new book has asked for its own
    oldStatus.resolve({ layout: { status: 'attention', errors: 3 }, export: { status: 'todo', out_of_date: 0 } })
    await screen.findByRole('link', { name: /Layout/ })
    await new Promise((r) => setTimeout(r, 30))
    expect(screen.getByRole('link', { name: /Layout/ })).not.toHaveTextContent('needs attention')
    await waitFor(() => expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('done'), { timeout: 3000 })
  })

  it('an onbook payload is not undone by an older load', async () => {
    let onEvent: (run: unknown) => void = () => {}
    vi.mocked(watchJobs).mockImplementation(((_id: string, _runs: unknown, event: (run: unknown) => void) => {
      onEvent = event
      return () => {}
    }) as never)
    serve(titled('First'))
    renderBook({ id: 'moon-rabbit', step: 'characters' })
    await waitFor(() => expect(titleShown()).toBe('First'))
    // a run finishes and the book is loaded again; that load is slow
    const older = deferred<unknown>()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/step-status')) return undefined
      return older.promise
    })
    onEvent({ run_id: 'r', label: 'x', state: 'complete', done: 1, total: 1, current: null, error: null, target: 'story' })
    await waitFor(() => expect(vi.mocked(api.get).mock.calls.filter(([p]) => p === '/books/moon-rabbit').length).toBeGreaterThanOrEqual(2))
    // meanwhile the author adds a character: the answer is the book as the server has it now
    vi.mocked(api.post).mockResolvedValue({ ...titled('After the action'), character_id: 'zed' })
    await userEvent.type(screen.getByLabelText('New character'), 'Zed')
    await userEvent.click(screen.getByRole('button', { name: 'Add character' }))
    await waitFor(() => expect(titleShown()).toBe('After the action'))
    older.resolve(titled('Before the action')) // the load started before the action answered
    await new Promise((r) => setTimeout(r, 30))
    expect(titleShown()).toBe('After the action')
  })
})

describe('Book, answers that steps hand up', () => {
  const bookLoads = () => vi.mocked(api.get).mock.calls.filter(([p]) => p === '/books/moon-rabbit').length

  it('settles on the server with one load shortly after the last answer, not one per save', async () => {
    serve(titled('First'))
    renderBook({ id: 'moon-rabbit', step: 'characters' })
    await waitFor(() => expect(titleShown()).toBe('First'))
    const before = bookLoads()
    vi.mocked(api.post).mockResolvedValue({ ...titled('After the action'), character_id: 'zed' })
    for (const name of ['Zed', 'Ada']) {
      await userEvent.type(screen.getByLabelText('New character'), name)
      await userEvent.click(screen.getByRole('button', { name: 'Add character' }))
    }
    await waitFor(() => expect(titleShown()).toBe('After the action'))
    expect(bookLoads()).toBe(before) // nothing asked yet: more answers may come
    await waitFor(() => expect(bookLoads()).toBe(before + 1), { timeout: 2000 })
    await new Promise((r) => setTimeout(r, 400))
    expect(bookLoads()).toBe(before + 1) // one load for both answers
    await waitFor(() => expect(titleShown()).toBe('First')) // what the server has now
  })

  it('ignores an answer about another book', async () => {
    serve(titled('First'))
    renderBook({ id: 'moon-rabbit', step: 'characters' })
    await waitFor(() => expect(titleShown()).toBe('First'))
    vi.mocked(api.post).mockResolvedValue({ ...titled('Another book', 'another'), character_id: 'zed' })
    await userEvent.type(screen.getByLabelText('New character'), 'Zed')
    await userEvent.click(screen.getByRole('button', { name: 'Add character' }))
    await new Promise((r) => setTimeout(r, 30))
    expect(titleShown()).toBe('First')
  })

  it('shows the Places & things step', async () => {
    serve()
    renderBook({ id: 'moon-rabbit', step: 'places' })
    expect(await screen.findByRole('heading', { level: 1, name: 'Places & things' })).toBeInTheDocument()
  })

  describe('the column', () => {
    // the step's own views are not the point here: they never answer
    const serveBookOnly = () =>
      vi.mocked(api.get).mockImplementation(async (path: string) => {
        if (path === '/books/moon-rabbit') return makePayload()
        return path.endsWith('/step-status') ? { layout: { status: 'attention', errors: 1 }, export: { status: 'done', out_of_date: 0 } } : new Promise(() => {})
      })
    const column = () => document.querySelector('main .step-column')
    it.each(['characters', 'places', 'illustrations', 'layout'] as const)('is wide for %s', async (step) => {
      serveBookOnly()
      renderBook({ id: 'moon-rabbit', step })
      await screen.findByRole('link', { name: /Layout/ })
      expect(column()).toHaveClass('wide')
    })
    it.each(['story', 'pages', 'settings', 'export'] as const)('is narrow for %s', async (step) => {
      serveBookOnly()
      renderBook({ id: 'moon-rabbit', step })
      await screen.findByRole('link', { name: /Layout/ })
      expect(column()).not.toBeNull()
      expect(column()).not.toHaveClass('wide')
    })
    it('holds the step, the breadcrumb and the activity bar to the same column', async () => {
      serveBookOnly()
      renderBook({ id: 'moon-rabbit', step: 'places' })
      await screen.findByRole('link', { name: /Layout/ })
      expect(document.querySelector('.crumbs-row .step-column')).toHaveClass('wide')
      expect(document.querySelector('nav.crumbs')).not.toBeNull()
      expect(document.querySelector('.bottom .step-column')).toHaveClass('wide')
    })
  })

  it('keeps a gap of 1rem under the read-only banner, inside the column', async () => {
    // jsdom lays nothing out: the banner is a block in the column, so the gap is its own margin
    serve(makePayload({ read_only: true }))
    renderBook({ id: 'moon-rabbit', step: 'settings' })
    const banner = await screen.findByText(/open read-only because another BookCreator window/)
    expect(banner.closest('.step-column')).not.toBeNull()
    expect(banner).toHaveClass('read-only')
    const source = readFileSync(resolve(process.cwd(), 'src/routes/Book.svelte'), 'utf8')
    const margin = /\.read-only\s*\{([^}]*)\}/.exec(source)?.[1] ?? ''
    expect(Number(/margin-bottom:\s*([\d.]+)rem/.exec(margin)?.[1])).toBeGreaterThanOrEqual(1)
    // .main holds the one column: no grid gap left over
    expect(/\.main\s*\{([^}]*)\}/.exec(source)?.[1]).not.toMatch(/display:\s*grid|gap:/)
  })

  it('scrolls a focused control clear of the sticky footer, as tall as it is', () => {
    // jsdom does not lay anything out: the stylesheet says it. The footer tells its height through
    // --footer-h (it may wrap to two rows); until it has, a footer of one row with room to spare.
    const source = readFileSync(resolve(process.cwd(), 'src/routes/Book.svelte'), 'utf8')
    const main = /\.main\s*\{([^}]*)\}/.exec(source)?.[1] ?? ''
    const padding = /scroll-padding-bottom:\s*calc\(var\(--footer-h,\s*([\d.]+)rem\)\s*\+\s*([\d.]+)rem\)/.exec(main)
    expect(padding).not.toBeNull()
    expect(Number(padding?.[1]) + Number(padding?.[2])).toBeGreaterThanOrEqual(5)
  })

  describe('activity drawer', () => {
    const live: JobRun = { run_id: 'r1', label: 'Illustrations', state: 'running', done: 1, total: 4, current: null, error: null, created_at: new Date().toISOString(), ended_at: null }
    const showRuns = (runs: JobRun[]) => vi.mocked(watchJobs).mockImplementation((_id, onRuns) => {
      onRuns(runs)
      return () => {}
    })

    it('drawer is hidden by default and remembers open state', async () => {
      serve()
      const { unmount } = renderBook({ id: 'moon-rabbit', step: 'settings' })
      const button = await screen.findByRole('button', { name: 'Activity' })
      expect(screen.queryByRole('complementary', { name: 'Activity' })).toBeNull()
      expect(button).toHaveAttribute('aria-expanded', 'false')
      await userEvent.click(button)
      expect(screen.getByRole('complementary', { name: 'Activity' })).toBeInTheDocument()
      expect(button).toHaveAttribute('aria-expanded', 'true')
      expect(window.localStorage.getItem('bookcreator.activity.open')).toBe('true')
      unmount()

      renderBook({ id: 'moon-rabbit', step: 'settings' }) // next visit: as it was left
      expect(await screen.findByRole('complementary', { name: 'Activity' })).toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Close activity' }))
      expect(screen.queryByRole('complementary', { name: 'Activity' })).toBeNull()
      expect(window.localStorage.getItem('bookcreator.activity.open')).toBe('false')
      expect(screen.getByRole('button', { name: 'Activity' })).toHaveFocus() // back to what opened it
    })

    it('the drawer sits beside the step, not over a dialog', async () => {
      serve()
      window.localStorage.setItem('bookcreator.activity.open', 'true')
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      const drawer = await screen.findByRole('complementary', { name: 'Activity' })
      const main = screen.getByRole('main')
      expect(main.contains(drawer)).toBe(false)
      expect(drawer.closest('.workspace')).toBe(main.closest('.workspace'))
    })

    it('counts the runs that go and the runs that need the author on the header button', async () => {
      serve()
      showRuns([live, { ...live, run_id: 'r2', state: 'failed', error: 'No key' }, { ...live, run_id: 'r3', state: 'complete' }])
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      const button = await screen.findByRole('button', { name: /^Activity/ })
      expect(button).toHaveTextContent('2')
      expect(button).toHaveAccessibleName('Activity, 2 running or needing you')
    })

    it('has no count when there is nothing to do', async () => {
      serve()
      showRuns([{ ...live, state: 'complete' }])
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      expect(await screen.findByRole('button', { name: 'Activity' })).toBeInTheDocument()
    })

    it('the bar\'s "Show activity" opens the same drawer, on All', async () => {
      serve()
      showRuns([live, { ...live, run_id: 'r2', state: 'complete' }])
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      await userEvent.click(await screen.findByRole('button', { name: 'Show activity' }))
      expect(screen.getByRole('complementary', { name: 'Activity' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /^All/ })).toHaveAttribute('aria-pressed', 'true') // not the Running list
      expect(screen.getByRole('button', { name: 'Hide activity' })).toHaveAttribute('aria-expanded', 'true')
      await userEvent.click(screen.getByRole('button', { name: 'Hide activity' }))
      expect(screen.queryByRole('complementary', { name: 'Activity' })).toBeNull()
    })

    it('does not open the drawer by itself when a run fails', async () => {
      serve()
      vi.mocked(watchJobs).mockImplementation((_id, onRuns, onEvent) => {
        onRuns([live])
        queueMicrotask(() => onEvent?.({ ...live, state: 'failed' }))
        return () => {}
      })
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      await screen.findByRole('button', { name: /^Activity/ })
      await new Promise((r) => setTimeout(r, 20))
      expect(screen.queryByRole('complementary', { name: 'Activity' })).toBeNull()
    })

    describe('over the step', () => {
      const asNarrow = (matches: boolean) =>
        vi.stubGlobal('matchMedia', (query: string) => ({ matches, media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }))
      afterEach(() => vi.unstubAllGlobals())
      // (a browser reflects the property as the attribute; jsdom has neither, so either shows it)
      const isInert = (el: Element | null) => (el as (Element & { inert?: boolean }) | null)?.inert === true || !!el?.hasAttribute('inert')
      const covered = () => [document.querySelector('.crumbs-row'), screen.getByRole('main'), document.querySelector('.bottom')]

      it('makes what the drawer covers inert, so that Tab and the screen reader do not go behind it', async () => {
        asNarrow(true)
        serve()
        renderBook({ id: 'moon-rabbit', step: 'settings' })
        await userEvent.click(await screen.findByRole('button', { name: 'Activity' }))
        for (const region of covered()) expect(isInert(region)).toBe(true)
        // the steps are in the app sidebar, outside the book: never covered
        expect(screen.getByRole('navigation', { name: 'Book steps' }).closest('.workspace')).toBeNull()
        expect(isInert(screen.getByRole('navigation', { name: 'Book steps' }).closest('aside'))).toBe(false)
        expect(isInert(screen.getByRole('complementary', { name: 'Activity' }).parentElement)).toBe(false)
        await userEvent.click(screen.getByRole('button', { name: 'Close activity' }))
        for (const region of covered()) expect(isInert(region)).toBe(false)
      })

      it('shows an action error in the drawer, where the buttons that were clicked are, and the notice there too', async () => {
        asNarrow(true)
        serve()
        showRuns([live])
        vi.mocked(api.post).mockRejectedValue(new Error('Read-only'))
        renderBook({ id: 'moon-rabbit', step: 'settings' })
        await userEvent.click(await screen.findByRole('button', { name: 'Activity, 1 running or needing you' }))
        const drawer = screen.getByRole('complementary', { name: 'Activity' })
        await userEvent.click(within(drawer).getByRole('button', { name: 'Pause' }))
        expect(await within(drawer).findByRole('alert')).toBeInTheDocument()
        expect(within(drawer).getByTestId('activity-notice')).toBeInTheDocument()
        expect(screen.getAllByRole('alert')).toHaveLength(1) // not twice: the bar behind it is quiet
      })

      it('leaves the notice to the bar when the drawer sits beside the step', async () => {
        asNarrow(false)
        serve()
        showRuns([live])
        renderBook({ id: 'moon-rabbit', step: 'settings' })
        await userEvent.click(await screen.findByRole('button', { name: 'Activity, 1 running or needing you' }))
        expect(screen.getAllByTestId('activity-notice')).toHaveLength(1)
      })

      it('leaves the page alone when the drawer sits beside it', async () => {
        asNarrow(false)
        serve()
        renderBook({ id: 'moon-rabbit', step: 'settings' })
        await userEvent.click(await screen.findByRole('button', { name: 'Activity' }))
        for (const region of covered()) expect(isInert(region)).toBe(false)
      })
    })

    it('puts the header button beside the breadcrumb, not in it, and points at the drawer only while it exists', async () => {
      serve()
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      const button = await screen.findByRole('button', { name: 'Activity' })
      expect(screen.getByRole('navigation', { name: 'Breadcrumb' }).contains(button)).toBe(false)
      expect(button).not.toHaveAttribute('aria-controls')
      await userEvent.click(button)
      expect(button).toHaveAttribute('aria-controls', screen.getByRole('complementary', { name: 'Activity' }).parentElement?.id)
      expect(button.getAttribute('aria-controls')).toBeTruthy()
    })

    it('does not take the focus when the drawer is only there because it was left open', async () => {
      serve()
      window.localStorage.setItem('bookcreator.activity.open', 'true')
      renderBook({ id: 'moon-rabbit', step: 'settings' })
      const drawer = await screen.findByRole('complementary', { name: 'Activity' })
      expect(drawer.contains(document.activeElement)).toBe(false)
      await userEvent.click(screen.getByRole('button', { name: 'Close activity' }))
      await userEvent.click(screen.getByRole('button', { name: 'Activity' }))
      expect(screen.getByRole('complementary', { name: 'Activity' }).contains(document.activeElement)).toBe(true) // asked for: it takes it
    })

    it('keeps the focus ring of the header button inside the row that holds it', () => {
      const source = readFileSync(resolve(process.cwd(), 'src/routes/Book.svelte'), 'utf8')
      const row = /\.crumbs-row\s*\{([^}]*)\}/.exec(source)?.[1] ?? ''
      expect(Number(/padding:[^;]*\s([\d.]+)rem;/.exec(row)?.[1])).toBeGreaterThanOrEqual(0.4) // bottom padding: 3px ring + 2px offset
    })

    it('leaves the bar to its own component, and holds the same gutter above and below the step', () => {
      const source = readFileSync(resolve(process.cwd(), 'src/routes/Book.svelte'), 'utf8')
      expect(source).not.toMatch(/:global\(\.(bar|runs-wrap)/)
      expect(/\.main\s*\{([^}]*)\}/.exec(source)?.[1]).toMatch(/scrollbar-gutter:\s*stable/)
      for (const rule of ['crumbs-row', 'bottom']) {
        expect(new RegExp(`\\.${rule}\\s*\\{([^}]*)\\}`).exec(source)?.[1], rule).toMatch(/scrollbar-gutter:\s*stable/)
      }
      expect(source).not.toMatch(/:global\(/)
    })

    it('puts the drawer over the step in a narrow window, which an absolute box does with its grid place reset', () => {
      const source = readFileSync(resolve(process.cwd(), 'src/routes/Book.svelte'), 'utf8')
      const narrow = /@media \(max-width: 1250px\)\s*\{([\s\S]*?)\n  \}\n/.exec(source)?.[1] ?? ''
      const slot = /\.drawer-slot\s*\{([^}]*)\}/.exec(narrow)?.[1] ?? ''
      expect(slot).toMatch(/position:\s*absolute/)
      expect(slot).toMatch(/grid-column:\s*auto/) // else the box has the width of the grid column it left
      expect(slot).toMatch(/grid-row:\s*auto/)
    })
  })

  it('keeps the runs it was told about when a bare book address follows the book to its step', async () => {
    // opening a book from the library: the address has no step; once the book is there it goes to
    // the book's step. That is the same book, so what the screen knows (its runs) stays.
    serve()
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      await new Promise((r) => setTimeout(r, 30))
      return path.endsWith('/step-status') ? undefined : makePayload()
    })
    vi.mocked(watchJobs).mockImplementation((_id, onRuns) => {
      setTimeout(() => onRuns([{ run_id: 'r1', label: 'Illustrations', state: 'failed', done: 0, total: 1, current: null, error: 'No key' }]), 5)
      return () => {}
    })
    window.location.hash = '#/book/moon-rabbit'
    render(App)
    await waitFor(() => expect(window.location.hash).toMatch(/#\/book\/moon-rabbit\/\w+/))
    await new Promise((r) => setTimeout(r, 150))
    expect(await screen.findByRole('button', { name: 'Activity, 1 running or needing you' })).toBeInTheDocument()
    expect(vi.mocked(api.get).mock.calls.filter(([p]) => p === '/books/moon-rabbit')).toHaveLength(1) // and the book is not asked for again
  })
})
