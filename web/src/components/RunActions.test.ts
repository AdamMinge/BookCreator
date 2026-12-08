import { render, screen } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { JobRun } from '../lib/types'
import RunActions from './RunActions.svelte'

const run: JobRun = { run_id: 'r1', label: 'Illustrations', state: 'running', done: 3, total: 12, current: null, error: null }
const unclear: JobRun = { ...run, state: 'complete', unknown: 2 }
const NOTE = '2 may or may not have been made. Trying again may make some of them twice.'

describe('RunActions', () => {
  it('offers Pause and Cancel for a run that goes, Resume for one that is paused', async () => {
    const onaction = vi.fn()
    const { unmount } = render(RunActions, { run, onaction })
    await userEvent.click(screen.getByRole('button', { name: 'Pause' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onaction.mock.calls).toEqual([['pause', 'r1'], ['cancel', 'r1']])
    unmount()
    render(RunActions, { run: { ...run, state: 'paused' }, onaction })
    await userEvent.click(screen.getByRole('button', { name: 'Resume' }))
    expect(onaction).toHaveBeenLastCalledWith('resume', 'r1')
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull()
  })

  it('offers nothing for a run that is over and has nothing unclear', () => {
    render(RunActions, { run: { ...run, state: 'complete' }, onaction: vi.fn() })
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('says that Try again may make some of them twice, and the button is described by it', async () => {
    const onaction = vi.fn()
    render(RunActions, { run: unclear, onaction, note: true })
    const button = screen.getByRole('button', { name: 'Try again' })
    expect(screen.getByText(NOTE)).toBeVisible()
    expect(button).toHaveAccessibleDescription(NOTE)
    await userEvent.click(button)
    expect(onaction).toHaveBeenCalledWith('retry-unknown', 'r1')
  })

  it('can keep the note out of sight (the bar has one line) and still give it to the button, as a description and a tooltip', () => {
    render(RunActions, { run: unclear, onaction: vi.fn() })
    const button = screen.getByRole('button', { name: 'Try again' })
    expect(button).toHaveAccessibleDescription(NOTE)
    expect(button).toHaveAttribute('title', NOTE)
    expect(screen.getByText(NOTE)).toHaveClass('visually-hidden')
  })

  it('shows no note when nothing is unclear', () => {
    render(RunActions, { run, onaction: vi.fn(), note: true })
    expect(screen.queryByText(/make some of them twice/)).toBeNull()
  })
})
