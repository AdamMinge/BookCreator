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
    expect(onaction).toHaveBeenCalledWith('pause')
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onaction).toHaveBeenCalledWith('cancel')
  })

  it('shows an error in plain words', () => {
    render(ActivityPanel, { runs: [{ ...run, state: 'failed', error: 'The key was refused' }], onaction: vi.fn() })
    expect(screen.getByText('The key was refused')).toBeInTheDocument()
  })
})
