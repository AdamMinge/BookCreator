import { render, screen, within } from '@testing-library/svelte'
import { describe, expect, it } from 'vitest'
import type { CheckIssue } from '../lib/types'
import IssueList from './IssueList.svelte'

const issue = (over: Partial<CheckIssue>): CheckIssue => ({
  code: 'stale_image',
  severity: 'error',
  message: 'Page 1: the chosen picture is out of date',
  step: 'illustrations',
  target: 'illustration/ill-1',
  page_id: 'page-1',
  ...over,
})

describe('IssueList', () => {
  it('groups issues by severity, errors first, each with a link to its step and target', () => {
    render(IssueList, {
      bookId: 'moon rabbit',
      issues: [
        issue({ code: 'low_resolution', severity: 'warning', message: 'Soft picture', target: 'illustration/ill-2' }),
        issue({}),
        issue({ code: 'accepted_image', severity: 'info', message: 'Page 3 is accepted as it is', target: 'illustration/ill-3' }),
        issue({ code: 'text_overflow', severity: 'error', message: 'Text does not fit', step: 'layout', target: 'page/page-2' }),
      ],
    })
    const groups = screen.getAllByRole('group')
    expect(groups.map((g) => g.getAttribute('aria-label'))).toEqual(['Errors', 'Warnings', 'Accepted as is and notes'])
    const errors = within(groups[0]).getAllByRole('listitem')
    expect(errors).toHaveLength(2)
    expect(within(errors[0]).getByRole('link')).toHaveAttribute('href', '#/book/moon%20rabbit/illustrations?focus=illustration%2Fill-1')
    expect(within(errors[1]).getByRole('link')).toHaveAttribute('href', '#/book/moon%20rabbit/layout?focus=page%2Fpage-2')
    expect(within(errors[0]).getByRole('link')).toHaveAccessibleName(/Illustrations/)
  })

  it('an issue with no target still leads to its step', () => {
    render(IssueList, { bookId: 'a', issues: [issue({ code: 'no_plan', step: 'pages', target: null, message: 'No plan' })] })
    expect(screen.getByRole('link')).toHaveAttribute('href', '#/book/a/pages')
  })

  it('says so when nothing was found', () => {
    render(IssueList, { bookId: 'a', issues: [] })
    expect(screen.getByText('Nothing to fix.')).toBeInTheDocument()
  })

  it('shows accepted pictures as such, not as problems', () => {
    render(IssueList, { bookId: 'a', issues: [issue({ code: 'accepted_image', severity: 'info', message: 'Page 3 is accepted as it is' })] })
    const note = screen.getByRole('group', { name: 'Accepted as is and notes' })
    expect(note).toHaveTextContent('Page 3 is accepted as it is')
    expect(within(note).getByText('Accepted as is')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Errors' })).not.toBeInTheDocument()
  })
})
