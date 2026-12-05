import { render, screen } from '@testing-library/svelte'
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
})

