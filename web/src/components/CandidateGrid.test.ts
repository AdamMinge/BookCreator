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

  describe('the picture check', () => {
    const checked = (check?: unknown) => [{ id: 'c1', path: 'images/a/c1.png', stale: false, ...(check ? { check } : {}) }] as never

    it('says "✓ Checked" for a picture that passed', () => {
      show({ candidates: checked({ status: 'passed', problems: [], tries: 1 }) })
      expect(screen.getByText('✓ Checked')).toBeInTheDocument()
    })

    it('lists what is wrong with a picture that failed, joined with "; "', () => {
      show({ candidates: checked({ status: 'failed', problems: ['Ruby looks like a person', 'Max has the wrong coat'], tries: 3 }) })
      expect(screen.getByText('⚠ Ruby looks like a person; Max has the wrong coat')).toBeInTheDocument()
    })

    it('says "Checked (not sure)" when the checker was not sure', () => {
      show({ candidates: checked({ status: 'unsure', problems: [], tries: 1 }) })
      expect(screen.getByText('Checked (not sure)')).toBeInTheDocument()
    })

    it('says nothing for a picture that was not checked, or has no check at all', () => {
      show({ candidates: checked({ status: 'not_checked', problems: [], tries: 1 }) })
      expect(screen.queryByText(/Checked|⚠/)).toBeNull()
      show({ candidates: checked() })
      expect(screen.queryByText(/Checked|⚠/)).toBeNull()
    })

    it('makes the result readable to a screen reader and is more than colour', () => {
      show({ candidates: checked({ status: 'failed', problems: ['Ruby looks like a person'], tries: 3 }) })
      const badge = screen.getByText('⚠ Ruby looks like a person')
      expect(badge).toHaveClass('check-failed')
      expect(badge.textContent).toMatch(/^⚠ /) // the icon is in the text itself
    })
  })
})
