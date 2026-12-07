import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { render, screen, within } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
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
    render(ActivityPanel, {
      open: true, // two runs: each has its row in the open panel
      runs: [
        { ...run, run_id: 'p', state: 'paused', error: 'Interrupted when BookCreator closed.' },
        { ...run, run_id: 'u', label: 'Designs', state: 'unknown', unknown: 1, error: 'Check them.' },
      ],
      onaction,
    })
    await userEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(onaction).toHaveBeenCalledWith('resume', 'p')
    await userEvent.click(screen.getByRole('button', { name: /Try again/ }))
    expect(onaction).toHaveBeenCalledWith('retry-unknown', 'u')
    expect(screen.getByText(/may be charged again/)).toBeInTheDocument()
  })

  it('shows one line while running and hides finished runs until asked', async () => {
    const old: JobRun = { ...run, run_id: 'old', label: 'Designs for Max', state: 'complete', done: 3, total: 3, current: null }
    const { rerender } = render(ActivityPanel, { runs: [old, run], onaction: vi.fn() })
    // one line: what runs now, how far it is, read aloud politely as it moves on
    const line = screen.getByText('3 of 12 done').closest('[aria-live]')
    expect(line).toHaveAttribute('aria-live', 'polite')
    expect(line).toHaveTextContent('Illustrations')
    expect(screen.queryByRole('list', { name: 'Runs' })).not.toBeInTheDocument()
    expect(screen.queryByText('Designs for Max')).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: /Show all activity/ }))
    const list = screen.getByRole('list', { name: 'Runs' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(1) // the finished run waits behind its toggle
    expect(within(list).getByText('Illustrations')).toBeInTheDocument()
    const finished = screen.getByRole('button', { name: '1 finished' })
    expect(finished).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(finished)
    expect(screen.getByText('Designs for Max')).toBeInTheDocument()
    await userEvent.click(finished)
    expect(screen.queryByText('Designs for Max')).not.toBeInTheDocument()

    // a run that finishes while the author watches stays in view, as finished
    await rerender({ runs: [old, { ...run, state: 'complete', done: 12 }], onaction: vi.fn() })
    expect(within(screen.getByRole('list', { name: 'Runs' })).getByText('Illustrations')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '1 finished' })).toBeInTheDocument()
  })

  it('keeps the open panel to a third of the window and its rows in fixed columns', async () => {
    render(ActivityPanel, { runs: [run], onaction: vi.fn(), open: true })
    const list = screen.getByRole('list', { name: 'Runs' })
    expect(list.classList.contains('runs')).toBe(true)
    const css = readFileSync(resolve(process.cwd(), 'src/components/ActivityPanel.svelte'), 'utf8')
    expect(css).toMatch(/\.runs\s*{[^}]*max-height:\s*30vh/)
    expect(css).toMatch(/\.runs\s*{[^}]*overflow-y:\s*auto/)
    expect(css).toMatch(/\.row\s*{[^}]*grid-template-columns/)
  })
})
