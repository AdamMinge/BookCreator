import { describe, expect, it } from 'vitest'
import { makePayload } from '../test-fixtures'
import { STATUS_WORDS, stepInfo } from './steps'

describe('stepInfo for Story and Pages', () => {
  it('story with a draft but no approval is draft', () => {
    const book = makePayload({ state: { current: { story: 'r2' } } })
    expect(stepInfo(book, 'story').status).toBe('draft')
  })

  it('story is draft again when it changed after it was approved', () => {
    const book = makePayload({ state: { current: { story: 'r3' }, step_approvals: { story: 'r2' } } })
    expect(stepInfo(book, 'story').status).toBe('draft')
  })

  it('story is done when the current revision is the approved one', () => {
    const book = makePayload({ state: { current: { story: 'r2' }, step_approvals: { story: 'r2' } } })
    expect(stepInfo(book, 'story').status).toBe('done')
  })

  it('story without a draft is todo', () => {
    expect(stepInfo(makePayload(), 'story').status).toBe('todo')
  })

  it('pages approved is done, and a plan that is not approved is draft', () => {
    const approved = makePayload({ state: { current: { plan: 'p1' }, step_approvals: { plan: 'p1' } } })
    expect(stepInfo(approved, 'pages').status).toBe('done')
    const draft = makePayload({ state: { current: { plan: 'p1' } } })
    expect(stepInfo(draft, 'pages').status).toBe('draft')
    expect(stepInfo(makePayload(), 'pages').status).toBe('todo')
  })

  it('approving the story does not make the pages done', () => {
    const book = makePayload({ state: { current: { story: 'r1', plan: 'p1' }, step_approvals: { story: 'r1' } } })
    expect(stepInfo(book, 'story').status).toBe('done')
    expect(stepInfo(book, 'pages').status).toBe('draft')
  })
})

describe('Layout', () => {
  it('is done only when the server says the checks pass, and not started before it has answered', () => {
    const book = makePayload({ state: { current: { story: 'r1', plan: 'p1' } } })
    expect(stepInfo(book, 'layout').status).toBe('todo')
    const answer = { layout: { status: 'done' as const, errors: 0 }, export: { status: 'todo' as const, out_of_date: 0 } }
    expect(stepInfo(book, 'layout', answer).status).toBe('done')
  })
})

describe('words for every status', () => {
  it('has plain words for draft and optional', () => {
    expect(STATUS_WORDS.draft).toBe('draft, not approved')
    expect(STATUS_WORDS.optional).toBe('optional')
  })
})
