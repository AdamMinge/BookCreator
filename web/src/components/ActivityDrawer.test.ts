import { render, screen, waitFor, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))

import { api, ApiError } from '../lib/api'
import type { JobRun, RunDetails } from '../lib/types'
import ActivityDrawer from './ActivityDrawer.svelte'

// Local times, so that the tests do not depend on the zone they run in.
const at = (h: number, m: number, s = 0) => new Date(2026, 11, 7, h, m, s).toISOString()

const base: JobRun = {
  run_id: 'r1',
  label: 'Illustrations',
  kind: 'images',
  target: 'illustrations',
  state: 'running',
  done: 3,
  total: 12,
  current: 'Page 4',
  error: null,
  requests: 3,
  limit: 40,
  created_at: at(9, 5),
  ended_at: null,
  seq: 1,
}
const finished: JobRun = { ...base, run_id: 'r2', label: 'Designs for Max', state: 'complete', done: 3, total: 3, ended_at: at(9, 9, 10), created_at: at(9, 5) }
const failed: JobRun = { ...base, run_id: 'r3', label: 'Views of Max', state: 'failed', done: 0, total: 3, error: 'The key was refused', ended_at: at(10, 0, 30), created_at: at(10, 0) }
const cancelled: JobRun = { ...base, run_id: 'r4', label: 'Garden looks', state: 'cancelled', done: 1, total: 3, ended_at: at(11, 30), created_at: at(11, 0) }

const detailsOf = (run: JobRun, extra: Partial<RunDetails> = {}): RunDetails => ({
  run: { ...run, created_at: run.created_at ?? '', ended_at: run.ended_at ?? null },
  timeline: [
    { at: at(9, 5), kind: 'started', text: 'Started (12 pictures)' },
    { at: at(9, 6), kind: 'paused', text: 'Paused by you' },
    { at: at(9, 7), kind: 'resumed', text: 'Resumed' },
  ],
  items: [
    { index: 0, label: 'Page 3, version 2', state: 'complete', error: null, open: { step: 'illustrations', id: 'ill-2' } },
    { index: 1, label: 'Cover, version 1', state: 'failed', error: 'The picture was refused', open: null },
    { index: 2, label: 'Face of Max', state: 'unknown', error: 'long text', open: { step: 'characters', id: 'max' } },
    { index: 3, label: 'Page 4, version 1', state: 'pending', error: null, open: null }, // only made or unclear items have one
    { index: 4, label: 'Page 5, version 1', state: 'cancelled', error: null, open: null },
  ],
  ...extra,
})

function serve(map: Record<string, RunDetails | Error>) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    const answer = map[path.split('/').pop() ?? '']
    if (answer instanceof Error) throw answer
    return answer
  })
}

const props = (runs: JobRun[], extra = {}) => ({ bookId: 'moon-rabbit', runs, onaction: vi.fn(), onclose: vi.fn(), ...extra })

beforeEach(() => {
  vi.resetAllMocks()
  window.location.hash = '#/book/moon-rabbit/story'
})
afterEach(() => vi.useRealTimers())

describe('ActivityDrawer', () => {
  it('is a complementary region that does not trap focus', () => {
    render(ActivityDrawer, props([base]))
    const region = screen.getByRole('complementary', { name: 'Activity' })
    expect(region).not.toHaveAttribute('aria-modal')
    expect(region).not.toHaveAttribute('role', 'dialog')
    expect(within(region).getByRole('button', { name: 'Close activity' })).toBeInTheDocument()
  })

  it('filters Running, Needs you, Finished, All with counts', async () => {
    const unclear: JobRun = { ...finished, run_id: 'r5', label: 'Unclear', state: 'unknown', unknown: 1 }
    render(ActivityDrawer, props([finished, failed, base, cancelled, unclear]))
    const names = screen.getAllByRole('button', { pressed: undefined }).map((b) => b.textContent?.trim())
    expect(names).toContain('Running (1)')
    const filter = (name: string) => screen.getByRole('button', { name })
    expect(filter('Running (1)')).toHaveAttribute('aria-pressed', 'true') // something is going: start there
    expect(filter('Needs you (2)')).toBeInTheDocument()
    expect(filter('Finished (2)')).toBeInTheDocument()
    expect(filter('All (5)')).toBeInTheDocument()
    const list = () => within(screen.getByRole('list', { name: 'Runs' }))
    expect(list().getAllByRole('listitem')).toHaveLength(1)
    expect(list().getByText('Illustrations')).toBeInTheDocument()

    await userEvent.click(filter('Needs you (2)'))
    expect(list().getAllByRole('listitem')).toHaveLength(2)
    expect(list().getByText('Views of Max')).toBeInTheDocument()
    expect(list().getByText('Unclear')).toBeInTheDocument()
    await userEvent.click(filter('Finished (2)'))
    expect(list().getByText('Designs for Max')).toBeInTheDocument()
    expect(list().getByText('Garden looks')).toBeInTheDocument()
    await userEvent.click(filter('All (5)'))
    expect(list().getAllByRole('listitem')).toHaveLength(5)
  })

  it('starts on what needs the author when nothing is running, and on All when nothing does', () => {
    const { unmount } = render(ActivityDrawer, props([finished, failed]))
    expect(screen.getByRole('button', { name: 'Needs you (1)' })).toHaveAttribute('aria-pressed', 'true')
    unmount()
    render(ActivityDrawer, props([finished]))
    expect(screen.getByRole('button', { name: 'All (1)' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('says so when a filter has nothing in it', async () => {
    render(ActivityDrawer, props([finished]))
    await userEvent.click(screen.getByRole('button', { name: 'Running (0)' }))
    expect(screen.getByText('Nothing is running.')).toBeInTheDocument()
  })

  it('a row shows start time, duration and progress', () => {
    render(ActivityDrawer, props([finished, base], { initialFilter: 'all' }))
    const row = screen.getByRole('button', { name: /Designs for Max/ }).closest('li') as HTMLElement
    expect(within(row).getByText('09:05')).toBeInTheDocument()
    expect(within(row).getByText('4 min')).toBeInTheDocument()
    expect(within(row).getByText('3 of 3')).toBeInTheDocument()
    expect(within(row).getByText('Finished')).toBeInTheDocument()
  })

  it('shows the row actions for what can be done, and no more', async () => {
    const onaction = vi.fn()
    render(ActivityDrawer, props([base, { ...failed, unknown: 0 }, { ...finished, run_id: 'p', state: 'paused', label: 'Paused one' }], { onaction, initialFilter: 'all' }))
    const row = (name: RegExp) => within(screen.getByRole('button', { name }).closest('li') as HTMLElement)
    await userEvent.click(row(/Illustrations/).getByRole('button', { name: 'Pause' }))
    expect(onaction).toHaveBeenCalledWith('pause', 'r1')
    await userEvent.click(row(/Illustrations/).getByRole('button', { name: 'Cancel' }))
    expect(onaction).toHaveBeenCalledWith('cancel', 'r1')
    await userEvent.click(row(/Paused one/).getByRole('button', { name: 'Resume' }))
    expect(onaction).toHaveBeenCalledWith('resume', 'p')
    expect(row(/Views of Max/).queryByRole('button', { name: /Pause|Cancel|Resume/ })).toBeNull()
  })

  it('ticks the duration of a live run once a second while it is open, and stops when it closes', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    vi.setSystemTime(new Date(2026, 11, 7, 9, 5, 40))
    const { unmount } = render(ActivityDrawer, props([base]))
    expect(screen.getByText('40 s')).toBeInTheDocument()
    await vi.advanceTimersByTimeAsync(1000)
    expect(screen.getByText('41 s')).toBeInTheDocument()
    unmount()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('does not tick when nothing is live', () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] })
    render(ActivityDrawer, props([finished]))
    expect(vi.getTimerCount()).toBe(0)
  })

  describe('details', () => {
    it('opening a row shows its timeline and items', async () => {
      serve({ r1: detailsOf(base) })
      render(ActivityDrawer, props([base]))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      const timeline = await screen.findByRole('list', { name: 'Timeline' })
      const entries = within(timeline).getAllByRole('listitem').map((li) => li.textContent?.replace(/\s+/g, ' ').trim())
      expect(entries).toEqual(['09:05 Started (12 pictures)', '09:06 Paused by you', '09:07 Resumed'])
      const items = within(screen.getByRole('list', { name: 'Items' }))
      expect(items.getByText('Page 3, version 2')).toBeInTheDocument()
      const li = (label: string) => within(items.getByText(label).closest('li') as HTMLElement)
      expect(li('Page 3, version 2').getByText('Made')).toBeInTheDocument()
      expect(li('Cover, version 1').getByText(/Failed/)).toBeInTheDocument()
      expect(li('Cover, version 1').getByText('The picture was refused')).toBeInTheDocument()
      expect(li('Face of Max').getByText('May or may not have been made')).toBeInTheDocument()
      expect(li('Page 4, version 1').getByText('Waiting')).toBeInTheDocument()
      expect(li('Page 5, version 1').getByText('Cancelled')).toBeInTheDocument()
      expect(screen.getByText(/3 of 40 requests/)).toBeInTheDocument()
      expect(api.get).toHaveBeenCalledWith('/books/moon-rabbit/jobs/r1')
    })

    it('shows the check phases of a run in its timeline', async () => {
      serve({
        r1: detailsOf(base, {
          timeline: [
            { at: at(9, 5), kind: 'started', text: 'Started (3 pictures)' },
            { at: at(9, 5), kind: 'phase', phase: 'making', try: 1, text: 'Making 3 pictures' },
            { at: at(9, 6), kind: 'phase', phase: 'checking', try: 1, text: 'Checking 3 pictures' },
            { at: at(9, 7), kind: 'phase', phase: 'remaking', try: 2, text: 'Remaking 1, try 2 of 3' },
          ],
        }),
      })
      render(ActivityDrawer, props([base]))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      const timeline = await screen.findByRole('list', { name: 'Timeline' })
      const entries = within(timeline).getAllByRole('listitem').map((li) => li.textContent?.replace(/\s+/g, ' ').trim())
      expect(entries).toEqual([
        '09:05 Started (3 pictures)',
        '09:05 Making 3 pictures',
        '09:06 Checking 3 pictures',
        '09:07 Remaking 1, try 2 of 3',
      ])
    })

    it('shows no times and does not fail for a run without them', async () => {
      const old: JobRun = { ...finished, created_at: undefined, ended_at: null }
      serve({ r2: detailsOf(old, { timeline: [{ at: null, kind: 'started', text: 'Started (3 pictures)' }, { at: null, kind: 'finished', text: 'Finished' }] }) })
      render(ActivityDrawer, props([old]))
      await userEvent.click(screen.getByRole('button', { name: /Designs for Max/ }))
      const timeline = await screen.findByRole('list', { name: 'Timeline' })
      expect(within(timeline).getAllByRole('listitem').map((li) => li.textContent?.trim())).toEqual(['Started (3 pictures)', 'Finished'])
      expect(screen.queryByText(/\d\d:\d\d/)).toBeNull()
    })

    it("an item's Open goes to the picture", async () => {
      serve({ r1: detailsOf(base) })
      render(ActivityDrawer, props([base]))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      const open = await screen.findByRole('link', { name: 'Open Page 3, version 2' })
      expect(open).toHaveAttribute('href', '#/book/moon-rabbit/illustrations?focus=illustration%2Fill-2')
      await userEvent.click(open)
      expect(window.location.hash).toBe('#/book/moon-rabbit/illustrations?focus=illustration%2Fill-2')
      expect(screen.getByRole('link', { name: 'Open Face of Max' })).toHaveAttribute('href', '#/book/moon-rabbit/characters?focus=character%2Fmax')
      expect(screen.queryByRole('link', { name: /Open Page 4/ })).toBeNull()
    })

    it('asks the picture to open again when it is the one the address already names', async () => {
      serve({ r1: detailsOf(base) })
      window.location.hash = '#/book/moon-rabbit/illustrations?focus=illustration%2Fill-2'
      render(ActivityDrawer, props([base]))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      const seen: string[] = []
      const watch = () => seen.push(window.location.hash)
      window.addEventListener('hashchange', watch)
      await userEvent.click(await screen.findByRole('link', { name: 'Open Page 3, version 2' }))
      await waitFor(() => expect(seen.at(-1)).toBe('#/book/moon-rabbit/illustrations?focus=illustration%2Fill-2'))
      expect(seen).toContain('#/book/moon-rabbit/illustrations') // the step was left for a moment: it takes the focus anew
      window.removeEventListener('hashchange', watch)
    })

    it('details update in place when the run ends', async () => {
      serve({ r1: detailsOf(base) })
      const { rerender } = render(ActivityDrawer, props([base]))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      await screen.findByRole('list', { name: 'Timeline' })
      const back = screen.getByRole('button', { name: /All runs/ })
      expect(screen.getByText('Running', { selector: '.state *, .state' })).toBeInTheDocument()

      const done: JobRun = { ...base, state: 'complete', done: 12, ended_at: at(9, 20), seq: 9 }
      serve({
        r1: detailsOf(done, {
          timeline: [...detailsOf(base).timeline, { at: at(9, 20), kind: 'finished', text: 'Finished' }],
          items: detailsOf(base).items.map((i) => ({ ...i, state: 'complete' as const, error: null })),
        }),
      })
      await rerender(props([done]))
      await screen.findByText('Finished', { selector: 'li *, li' })
      const timeline = screen.getByRole('list', { name: 'Timeline' })
      expect(within(timeline).getByText('09:20')).toBeInTheDocument()
      expect(within(screen.getByRole('list', { name: 'Items' })).getAllByText('Made')).toHaveLength(5)
      expect(screen.getByText('Finished', { selector: '.state *, .state' })).toBeInTheDocument()
      expect(screen.getByText('15 min')).toBeInTheDocument() // 09:05 to 09:20
      expect(screen.getByRole('button', { name: /All runs/ })).toBe(back) // the same view, not a new one
    })

    it('going back finds the run again when it ended under another filter, and Esc then closes the drawer', async () => {
      const opener = document.createElement('button')
      opener.textContent = 'Activity'
      document.body.append(opener)
      opener.focus()
      serve({ r1: detailsOf(base) })
      const onclose = vi.fn(() => unmount())
      const { unmount, rerender } = render(ActivityDrawer, props([base], { onclose }))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ })) // opened on Running
      await screen.findByRole('list', { name: 'Timeline' })
      const done: JobRun = { ...base, state: 'complete', done: 12, ended_at: at(9, 20), seq: 9 }
      serve({ r1: detailsOf(done) })
      await rerender(props([done], { onclose }))
      await screen.findByText('15 min')
      await userEvent.keyboard('{Escape}')
      expect(screen.getByRole('list', { name: 'Runs' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /Illustrations/ })).toHaveFocus() // the list moved to Finished with it
      expect(screen.getByRole('button', { name: /^Finished \(/ })).toHaveAttribute('aria-pressed', 'true')
      await userEvent.keyboard('{Escape}')
      expect(onclose).toHaveBeenCalledTimes(1)
      expect(opener).toHaveFocus()
      opener.remove()
    })

    it('keeps the keys in the drawer even when the run is in no list at all', async () => {
      serve({ r1: detailsOf(base) })
      const onclose = vi.fn()
      const { rerender } = render(ActivityDrawer, props([base], { onclose }))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      await screen.findByRole('list', { name: 'Timeline' })
      await rerender(props([], { onclose })) // it is gone from the book's list
      await userEvent.keyboard('{Escape}')
      expect(screen.getByRole('complementary', { name: 'Activity' }).contains(document.activeElement)).toBe(true)
      await userEvent.keyboard('{Escape}')
      expect(onclose).toHaveBeenCalledTimes(1)
    })

    it('says plainly when the run is gone', async () => {
      serve({ r1: new ApiError(404, 'No run r1 in this book.', { code: 'not_found' }) })
      render(ActivityDrawer, props([base]))
      await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
      expect(await screen.findByText(/no longer available/)).toBeInTheDocument()
    })

    it('Esc closes the details, then the drawer', async () => {
      serve({ r1: detailsOf(base) })
      const onclose = vi.fn()
      render(ActivityDrawer, props([base], { onclose }))
      const row = screen.getByRole('button', { name: /Illustrations/ })
      await userEvent.click(row)
      await screen.findByRole('list', { name: 'Timeline' })
      await userEvent.keyboard('{Escape}')
      expect(screen.queryByRole('list', { name: 'Timeline' })).toBeNull()
      expect(onclose).not.toHaveBeenCalled()
      expect(screen.getByRole('list', { name: 'Runs' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: /Illustrations/ })).toHaveFocus() // back where it was
      await userEvent.keyboard('{Escape}')
      expect(onclose).toHaveBeenCalledTimes(1)
    })
  })

  it('leaves the focus where it is when it only reappears because it was left open', () => {
    const page = document.createElement('button')
    document.body.append(page)
    page.focus()
    render(ActivityDrawer, props([base], { takeFocus: false }))
    expect(page).toHaveFocus()
    page.remove()
  })

  it('focus moves into the drawer on open and back on close', async () => {
    const opener = document.createElement('button')
    opener.textContent = 'Activity'
    document.body.append(opener)
    opener.focus()
    const onclose = vi.fn(() => unmount())
    const { unmount } = render(ActivityDrawer, props([base], { onclose }))
    const region = screen.getByRole('complementary', { name: 'Activity' })
    expect(region.contains(document.activeElement)).toBe(true)
    await userEvent.tab() // nothing holds it: Tab walks on through the drawer and out of it
    await userEvent.keyboard('{Escape}')
    expect(onclose).toHaveBeenCalled()
    expect(opener).toHaveFocus()
    opener.remove()
  })
})

describe('ActivityDrawer, what the bar used to share', () => {
  const unclear: JobRun = { ...finished, run_id: 'u1', label: 'Looks for Max', unknown: 2 }
  const NOTE = '2 may or may not have been made. Trying again may make some of them twice.'

  it('says under a run row, and in its details, that trying again may make some of them twice', async () => {
    serve({ u1: detailsOf(unclear) })
    render(ActivityDrawer, props([unclear], { initialFilter: 'all' }))
    const row = screen.getByRole('button', { name: /Looks for Max/ }).closest('li') as HTMLElement
    expect(within(row).getByText(NOTE)).toBeVisible()
    expect(within(row).getByRole('button', { name: 'Try again' })).toHaveAccessibleDescription(NOTE)
    await userEvent.click(screen.getByRole('button', { name: /Looks for Max/ }))
    await screen.findByRole('heading', { name: 'History' })
    expect(screen.getByText(NOTE)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Try again' })).toHaveAccessibleDescription(NOTE)
  })

  it('says no such thing for a run with nothing unclear', () => {
    render(ActivityDrawer, props([finished], { initialFilter: 'all' }))
    expect(screen.queryByText(/make some of them twice/)).toBeNull()
  })

  it('names a run with unclear items as the bar does', () => {
    render(ActivityDrawer, props([{ ...cancelled, unknown: 1 }], { initialFilter: 'all' }))
    expect(screen.getByText(/Needs your review/)).toBeInTheDocument()
  })

  it('shows an action error at the top, as an alert, next to the buttons that were clicked', () => {
    render(ActivityDrawer, props([base], { error: 'Could not pause' }))
    const alert = screen.getByRole('alert')
    expect(alert).toHaveTextContent('Could not pause')
    const drawer = screen.getByRole('complementary', { name: 'Activity' })
    expect(drawer.contains(alert)).toBe(true)
    expect(screen.getByRole('heading', { name: 'Activity' }).compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByRole('group', { name: 'Show runs' }).compareDocumentPosition(alert) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy()
  })

  it('has no alert when nothing went wrong', () => {
    render(ActivityDrawer, props([base]))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('over the step (the bar is behind it and inert) it carries the end-of-run notice, as a polite live region', async () => {
    const { rerender } = render(ActivityDrawer, props([base], { overlay: true, notice: null }))
    const region = screen.getByTestId('activity-notice')
    expect(region).toHaveAttribute('aria-live', 'polite')
    expect(region).toBeEmptyDOMElement()
    await rerender(props([base], { overlay: true, notice: 'Illustrations finished' }))
    expect(region).toHaveTextContent('Illustrations finished')
  })

  it('beside the step it leaves the notice to the bar, so that it is announced once', () => {
    render(ActivityDrawer, props([base], { overlay: false, notice: 'Illustrations finished' }))
    expect(screen.queryByTestId('activity-notice')).toBeNull()
  })

  it('closes on an item\'s Open when it covers the step, and not when it is beside it', async () => {
    serve({ r1: detailsOf(base) })
    const onclose = vi.fn()
    const { unmount } = render(ActivityDrawer, props([base], { overlay: true, onclose, initialFilter: 'all' }))
    await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
    await userEvent.click(await screen.findByRole('link', { name: 'Open Page 3, version 2' }))
    expect(onclose).toHaveBeenCalledTimes(1)
    unmount()
    const beside = vi.fn()
    render(ActivityDrawer, props([base], { overlay: false, onclose: beside, initialFilter: 'all' }))
    await userEvent.click(screen.getByRole('button', { name: /Illustrations/ }))
    await userEvent.click(await screen.findByRole('link', { name: 'Open Page 3, version 2' }))
    expect(beside).not.toHaveBeenCalled()
  })

  it('does not ask the window about its width itself: the book says whether it covers the step', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/ActivityDrawer.svelte'), 'utf8')
    expect(source).not.toMatch(/matchMedia|OVERLAY_QUERY/)
  })

  it('outlines its run rows so that they can be seen (3:1), not in the faint line colour', () => {
    const source = readFileSync(resolve(process.cwd(), 'src/components/ActivityDrawer.svelte'), 'utf8')
    expect(/\.row\s*{[^}]*border:[^;]*var\(--input-border\)/.test(source)).toBe(true)
  })
})
