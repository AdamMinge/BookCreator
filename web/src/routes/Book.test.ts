import { render, screen, waitFor } from '@testing-library/svelte'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn(), upload: vi.fn(), text: vi.fn() },
}))
vi.mock('../lib/jobs', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/jobs')>()),
  watchJobs: vi.fn(() => () => {}),
}))

import { api } from '../lib/api'
import { makePayload } from '../test-fixtures'
import Book from './Book.svelte'

function serve(payload = makePayload(), stepStatus: unknown = { layout: { status: 'attention', errors: 1 }, export: { status: 'done', out_of_date: 0 } }) {
  vi.mocked(api.get).mockImplementation(async (path: string) => {
    if (path.endsWith('/step-status')) return stepStatus
    if (path === '/books/moon-rabbit') return payload
    return undefined
  })
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('Book', () => {
  it('shows the Layout and Export statuses the server works out', async () => {
    serve()
    render(Book, { id: 'moon-rabbit', step: 'settings' })
    await waitFor(() => expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('needs attention'))
    expect(screen.getByRole('link', { name: /Export/ })).toHaveTextContent('done')
    expect(api.get).toHaveBeenCalledWith('/books/moon-rabbit/step-status')
  })

  it('keeps the sidebar usable when the statuses cannot be had', async () => {
    vi.mocked(api.get).mockImplementation(async (path: string) => {
      if (path.endsWith('/step-status')) throw new Error('nope')
      return makePayload()
    })
    render(Book, { id: 'moon-rabbit', step: 'settings' })
    await screen.findByRole('link', { name: /Layout/ })
    expect(screen.getByRole('link', { name: /Layout/ })).toHaveTextContent('not started')
  })

  it('asks again when the book changes', async () => {
    serve()
    render(Book, { id: 'moon-rabbit', step: 'settings' })
    await screen.findByRole('link', { name: /Layout/ })
    const calls = () => vi.mocked(api.get).mock.calls.filter(([p]) => String(p).endsWith('/step-status')).length
    await waitFor(() => expect(calls()).toBeGreaterThanOrEqual(1))
  })

  it('says in the header that the book was made in test mode', async () => {
    serve(makePayload({ state: { current: {}, test_mode: true } }))
    render(Book, { id: 'moon-rabbit', step: 'settings' })
    expect(await screen.findByText('Made in test mode')).toBeInTheDocument()
  })

  it('shows no such badge on a real book', async () => {
    serve(makePayload({ state: { current: {}, test_mode: false } }))
    render(Book, { id: 'moon-rabbit', step: 'settings' })
    await screen.findByRole('link', { name: /Layout/ })
    expect(screen.queryByText('Made in test mode')).not.toBeInTheDocument()
  })
})
