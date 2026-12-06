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
  { path: '/b/moon', title: 'Moon Rabbit', format_name: 'Square picture book', content_pages: 12, cover: null, progress_label: 'Illustrations 7/12 chosen', missing: false, book_id: null },
  { path: '/b/lost', title: 'Lost Book', format_name: 'A4 comic', content_pages: null, cover: null, progress_label: '', missing: true, book_id: null },
]

beforeEach(() => {
  window.location.hash = ''
  vi.mocked(api.get).mockResolvedValue({ books })
})

describe('Library', () => {
  it('marks a book made in test mode, and only that one', async () => {
    vi.mocked(api.get).mockResolvedValue({ books: [{ ...books[0], test_mode: true }, { ...books[1], test_mode: false }] })
    render(Library)
    await screen.findByText('Moon Rabbit')
    expect(screen.getAllByText('Made in test mode')).toHaveLength(1)
    const card = screen.getByText('Moon Rabbit').closest('article') as HTMLElement
    expect(card).toHaveTextContent('Made in test mode')
  })

  it('shows a card with title and progress for each book', async () => {
    render(Library)
    expect(await screen.findByText('Moon Rabbit')).toBeInTheDocument()
    expect(screen.getByText('Illustrations 7/12 chosen')).toBeInTheDocument()
    expect(screen.getByText('Square picture book')).toBeInTheDocument()
    expect(api.get).toHaveBeenCalledWith('/library')
  })

  it('shows the cover thumbnail of a book that has one, and an initial for one that has not', async () => {
    vi.mocked(api.get).mockResolvedValue({
      books: [{ ...books[0], cover: 'a.png', cover_url: '/api/library/cover?path=%2Fb%2Fmoon&w=256' }, books[1]],
    })
    const { container } = render(Library)
    await screen.findByText('Moon Rabbit')
    const images = container.querySelectorAll('.cover img')
    expect(images).toHaveLength(1)
    expect(images[0]).toHaveAttribute('src', '/api/library/cover?path=%2Fb%2Fmoon&w=256')
    expect(container.querySelectorAll('.cover span')).toHaveLength(1) // the book without a cover
  })

  it('shows the page count on a card, and none when the book cannot be read', async () => {
    render(Library)
    expect(await screen.findByText('12 pages')).toBeInTheDocument()
    expect(screen.getAllByText(/pages?$/)).toHaveLength(1)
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

  it('browses for the folder with the desktop picker when there is one', async () => {
    const choose = vi.fn().mockResolvedValue('/picked/place')
    ;(window as any).pywebview = { api: { choose_folder: choose } }
    vi.mocked(api.post).mockResolvedValue({ ok: true })
    try {
      render(Library)
      await screen.findByText('Lost Book')
      await userEvent.click(screen.getByRole('button', { name: /^Locate…/ }))
      await userEvent.click(screen.getByRole('button', { name: 'Browse…' }))
      expect(screen.getByLabelText('Folder')).toHaveValue('/picked/place')
      await userEvent.click(screen.getByRole('button', { name: 'Locate' }))
      expect(api.post).toHaveBeenCalledWith('/library/relocate', { old: '/b/lost', new: '/picked/place' })
    } finally {
      delete (window as any).pywebview
    }
  })
})
