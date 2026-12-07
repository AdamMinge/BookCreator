import { render, screen, within } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import CandidateGrid from './CandidateGrid.svelte'

const candidates = [
  { id: 'c1', path: 'images/a/c1.png', stale: true },
  { id: 'c2', path: 'images/a/c2.png', stale: true },
] as never

function show(props: Record<string, unknown> = {}) {
  render(CandidateGrid, { bookId: 'b', candidates, selectedId: 'c1', label: 'version', onselect: vi.fn(), ...props })
}

describe('CandidateGrid', () => {
  it('puts a tick on the chosen version only', () => {
    show()
    expect(within(screen.getByRole('button', { name: 'Choose version 1' })).getByText('✓')).toBeInTheDocument()
    expect(within(screen.getByRole('button', { name: 'Choose version 2' })).queryByText('✓')).toBeNull()
  })

  it('marks each out-of-date version unless the picture already says so', () => {
    show()
    expect(screen.getAllByText('Out of date')).toHaveLength(2)
  })

  it('shows no per-version out-of-date badge when asked not to', () => {
    show({ staleBadges: false })
    expect(screen.queryByText('Out of date')).toBeNull()
  })
})
