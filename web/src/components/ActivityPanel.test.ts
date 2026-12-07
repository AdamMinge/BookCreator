import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { render, screen } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { JobRun } from '../lib/types'
import ActivityPanel from './ActivityPanel.svelte'

const run: JobRun = { run_id: 'r1', label: 'Illustrations', state: 'running', done: 3, total: 12, current: 'Page 4', error: null }

describe('ActivityPanel', () => {
  it('says so when nothing is running', () => {
    render(ActivityPanel, { runs: [], onaction: vi.fn() })
    expect(screen.getByText('Nothing is running.')).toBeInTheDocument()
  })

  it('shows honest progress and offers Pause and Cancel', async () => {
    const onaction = vi.fn()
    render(ActivityPanel, { runs: [run], onaction })
    expect(screen.getByText('Illustrations')).toBeInTheDocument()
    expect(screen.getByText('3 of 12 done')).toBeInTheDocument()
    expect(screen.getByText('Page 4')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Pause' }))
    expect(onaction).toHaveBeenCalledWith('pause', 'r1')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onaction).toHaveBeenCalledWith('cancel', 'r1')
  })

  it('shows an error in plain words', () => {
    render(ActivityPanel, { runs: [{ ...run, state: 'failed', error: 'The key was refused' }], onaction: vi.fn() })
    expect(screen.getByText('The key was refused')).toBeInTheDocument()
  })

  it('offers Resume for interrupted work and a retry for unclear results', async () => {
    const onaction = vi.fn()
    const { unmount } = render(ActivityPanel, {
      runs: [{ ...run, run_id: 'p', state: 'paused', error: 'Interrupted when BookCreator closed.' }],
      onaction,
    })
    await userEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(onaction).toHaveBeenCalledWith('resume', 'p')
    unmount()
    render(ActivityPanel, { runs: [{ ...run, run_id: 'u', label: 'Designs', state: 'unknown', unknown: 1, error: 'Check them.' }], onaction })
    await userEvent.click(screen.getByRole('button', { name: /Try again/ }))
    expect(onaction).toHaveBeenCalledWith('retry-unknown', 'u')
  })

  it('shows one line about what runs now, read aloud politely as it moves on', () => {
    const old: JobRun = { ...run, run_id: 'old', label: 'Designs for Max', state: 'complete', done: 3, total: 3, current: null }
    render(ActivityPanel, { runs: [old, run], onaction: vi.fn() })
    const line = screen.getByText('3 of 12 done').closest('[aria-live]')
    expect(line).toHaveAttribute('aria-live', 'polite')
    expect(line).toHaveTextContent('Illustrations')
    expect(screen.queryByText('Designs for Max')).not.toBeInTheDocument() // finished long ago: the drawer has it
  })

  it('shows what is left to do when a run has failed, until the author deals with it', () => {
    render(ActivityPanel, { runs: [{ ...run, state: 'failed', error: 'No key' }], onaction: vi.fn() })
    expect(screen.getByText('Illustrations')).toBeInTheDocument()
    expect(screen.getByText('Failed')).toBeInTheDocument()
  })

  it('names the drawer button for what it will do, and says whether the drawer is open', () => {
    const { unmount } = render(ActivityPanel, { runs: [], onaction: vi.fn(), open: false })
    expect(screen.getByRole('button', { name: 'Show all activity' })).toHaveAttribute('aria-expanded', 'false')
    unmount()
    render(ActivityPanel, { runs: [], onaction: vi.fn(), open: true })
    expect(screen.getByRole('button', { name: 'Hide activity' })).toHaveAttribute('aria-expanded', 'true')
  })

  it('leaves its sides to the column that holds it', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/components/ActivityPanel.svelte'), 'utf8')
    expect(/\.bar\s*{[^}]*padding-inline/.test(css)).toBe(false)
    expect(/\.alert\s*{[^}]*padding-inline/.test(css)).toBe(false)
  })
})

describe('ActivityPanel notice and drawer button', () => {
  afterEach(() => vi.useRealTimers())

  it('a run ending shows a polite notice in the bar, for a few seconds', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const { rerender } = render(ActivityPanel, { runs: [run], onaction: vi.fn() })
    const region = screen.getByTestId('activity-notice')
    expect(region).toHaveAttribute('aria-live', 'polite')
    expect(region).toBeEmptyDOMElement()
    await rerender({ runs: [{ ...run, state: 'complete', done: 12 }], onaction: vi.fn() })
    expect(region).toHaveTextContent('Illustrations finished')
    await vi.advanceTimersByTimeAsync(5500)
    expect(region).toHaveTextContent('Illustrations finished')
    await vi.advanceTimersByTimeAsync(1000)
    expect(region).toBeEmptyDOMElement()
  })

  it('shows the notice in place of the line about what runs, so that the two never run together', async () => {
    const other: JobRun = { ...run, run_id: 'next', label: 'Designs for Max', done: 1, total: 3 }
    const { rerender } = render(ActivityPanel, { runs: [run], onaction: vi.fn() })
    await rerender({ runs: [{ ...run, state: 'complete', done: 12 }, other], onaction: vi.fn() })
    expect(screen.getByTestId('activity-notice')).toHaveTextContent('Illustrations finished')
    expect(screen.queryByText('Designs for Max')).not.toBeInTheDocument() // for the moment of the notice
    expect(screen.queryByText('1 of 3 done')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument() // what can be done stays
  })

  it('gives every part of the line room to end in an ellipsis, and drops the error when it would be a stump', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/components/ActivityPanel.svelte'), 'utf8')
    expect(css).toMatch(/\.current\s*{[^}]*text-overflow:\s*ellipsis/)
    expect(css).toMatch(/container-type:\s*inline-size/)
    expect(css).toMatch(/@container[^{]*\(max-width:[^)]*\)\s*{[^}]*\.current[^}]*display:\s*none/)
  })

  it('ends the last button\'s text at the column edge, not its invisible padding', () => {
    const css = readFileSync(resolve(process.cwd(), 'src/components/ActivityPanel.svelte'), 'utf8')
    expect(css).toMatch(/\.toggle\s*{[^}]*margin-inline-end:\s*calc\(-0\.6rem - 1px\)/)
  })

  it('says cancelled and failed in plain words, and says nothing for a run that was never seen going', async () => {
    const { rerender } = render(ActivityPanel, { runs: [{ ...run, state: 'complete', run_id: 'old' }], onaction: vi.fn() })
    expect(screen.getByTestId('activity-notice')).toBeEmptyDOMElement()
    await rerender({ runs: [{ ...run, state: 'complete', run_id: 'old' }, run], onaction: vi.fn() })
    await rerender({ runs: [{ ...run, state: 'complete', run_id: 'old' }, { ...run, state: 'cancelled' }], onaction: vi.fn() })
    expect(screen.getByTestId('activity-notice')).toHaveTextContent('Illustrations cancelled')
    await rerender({ runs: [run], onaction: vi.fn() })
    await rerender({ runs: [{ ...run, state: 'failed', error: 'No key' }], onaction: vi.fn() })
    expect(screen.getByTestId('activity-notice')).toHaveTextContent('Illustrations failed')
  })

  it('"Show all activity" asks for the drawer', async () => {
    const ontoggle = vi.fn()
    render(ActivityPanel, { runs: [], onaction: vi.fn(), ontoggle })
    await userEvent.click(screen.getByRole('button', { name: 'Show all activity' }))
    expect(ontoggle).toHaveBeenCalled()
  })

  it('has no list of its own: the drawer has it', () => {
    render(ActivityPanel, { runs: [run], onaction: vi.fn() })
    expect(screen.queryByRole('list', { name: 'Runs' })).not.toBeInTheDocument()
  })
})
