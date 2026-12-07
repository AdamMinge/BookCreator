import { render, screen, within } from '@testing-library/svelte'
import { describe, expect, it, vi } from 'vitest'
import type { BatchEstimate } from '../lib/types'
import BatchConfirm from './BatchConfirm.svelte'

function estimate(over: Partial<BatchEstimate> = {}): BatchEstimate {
  return {
    ids: ['ill-1', 'ill-2', 'ill-3'],
    scenes: 3,
    versions: 3,
    requests: 9,
    provider: 'local',
    paid: false,
    checked: false,
    limit: 100,
    over_limit: false,
    after_limit: 0,
    approvals: { needed: false, story: 'approved', plan: 'approved' },
    pilot_ok: false,
    story_revision: 'r1',
    plan_revision: 'p1',
    over_budget: [],
    ...over,
  }
}

const names = { 'ill-1': 'Page 1', 'ill-2': 'Page 2', 'ill-3': 'Page 3' }

function show(over: Partial<BatchEstimate> = {}, more: { budgetKnown?: boolean } = {}) {
  const onchoose = vi.fn()
  render(BatchConfirm, { estimate: estimate(over), names, onchoose, ...more })
  return { onchoose, dialog: screen.getByRole('dialog') }
}

describe('BatchConfirm and the reference budget', () => {
  it('lists over-budget pictures', () => {
    const { dialog } = show({ over_budget: ['ill-2', 'ill-3'] }, { budgetKnown: true })
    const alert = within(dialog).getByRole('alert')
    expect(alert).toHaveTextContent('need more reference images than the picture engine takes')
    expect(within(alert).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['Page 2', 'Page 3'])
    expect(alert).toHaveTextContent('Take a character, place or thing out of them')
    expect(alert).toHaveTextContent('one image per character')
    // nothing is made: the run would be refused before any request
    expect(within(dialog).getByRole('button', { name: 'Make 9 images' })).toBeDisabled()
  })

  it('says nothing about the budget when every picture fits', () => {
    const { dialog } = show({}, { budgetKnown: true })
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
    expect(dialog).not.toHaveTextContent(/reference/i)
    expect(within(dialog).getByRole('button', { name: 'Make 9 images' })).toBeEnabled()
  })

  it('does not claim that all pictures fit when the engine could not be read', () => {
    const { dialog } = show({}, { budgetKnown: false })
    expect(dialog).not.toHaveTextContent(/fit/i)
    expect(dialog).toHaveTextContent('could not be checked')
    expect(within(dialog).queryByRole('alert')).not.toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Make 9 images' })).toBeEnabled() // the server still checks
  })

  it('falls back to the picture id for a name it does not have', () => {
    const onchoose = vi.fn()
    render(BatchConfirm, { estimate: estimate({ over_budget: ['ill-9'] }), onchoose, budgetKnown: true })
    expect(within(screen.getByRole('alert')).getByRole('listitem')).toHaveTextContent('ill-9')
  })
})

describe('BatchConfirm and the picture check', () => {
  const REMAKES = 'Pictures with the wrong characters are made again, up to 2 more times.'

  it('says that failed pictures are made again, for a local book with the check on', () => {
    const { dialog } = show({ provider: 'local', paid: false, checked: true })
    expect(within(dialog).getByText(REMAKES)).toBeInTheDocument()
  })

  it('says nothing of it when the check is off', () => {
    const { dialog } = show({ provider: 'local', paid: false, checked: false })
    expect(dialog).not.toHaveTextContent(REMAKES)
  })

  it('says nothing of it for a paid provider', () => {
    const { dialog } = show({ provider: 'openai', paid: true, checked: true })
    expect(dialog).not.toHaveTextContent(REMAKES)
    expect(dialog).toHaveTextContent('This will make 9 image requests to OpenAI (paid).')
  })
})
