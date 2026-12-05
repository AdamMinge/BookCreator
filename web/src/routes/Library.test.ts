import { render, screen, waitFor } from '@testing-library/svelte'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../lib/api')>()),
  api: { get: vi.fn(), put: vi.fn(), post: vi.fn(), del: vi.fn() },
}))

import { api } from '../lib/api'
import Library from './Library.svelte'

const books = [
  { path: '/b/moon', title: 'Moon Rabbit', format_name: 'Square picture book', cover: null, progress_label: 'Illustrations 7/12 chosen', missing: false, book_id: null },
  { path: '/b/lost', title: 'Lost Book', format_name: 'A4 comic', cover: null, progress_label: '', missing: true, book_id: null },
]

beforeEach(() => {
  window.location.hash = ''
  vi.mocked(api.get).mockResolvedValue({ books })
})

describe('Library', () => {
  it('shows a card with title and progress for each book', async () => {
    render(Library)
    expect(await screen.findByText('Moon Rabbit')).toBeInTheDocument()
    expect(screen.getByText('Illustrations 7/12 chosen')).toBeInTheDocument()
    expect(screen.getByText('Square picture book')).toBeInTheDocument()
    expect(api.get).toHaveBeenCalledWith('/library')
  })

  it('offers Locate… for a book that moved, and not for one that is there', async () => {
    render(Library)
    await screen.findByText('Lost Book')
    expect(screen.getAllByRole('button', { name: /^Locate…/ })).toHaveLength(1)
    expect(screen.getByText('Missing')).toBeInTheDocument()
  })

  it('opens New book', async () => {
    render(Library)
    await screen.findByText('Moon Rabbit')
    await userEvent.click(screen.getByRole('link', { name: /New book/ }))
    expect(window.location.hash).toBe('#/new')
  })

  it('opens a book at its next step', async () => {
    vi.mocked(api.post).mockResolvedValue({ book_id: 'moon-rabbit', read_only: false })
    render(Library)
    await userEvent.click(await screen.findByRole('button', { name: /Open Moon Rabbit/ }))
    expect(api.post).toHaveBeenCalledWith('/library/open', { path: '/b/moon' })
    await waitFor(() => expect(window.location.hash).toBe('#/book/moon-rabbit'))
  })

  it('locates a moved book by its new folder', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: true })
    render(Library)
    await screen.findByText('Lost Book')
    await userEvent.click(screen.getByRole('button', { name: /^Locate…/ }))
    await userEvent.type(screen.getByLabelText('Folder'), '/new/place')
    await userEvent.click(screen.getByRole('button', { name: 'Locate' }))
    expect(api.post).toHaveBeenCalledWith('/library/relocate', { old: '/b/lost', new: '/new/place' })
  })
})
